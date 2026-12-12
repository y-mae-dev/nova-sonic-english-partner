// 音声の変換と、エコー対策の判断。ブラウザの API を使わないので、単体テストから直接読める。

export const MIC_RATE = 16000;
export const PARTNER_RATE = 24000;
/** マイクの音声を送る単位（100ms 分） */
export const CHUNK_SAMPLES = MIC_RATE / 10;
/**
 * 相手の声の再生が終わってから、マイクの音声を送り始めるまでの秒数。
 * スピーカーで話すと、相手の声の余韻をマイクが拾い、相手が自分の声に返事をしてしまう。
 */
export const HALF_DUPLEX_TAIL_SEC = 0.4;

/**
 * AudioWorklet から 128 サンプルずつ届くマイクの音声を、100ms ごとにまとめる。
 * そのまま送ると、送る回数が 12 倍になる。
 */
export class ChunkBuffer {
  private pending = new Int16Array(0);

  constructor(private readonly size: number = CHUNK_SAMPLES) {}

  /** まとめ終わった分を返す（0 個以上）。 */
  push(samples: Int16Array): Int16Array[] {
    const merged = new Int16Array(this.pending.length + samples.length);
    merged.set(this.pending);
    merged.set(samples, this.pending.length);
    const out: Int16Array[] = [];
    let offset = 0;
    while (merged.length - offset >= this.size) {
      out.push(merged.slice(offset, offset + this.size));
      offset += this.size;
    }
    this.pending = merged.slice(offset);
    return out;
  }
}

/** 相手の音声（PCM16 LE）を、Web Audio で鳴らせる Float32 にする。 */
export function pcm16ToFloat32(buf: ArrayBuffer): Float32Array<ArrayBuffer> {
  const view = new DataView(buf);
  const n = Math.floor(buf.byteLength / 2);
  const out = new Float32Array(n);
  for (let i = 0; i < n; i++) out[i] = view.getInt16(i * 2, true) / 0x8000;
  return out;
}

/** スピーカーで話すとき、今はマイクの代わりに無音を送るべきか（相手の声の再生中と、その余韻の間）。 */
export function shouldMuteMic(
  now: number,
  playingUntil: number,
  tail: number = HALF_DUPLEX_TAIL_SEC,
): boolean {
  return now < playingUntil + tail;
}
