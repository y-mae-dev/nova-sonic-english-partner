"""1 回の会話。ブラウザとの WebSocket と、Nova Sonic との接続のあいだを中継する。

Nova Sonic との接続は 1 本 8 分で切れる。ブラウザとの WebSocket（最大 60 分）はつないだまま、
Nova Sonic の接続だけを会話の途中でつなぎ直す（renew）。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import os
import time
from typing import Any

import boto3
from botocore.config import Config as BotoConfig

from ledger import LedgerStore, pick_targets, stage
from prompts import build_review_prompt, build_system_prompt
from review import Totals, add_totals, estimate_cost, parse_phrases, parse_used
from sonic import SonicStream, is_injected_echo, make_client
from transcript import Transcript

log = logging.getLogger(__name__)

REGION = os.getenv("AWS_REGION", "us-east-1")
REVIEW_MODEL_ID = os.getenv("REVIEW_MODEL_ID", "global.anthropic.claude-sonnet-4-6")
# 接続を開いてから 6 分を過ぎたら、相手が話し終えたところでつなぎ直す。
# 7.5 分を過ぎたら、話の途中でもつなぎ直す（8 分で切れる前に）
RENEW_AFTER_SEC = float(os.getenv("RENEW_AFTER_SEC", "360"))
RENEW_HARD_SEC = float(os.getenv("RENEW_HARD_SEC", "450"))
# 1 回の会話の上限。費用が膨らまないようにする
MAX_SESSION_SEC = float(os.getenv("MAX_SESSION_SEC", "1200"))
# つなぎ直している間に溜めるマイク音声の上限（16kHz × 2 バイト × 10 秒）
MAX_BUFFER_BYTES = 16000 * 2 * 10
# 溜めた音声を新しい接続に流すときの 1 回の大きさ（100ms 分）
AUDIO_CHUNK_BYTES = 3200
# ブラウザから受け取る音声 1 回分の上限（200ms 分）。これより大きいものは捨てる
MAX_FRAME_BYTES = 6400
# つなぎ直しに続けて失敗したら、会話を終える（失敗した接続のまま毎秒つなぎ直そうとしないように）
MAX_RENEW_FAILURES = 2

_bedrock = boto3.client(
    "bedrock-runtime",
    config=BotoConfig(region_name=REGION, read_timeout=60, retries={"mode": "standard"}),
)

LEDGER_TABLE = os.getenv("LEDGER_TABLE")
_ledger = (
    LedgerStore(boto3.resource("dynamodb", region_name=REGION).Table(LEDGER_TABLE))
    if LEDGER_TABLE
    else None
)


def load_targets(actor: str) -> list[dict[str, Any]]:
    """今回使ってもらう、言えなかった表現。記録が読めなくても会話は始める。"""
    if not _ledger:
        return []
    try:
        targets = pick_targets(_ledger.load(actor))
    except Exception:
        log.exception("ledger load failed")
        return []
    return [{**t, "stage": stage(t)} for t in targets]


class Conversation:
    def __init__(
        self,
        websocket: Any,
        *,
        topic: str | None,
        voice: str,
        sensitivity: str,
        actor: str,
        targets: list[dict[str, Any]],
        words: list[dict[str, str]],
    ):
        self.ws = websocket
        self.actor = actor
        self.targets = targets
        self.words = words
        self.system = build_system_prompt(topic, targets, words)
        self.voice = voice
        self.sensitivity = sensitivity
        self.client = make_client(REGION)
        self.transcript = Transcript()
        self.started = time.monotonic()
        self.out: asyncio.Queue[bytes | dict[str, Any]] = asyncio.Queue()
        self.cur: SonicStream | None = None
        self.renewing = False
        self.renew_count = 0
        self.renew_failures = 0
        self.mic_buffer = bytearray()
        self.usage_by_stream: dict[str, Totals] = {}
        self.done = asyncio.Event()
        #: 上限の時間やつなぎ直しの失敗で、自動で会話を終えるときのタスク
        self.wrap_task: asyncio.Task | None = None
        self.tasks: list[asyncio.Task] = []
        self._bg: set[asyncio.Task] = set()

    def spawn(self, coro: Any) -> None:
        """終わりを待たないタスク。参照を持っておかないと、途中で消えることがある。"""
        task = asyncio.create_task(coro)
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    # ---- ブラウザへの送信は 1 つのタスクにまとめる（複数のタスクから同時に送らない）
    async def sender(self) -> None:
        while True:
            item = await self.out.get()
            if isinstance(item, bytes):
                await self.ws.send_bytes(item)
            else:
                await self.ws.send_json(item)

    def emit(self, item: bytes | dict[str, Any]) -> None:
        self.out.put_nowait(item)

    def end_soon(self) -> None:
        """自動で会話を終える。振り返りが届くまで、shutdown はこのタスクを待つ。"""
        if self.wrap_task is None:
            self.wrap_task = asyncio.create_task(self.wrap_up())

    # ---- Nova Sonic との接続
    async def open_stream(self, upto: int | None = None) -> SonicStream:
        stream = SonicStream(
            self.client,
            system_prompt=self.system,
            history_events=self.transcript.history_events("placeholder", upto),
            voice=self.voice,
            sensitivity=self.sensitivity,
        )
        await stream.open()
        self.tasks.append(asyncio.create_task(self.consume(stream)))
        return stream

    async def start(self) -> None:
        self.cur = await self.open_stream()
        self.tasks += [
            asyncio.create_task(self.sender()),
            asyncio.create_task(self.ticker()),
        ]

    async def renew(self) -> None:
        """新しい接続を開いて切り替える。

        1. 古い接続の返事（音声と文字起こし）は、ここから先は使わない。両方が返事をしないように
        2. 新しい接続には、相手が返事を済ませたところまでを履歴として渡す
        3. まだ返事をもらっていない自分の発話は、文字にして新しい接続に渡す
        4. つなぎ直している間（1〜2 秒）のマイク音声は溜めておき、新しい接続に流す

        相手の話し終わり（音声の contentEnd）は実際より遅れて届くことがあり、その間にこちらが
        次の発話を終えていることがある（scripts/say_test.py で再現する）。
        切り替える瞬間を詰めるより、切り替えのときに取りこぼさないようにしている。
        """
        if self.renewing or self.done.is_set():
            return
        self.renewing = True
        old = self.cur
        answered = self.transcript.answered_count()
        try:
            new = await self.open_stream(upto=answered)
            if self.done.is_set():
                # 開いている間に会話が終わった。使わない接続は閉じる
                await new.close()
                return
            self.cur = new
            # 新しい接続を開いている間に、古い接続から届いた自分の発話も含まれる
            pending = self.transcript.pending_user_text(since=answered)
            if pending:
                await new.send_text(pending)
            buffered = bytes(self.mic_buffer)
            self.mic_buffer.clear()
            for i in range(0, len(buffered), AUDIO_CHUNK_BYTES):
                await new.send_audio(buffered[i : i + AUDIO_CHUNK_BYTES])
            self.renew_count += 1
            self.renew_failures = 0
            self.emit({"type": "renewed", "count": self.renew_count})
            log.info(
                "renewed #%d (history=%d turns, pending=%d chars, buffered=%d bytes)",
                self.renew_count,
                answered,
                len(pending),
                len(buffered),
            )
        except Exception:
            log.exception("renew failed")
            self.renew_failures += 1
            self.emit({"type": "error", "error": "renew failed"})
            if self.renew_failures >= MAX_RENEW_FAILURES:
                self.end_soon()
        finally:
            self.renewing = False
            self.mic_buffer.clear()
        if old is not None and old is not self.cur:
            self.spawn(old.close())

    async def consume(self, stream: SonicStream) -> None:
        """Nova Sonic から届くイベントを読み、ブラウザに渡すものを選ぶ。"""
        role = gen_stage = None
        while True:
            ev = await stream.events.get()
            if "_closed" in ev:
                log.info("stream closed: %s", ev["_closed"])
                if stream is self.cur and not self.done.is_set() and not self.renewing:
                    # つなぎ直す前に切れた。つなぎ直して会話を続ける
                    self.spawn(self.renew())
                return
            # つなぎ直し中の古い接続は聞くだけにして、返事は捨てる
            current = stream is self.cur and not self.renewing
            if "usageEvent" in ev:
                total = ev["usageEvent"].get("details", {}).get("total")
                if total:
                    self.usage_by_stream[stream.prompt_name] = total
            elif "contentStart" in ev:
                cs = ev["contentStart"]
                role, gen_stage = cs.get("role"), None
                with contextlib.suppress(json.JSONDecodeError):
                    extra = json.loads(cs.get("additionalModelFields") or "{}")
                    gen_stage = extra.get("generationStage")
            elif "contentEnd" in ev:
                if current and role == "ASSISTANT" and ev["contentEnd"].get("type") == "AUDIO":
                    # 相手が話し終えた。つなぎ直すならここ
                    if stream.age() > RENEW_AFTER_SEC:
                        self.spawn(self.renew())
            elif "textOutput" in ev:
                text = ev["textOutput"].get("content", "")
                if '"interrupted"' in text:
                    # 相手の話の途中で割り込まれた。ブラウザはまだ鳴らしていない音声を捨てる
                    if current:
                        self.emit({"type": "interrupted"})
                    continue
                if role == "USER" and is_injected_echo(stream, text):
                    continue
                # USER は Nova Sonic が聞き取った自分の発話。ASSISTANT は読み上げ前の
                # SPECULATIVE と、実際に話した FINAL の両方が届くので、FINAL だけを使う
                if (role == "USER" and stream is self.cur) or (
                    role == "ASSISTANT" and gen_stage == "FINAL" and current
                ):
                    self.transcript.add(role, text)
                    self.emit(
                        {
                            "type": "transcript",
                            "role": "user" if role == "USER" else "partner",
                            "text": text,
                        }
                    )
            elif "audioOutput" in ev and current:
                self.emit(base64.b64decode(ev["audioOutput"]["content"]))

    async def ticker(self) -> None:
        while not self.done.is_set():
            await asyncio.sleep(1)
            if time.monotonic() - self.started > MAX_SESSION_SEC:
                self.emit({"type": "limit"})
                self.end_soon()
                return
            if self.cur and not self.renewing:
                if not self.cur.active:
                    # 接続が切れたまま（つなぎ直しに失敗したあと）。すぐつなぎ直す
                    self.spawn(self.renew())
                elif self.cur.age() > RENEW_HARD_SEC:
                    log.info("renew in the middle of a turn at %.0fs", self.cur.age())
                    self.spawn(self.renew())

    async def on_audio(self, pcm: bytes) -> None:
        if self.done.is_set() or len(pcm) > MAX_FRAME_BYTES:
            return
        if self.renewing:
            if len(self.mic_buffer) < MAX_BUFFER_BYTES:
                self.mic_buffer.extend(pcm)
            return
        if self.cur and self.cur.active:
            await self.cur.send_audio(pcm)

    async def wrap_up(self) -> None:
        """会話を終え、振り返りをブラウザに返す。"""
        if self.done.is_set():
            return
        self.done.set()
        if self.cur:
            await self.cur.close()
        # 最後の文字起こしと使用量が届くのを少し待つ
        await asyncio.sleep(0.5)
        usage: Totals = {}
        for total in self.usage_by_stream.values():
            usage = add_totals(usage, total)
        phrases: list[dict[str, str]] = []
        used: set[str] = set()
        words_used: set[str] = set()
        if self.transcript.user_lines():
            try:
                phrases, used, words_used = await asyncio.to_thread(self._review)
                await asyncio.to_thread(self._update_ledger, phrases, used)
            except Exception:
                log.exception("review failed")
        cost = estimate_cost(usage)
        log.info(
            "wrap up: %.0fs, renewals=%d, cost=$%.4f",
            time.monotonic() - self.started,
            self.renew_count,
            cost,
        )
        self.emit(
            {
                "type": "review",
                "phrases": phrases,
                "targets": [
                    {"natural": t["natural"], "used": t["phrase_id"] in used}
                    for t in self.targets
                ],
                "words": [
                    {"word": w["word"], "used": w["id"] in words_used} for w in self.words
                ],
                "elapsed_sec": round(time.monotonic() - self.started, 1),
                "renewals": self.renew_count,
                "usage": usage,
                "cost_usd": cost,
            }
        )

    def _review(self) -> tuple[list[dict[str, str]], set[str], set[str]]:
        prompt = build_review_prompt(self.transcript.as_text(), self.targets, self.words)
        res = _bedrock.converse(
            modelId=REVIEW_MODEL_ID,
            messages=[{"role": "user", "content": [{"text": prompt}]}],
            inferenceConfig={"maxTokens": 800, "temperature": 0.3},
        )
        text = res["output"]["message"]["content"][0]["text"]
        used = parse_used(text, {t["phrase_id"] for t in self.targets}, "used")
        words_used = parse_used(text, {w["id"] for w in self.words}, "words_used")
        return parse_phrases(text), used, words_used

    def _update_ledger(self, phrases: list[dict[str, str]], used: set[str]) -> None:
        """使ってもらった表現の回数と卒業を記録し、新しく出た表現を足す。"""
        if not _ledger:
            return
        settled = _ledger.settle_targets(self.actor, self.targets, used)
        added = _ledger.add_phrases(self.actor, phrases)
        log.info(
            "ledger: settled=%s added=%d",
            [s["status"] for s in settled],
            added,
        )

    async def shutdown(self) -> None:
        if self.wrap_task is not None:
            # 自動で終えた会話は、振り返りを作り終えるまで待ってから閉じる
            with contextlib.suppress(Exception):
                await asyncio.wait_for(asyncio.shield(self.wrap_task), timeout=90)
        self.done.set()
        if self.cur:
            await self.cur.close()
        # 送信待ちのメッセージを送り切ってから止める
        for _ in range(50):
            if self.out.empty():
                break
            await asyncio.sleep(0.05)
        for t in self.tasks:
            t.cancel()
