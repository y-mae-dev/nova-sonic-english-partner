import { CircleCheck, Clock, Headphones, LogOut, Mic, RefreshCw, Square, Volume2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Separator } from "@/components/ui/separator";
import { Switch } from "@/components/ui/switch";
import { PartnerClient, type Review, type ServerMessage } from "./partner-client";

type Line = { role: "user" | "partner"; text: string };
type Phase = "idle" | "connecting" | "talking" | "reviewing" | "done";

// 覚えたい語と、スピーカーかイヤホンかは、この端末に保存しておく
const WORDS_KEY = "english-partner:words";
const EARPHONES_KEY = "english-partner:earphones";

// Runtime が返すエラーを、画面の言葉にする
const ERROR_TEXT: Record<string, string> = {
  unauthorized: "ログインを確かめられませんでした。ログインし直してください。",
  "renew failed": "Nova Sonic につなぎ直せませんでした。",
  "internal error": "エラーが起きました。もう一度試してください。",
};
const errorText = (e: string) => ERROR_TEXT[e] ?? e;

const loadWords = (): string[] => {
  try {
    const saved = JSON.parse(localStorage.getItem(WORDS_KEY) ?? "[]");
    return Array.isArray(saved) ? saved.map(String).slice(0, 3) : [];
  } catch {
    return [];
  }
};

const formatElapsed = (sec: number) =>
  `${Math.floor(sec / 60)}:${String(Math.floor(sec % 60)).padStart(2, "0")}`;

const PHASE_LABEL: Record<Phase, string> = {
  idle: "",
  connecting: "つないでいます",
  talking: "話しています",
  reviewing: "振り返っています",
  done: "",
};

