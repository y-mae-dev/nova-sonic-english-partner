import { Sha256 } from "@aws-crypto/sha256-js";
import { HttpRequest } from "@smithy/protocol-http";
import { SignatureV4 } from "@smithy/signature-v4";
import { fetchAuthSession } from "aws-amplify/auth";
import outputs from "../amplify_outputs.json";
import { ChunkBuffer, MIC_RATE, PARTNER_RATE, pcm16ToFloat32, shouldMuteMic } from "./audio";

// 英会話の相手と 1 回の会話をする。
//
//   1. presign Lambda（IAM 認証の Function URL）を SigV4 で署名して呼び、署名つきの wss:// URL をもらう
//   2. その URL で、AgentCore Runtime に WebSocket で直接つなぐ（Lambda は会話の通り道に入らない）
//   3. 最初に設定のメッセージ（config）を送る。idToken もここで渡し、Runtime が本人を決める
//   4. マイクを 16kHz の PCM16 で 100ms ごとに送り、相手の 24kHz の PCM16 を鳴らす
//   5. wrapUp で振り返りを受け取る
//
// iOS Safari では、AudioContext をボタンを押した処理の中で作らないと音が出ない。
// start() は onClick から、await を挟む前に呼ぶ。

const PRESIGN_URL = (outputs as { custom?: { presignUrl?: string } }).custom?.presignUrl;
const WORKLET_URL = "/mic-worklet.js";

export type Phrase = { said: string; natural: string; note: string };

export type Review = {
  phrases: Phrase[];
  targets: { natural: string; used: boolean }[];
  words: { word: string; used: boolean }[];
  elapsed_sec: number;
  renewals: number;
  cost_usd: number;
};

export type ServerMessage =
  | { type: "ready"; max_session_sec: number }
  | { type: "transcript"; role: "user" | "partner"; text: string }
  | { type: "interrupted" }
  | { type: "renewed"; count: number }
  | { type: "limit" }
  | ({ type: "review" } & Review)
  | { type: "error"; error: string };

export type StartOptions = {
  topic?: string;
  words?: string[];
  /** スピーカーで話すとき true。相手の声の再生中は、マイクの代わりに無音を送る */
  halfDuplex: boolean;
};

export type ClientEvents = {
  onMessage: (msg: ServerMessage) => void;
  /** 会話の途中で接続が切れた */
  onDisconnect: (reason: string) => void;
};

export class PartnerClient {
  private ws: WebSocket | null = null;
  private micCtx: AudioContext | null = null;
  private playCtx: AudioContext | null = null;
  private mic: MediaStream | null = null;
  private node: AudioWorkletNode | null = null;
  private sources = new Set<AudioBufferSourceNode>();
  /** 相手の声を鳴らし終える時刻（playCtx の時刻） */
  private playingUntil = 0;
  private closing = false;
  private reviewWaiter: ((r: Review | null) => void) | null = null;

  constructor(private readonly events: ClientEvents) {}