export function App({ onSignOut }: { onSignOut?: () => void }) {
  const [phase, setPhase] = useState<Phase>("idle");
  const [topic, setTopic] = useState("");
  const [words, setWords] = useState<string[]>(() => [...loadWords(), "", "", ""].slice(0, 3));
  const [earphones, setEarphones] = useState(() => localStorage.getItem(EARPHONES_KEY) === "1");
  const [lines, setLines] = useState<Line[]>([]);
  const [review, setReview] = useState<Review | null>(null);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [elapsed, setElapsed] = useState(0);
  const client = useRef<PartnerClient | null>(null);
  const maxMinutes = useRef(20);
  const startedAt = useRef(0);
  const bottom = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    localStorage.setItem(WORDS_KEY, JSON.stringify(words.map((w) => w.trim()).filter(Boolean)));
  }, [words]);
  useEffect(() => {
    localStorage.setItem(EARPHONES_KEY, earphones ? "1" : "0");
  }, [earphones]);
  useEffect(() => () => client.current?.close(), []);
  // 新しい発話が来たら、会話の一番下を見せる
  useEffect(() => {
    // 戻り値は返さない（useEffect が返してよいのは後片付けの関数だけ）
    bottom.current?.scrollIntoView({ block: "end" });
  }, [lines]);
  useEffect(() => {
    if (phase !== "talking") return;
    const timer = setInterval(() => setElapsed((Date.now() - startedAt.current) / 1000), 500);
    return () => clearInterval(timer);
  }, [phase]);

  const onMessage = (msg: ServerMessage) => {
    if (msg.type === "ready") {
      maxMinutes.current = Math.round(msg.max_session_sec / 60);
    } else if (msg.type === "transcript") {
      setLines((prev) => {
        // 同じ人の発話が続いたら 1 つにまとめる（Nova Sonic は文ごとに分けて送ってくる）
        const last = prev[prev.length - 1];
        if (last?.role === msg.role) {
          return [...prev.slice(0, -1), { ...last, text: `${last.text} ${msg.text}` }];
        }
        return [...prev, { role: msg.role, text: msg.text }];
      });
    } else if (msg.type === "renewed") {
      setNotice(`Nova Sonic につなぎ直しました（${msg.count} 回目）。会話はそのまま続いています。`);
    } else if (msg.type === "limit") {
      setNotice(`${maxMinutes.current} 分たったので、会話を終えて振り返ります。`);
      setPhase("reviewing");
    } else if (msg.type === "review") {
      setReview(msg);
      setPhase("done");
      client.current?.close();
    } else if (msg.type === "error") {
      setError(errorText(msg.error));
    }
  };

  const start = async () => {
    setError("");
    setNotice("");
    setLines([]);
    setReview(null);
    setElapsed(0);
    setPhase("connecting");
    const c = new PartnerClient({
      onMessage,
      onDisconnect: (reason) => {
        setError(`${reason}。もう一度「話し始める」を押してください。`);
        setPhase("idle");
      },
    });
    client.current = c;
    try {
      // AudioContext は start の中で、await より前に作る（iOS Safari）
      await c.start({
        topic: topic.trim() || undefined,
        words: words.map((w) => w.trim()).filter(Boolean),
        halfDuplex: !earphones,
      });
      startedAt.current = Date.now();
      setPhase("talking");
    } catch (e) {
      c.close();
      setError(errorText(e instanceof Error ? e.message : String(e)));
      setPhase("idle");
    }
  };

  const finish = async () => {
    setPhase("reviewing");
    const r = await client.current?.wrapUp();
    client.current?.close();
    if (r) {
      setReview(r);
    } else {
      setError("振り返りを受け取れませんでした。時間をおいて、もう一度試してください。");
    }
    setPhase("done");
  };

  const locked = phase === "connecting" || phase === "talking" || phase === "reviewing";

  return (
    <main className="mx-auto flex max-w-2xl flex-col gap-4 px-4 py-6">
      <header className="flex items-center justify-between">
        <div>
          <h1 className="text-xl font-semibold">英会話の練習相手</h1>
          <p className="text-sm text-muted-foreground">Nova Sonic と AgentCore Runtime で動いています</p>
        </div>
        {onSignOut && (
          <Button variant="ghost" size="sm" onClick={onSignOut}>
            <LogOut /> ログアウト
          </Button>
        )}
      </header>

      <Card>
        <CardContent className="flex flex-col gap-5">
          <div className="flex flex-col gap-2">
            <Label htmlFor="topic">話したいこと（任意・日本語でよい）</Label>
            <Input
              id="topic"
              value={topic}
              placeholder="例: 週末に行った映画"
              disabled={locked}
              onChange={(e) => setTopic(e.target.value)}
            />
          </div>

          <div className="flex flex-col gap-2">
            <Label>覚えたい語（3 つまで）</Label>
            <div className="grid grid-cols-3 gap-2">
              {words.map((w, i) => (
                <Input
                  key={i}
                  value={w}
                  aria-label={`覚えたい語 ${i + 1}`}
                  disabled={locked}
                  onChange={(e) => setWords(words.map((x, j) => (j === i ? e.target.value : x)))}
                />
              ))}
            </div>
            <p className="text-sm text-muted-foreground">
              相手が会話の中で使って見せ、あとでその語を使いたくなる質問をしてきます。
            </p>
          </div>

          <div className="flex items-start justify-between gap-4 rounded-lg border p-3">
            <div className="flex gap-3">
              {earphones ? <Headphones className="mt-0.5 size-4" /> : <Volume2 className="mt-0.5 size-4" />}
              <div className="flex flex-col gap-1">
                <Label htmlFor="earphones">イヤホンを使う</Label>
                <p className="text-sm text-muted-foreground">
                  {earphones
                    ? "相手が話している途中でも、割り込んで話せます。"
                    : "スピーカーのときは、相手の声をマイクが拾わないよう、相手が話している間はマイクの代わりに無音を送ります。"}
                </p>
              </div>
            </div>
            <Switch id="earphones" checked={earphones} disabled={locked} onCheckedChange={setEarphones} />
          </div>

          {phase === "talking" ? (
            <Button size="lg" variant="destructive" onClick={finish}>
              <Square /> 終えて振り返る
            </Button>
          ) : (
            <Button size="lg" onClick={start} disabled={phase === "connecting" || phase === "reviewing"}>
              <Mic /> 話し始める
            </Button>
          )}

          {PHASE_LABEL[phase] && (
            <div className="flex items-center justify-center gap-2 text-sm text-muted-foreground">
              <span
                className={`size-2 rounded-full ${phase === "talking" ? "animate-pulse bg-red-500" : "bg-muted-foreground"}`}
              />
              {PHASE_LABEL[phase]}
              {phase === "talking" && (
                <span className="tabular-nums">
                  {formatElapsed(elapsed)} / {maxMinutes.current}:00
                </span>
              )}
            </div>
          )}

          {notice && (
            <Alert>
              <RefreshCw />
              <AlertDescription>{notice}</AlertDescription>
            </Alert>
          )}
          {error && (
            <Alert variant="destructive">
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
        </CardContent>
      </Card>

      {lines.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>会話</CardTitle>
          </CardHeader>
          <CardContent>
            <ScrollArea className="h-80 pr-3">
              <div className="flex flex-col gap-3">
                {lines.map((l, i) => (
                  <div key={i} className={`flex ${l.role === "user" ? "justify-end" : "justify-start"}`}>
                    <div
                      className={`max-w-[80%] rounded-2xl px-4 py-2 text-sm ${
                        l.role === "user" ? "bg-primary text-primary-foreground" : "bg-muted"
                      }`}
                    >
                      {l.text}
                    </div>
                  </div>
                ))}
                <div ref={bottom} />
              </div>
            </ScrollArea>
          </CardContent>
        </Card>
      )}

      {review && <ReviewCard review={review} />}
    </main>
  );
}