  async start(opts: StartOptions): Promise<void> {
    // ボタンを押した処理の中で作る（iOS Safari）。await より前に置く
    this.micCtx = new AudioContext({ sampleRate: MIC_RATE });
    this.playCtx = new AudioContext();
    const micPromise = navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    });

    const [{ url, idToken }, mic] = await Promise.all([presign(), micPromise]);
    this.mic = mic;
    await this.micCtx.audioWorklet.addModule(WORKLET_URL);
    await this.openSocket(url, {
      type: "config",
      idToken,
      ...(opts.topic ? { topic: opts.topic } : {}),
      ...(opts.words?.length ? { words: opts.words.slice(0, 3) } : {}),
    });
    this.startMic(opts.halfDuplex);
  }

  /** 会話を終えて、振り返りを受け取る。届かなければ null。 */
  wrapUp(timeoutMs = 90_000): Promise<Review | null> {
    this.stopMic();
    this.flushPlayback();
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return Promise.resolve(null);
    return new Promise((resolve) => {
      const timer = setTimeout(() => {
        this.reviewWaiter = null;
        resolve(null);
      }, timeoutMs);
      this.reviewWaiter = (r) => {
        clearTimeout(timer);
        resolve(r);
      };
      this.ws?.send(JSON.stringify({ type: "wrap_up" }));
    });
  }

  close(): void {
    this.closing = true;
    this.stopMic();
    this.flushPlayback();
    this.ws?.close();
    this.ws = null;
    void this.micCtx?.close();
    void this.playCtx?.close();
    this.micCtx = this.playCtx = null;
  }

  private openSocket(url: string, config: Record<string, unknown>): Promise<void> {
    return new Promise((resolve, reject) => {
      const ws = new WebSocket(url);
      ws.binaryType = "arraybuffer";
      this.ws = ws;
      let ready = false;
      // Runtime は、こちらが 1 通送るまでメッセージを返さないので、つないだらすぐ config を送る
      ws.onopen = () => ws.send(JSON.stringify(config));
      ws.onmessage = (ev) => {
        if (ev.data instanceof ArrayBuffer) {
          this.play(ev.data);
          return;
        }
        const msg = JSON.parse(String(ev.data)) as ServerMessage;
        if (msg.type === "ready") {
          ready = true;
          resolve();
        } else if (msg.type === "interrupted") {
          this.flushPlayback();
        } else if (msg.type === "review") {
          this.reviewWaiter?.(msg);
          this.reviewWaiter = null;
        } else if (msg.type === "error" && !ready) {
          reject(new Error(msg.error));
        }
        this.events.onMessage(msg);
      };
      ws.onclose = (ev) => {
        if (!ready) {
          reject(new Error(`接続できませんでした（${ev.code}）`));
          return;
        }
        this.reviewWaiter?.(null);
        this.reviewWaiter = null;
        if (!this.closing) this.events.onDisconnect(`接続が切れました（${ev.code}）`);
      };
    });
  }

  private startMic(halfDuplex: boolean): void {
    const ctx = this.micCtx;
    if (!ctx || !this.mic) return;
    const src = ctx.createMediaStreamSource(this.mic);
    const node = new AudioWorkletNode(ctx, "mic-worklet");
    this.node = node;
    const chunks = new ChunkBuffer();
    node.port.onmessage = (e: MessageEvent<ArrayBuffer>) => {
      const ws = this.ws;
      if (!ws || ws.readyState !== WebSocket.OPEN) return;
      for (const frame of chunks.push(new Int16Array(e.data))) {
        // 相手の声を拾わないよう、再生中は同じ長さの無音を送る（Nova Sonic は音声が途切れない前提で動く）
        const mute =
          halfDuplex && this.playCtx
            ? shouldMuteMic(this.playCtx.currentTime, this.playingUntil)
            : false;
        ws.send(mute ? new Int16Array(frame.length).buffer : frame.buffer);
      }
    };
    src.connect(node);
  }

  private stopMic(): void {
    this.node?.port.close();
    this.node?.disconnect();
    this.node = null;
    this.mic?.getTracks().forEach((t) => t.stop());
    this.mic = null;
  }

  private play(buf: ArrayBuffer): void {
    const ctx = this.playCtx;
    if (!ctx) return;
    const samples = pcm16ToFloat32(buf);
    if (!samples.length) return;
    const audio = ctx.createBuffer(1, samples.length, PARTNER_RATE);
    audio.copyToChannel(samples, 0);
    const src = ctx.createBufferSource();
    src.buffer = audio;
    src.connect(ctx.destination);
    const at = Math.max(ctx.currentTime + 0.05, this.playingUntil);
    src.start(at);
    this.playingUntil = at + audio.duration;
    this.sources.add(src);
    src.onended = () => this.sources.delete(src);
  }

  /** 割り込まれたとき、まだ鳴らしていない相手の声を捨てる。 */
  private flushPlayback(): void {
    for (const src of this.sources) {
      try {
        src.stop();
      } catch {
        // まだ鳴らす前か、もう止まっている
      }
    }
    this.sources.clear();
    this.playingUntil = this.playCtx?.currentTime ?? 0;
  }
}

/**
 * presign Lambda を呼んで、署名つきの wss:// URL をもらう。
 * Function URL は IAM 認証なので、ログイン済みのユーザーの一時的な認証情報で SigV4 署名する。
 * Authorization ヘッダーは署名が使うので、idToken は x-id-token ヘッダーで渡す。
 */
async function presign(): Promise<{ url: string; idToken: string }> {
  if (!PRESIGN_URL) throw new Error("amplify_outputs.json に presignUrl がありません");
  const { credentials, tokens } = await fetchAuthSession();
  const idToken = tokens?.idToken?.toString();
  if (!credentials || !idToken) throw new Error("ログインが必要です");

  const target = new URL(PRESIGN_URL);
  const region = target.hostname.split(".")[2]; // <id>.lambda-url.<region>.on.aws
  const signer = new SignatureV4({ credentials, region, service: "lambda", sha256: Sha256 });
  const signed = await signer.sign(
    new HttpRequest({
      protocol: target.protocol,
      hostname: target.hostname,
      method: "POST",
      path: target.pathname,
      headers: { host: target.hostname, "x-id-token": idToken },
    }),
  );
  // host はブラウザが付ける（fetch では指定できない）
  const headers = Object.fromEntries(
    Object.entries(signed.headers).filter(([key]) => key.toLowerCase() !== "host"),
  );
  const res = await fetch(PRESIGN_URL, { method: "POST", headers });
  const data = (await res.json().catch(() => ({}))) as { url?: string; error?: string };
  if (!res.ok || !data.url) {
    throw new Error(data.error ?? `接続先を取得できませんでした（${res.status}）`);
  }
  return { url: data.url, idToken };
}