function ReviewCard({ review }: { review: Review }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>振り返り</CardTitle>
        <CardDescription>言いたかったのに出てこなかった表現と、自然な言い方です。</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {review.phrases.length === 0 ? (
          <p className="text-sm text-muted-foreground">言えなかった表現はありませんでした。</p>
        ) : (
          review.phrases.map((p, i) => (
            <div key={i} className="flex flex-col gap-1 rounded-lg border p-3">
              <p className="text-sm text-muted-foreground line-through">{p.said}</p>
              <p className="font-medium">{p.natural}</p>
              {p.note && <p className="text-sm text-muted-foreground">{p.note}</p>}
            </div>
          ))
        )}

        {(review.targets.length > 0 || review.words.length > 0) && <Separator />}

        {review.targets.length > 0 && (
          <div className="flex flex-col gap-2">
            <p className="text-sm font-medium">前に言えなかった表現</p>
            {review.targets.map((t, i) => (
              <div key={i} className="flex items-center gap-2 text-sm">
                <Badge variant={t.used ? "default" : "outline"}>{t.used ? "言えた" : "まだ"}</Badge>
                {t.natural}
              </div>
            ))}
          </div>
        )}

        {review.words.length > 0 && (
          <div className="flex flex-col gap-2">
            <p className="text-sm font-medium">覚えたい語</p>
            <div className="flex flex-wrap gap-2">
              {review.words.map((w, i) => (
                <Badge key={i} variant={w.used ? "default" : "outline"}>
                  {w.used && <CircleCheck />}
                  {w.word}
                  {!w.used && "（まだ）"}
                </Badge>
              ))}
            </div>
          </div>
        )}

        <Separator />
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-muted-foreground">
          <span className="flex items-center gap-1">
            <Clock className="size-4" /> {formatElapsed(review.elapsed_sec)}
          </span>
          <span className="flex items-center gap-1">
            <RefreshCw className="size-4" /> つなぎ直し {review.renewals} 回
          </span>
          <span>Nova Sonic の費用の目安 ${review.cost_usd.toFixed(3)}</span>
        </div>
      </CardContent>
    </Card>
  );
}
