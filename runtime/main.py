"""英会話の練習相手。AgentCore Runtime の WebSocket で、ブラウザと Nova Sonic のあいだを中継する。

## メッセージ

    ブラウザ → {"type":"config", "idToken", "topic"?, "voice"?, "sensitivity"?, "words"?}
                                         接続したら最初に必ず 1 通送る
                                         idToken は Cognito の idToken。本人をここから決める
                                         （無い・正しくないときは、会話を始めずに切る）
                                         words は覚えたい語（文字列、3 つまで）
    ブラウザ → <binary>                  マイク音声（PCM16 LE mono 16kHz）
    ブラウザ → {"type":"wrap_up"}        会話を終えて、振り返りを受け取る

    Runtime → {"type":"ready", "max_session_sec"}
    Runtime → <binary>                   相手の音声（PCM16 LE mono 24kHz）
    Runtime → {"type":"transcript", "role":"user"|"partner", "text"}
    Runtime → {"type":"interrupted"}     割り込まれた。まだ鳴らしていない相手の音声を捨てる
    Runtime → {"type":"renewed", "count"}
                                         Nova Sonic につなぎ直した（会話は続いている）
    Runtime → {"type":"limit"}           上限の時間になったので、会話を終える
    Runtime → {"type":"review", "phrases", "targets", "words", "elapsed_sec",
               "renewals", "usage", "cost_usd"}
    Runtime → {"type":"error", "error"}

AgentCore Runtime の WebSocket は、ブラウザが 1 通送るまで、Runtime からのメッセージが
ブラウザに届かなかった。そのため、最初に config を送ってもらう。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
from typing import Any, cast

from bedrock_agentcore import BedrockAgentCoreApp

from auth import verify_id_token
from conversation import MAX_SESSION_SEC, Conversation, load_targets

logging.basicConfig(level=os.getenv("LOGLEVEL", "INFO"))
log = logging.getLogger("english_partner")

app = BedrockAgentCoreApp()

VOICES = {"matthew", "tiffany", "amy", "olivia"}
SENSITIVITIES = {"HIGH", "MEDIUM", "LOW"}
MAX_TOPIC_CHARS = 300
MAX_WORDS = 3
MAX_WORD_CHARS = 60


def parse_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """最初のメッセージを確かめる。形の合わない値は既定値にするか、捨てる。"""
    topic = cfg.get("topic")
    words: list[dict[str, str]] = []
    raw_words = cfg.get("words")
    if isinstance(raw_words, list):
        for raw in cast(list[Any], raw_words):
            if not isinstance(raw, str):
                continue
            word = " ".join(raw.split())[:MAX_WORD_CHARS]
            if word and all(w["word"].lower() != word.lower() for w in words):
                # 振り返りで「使えたか」を答えてもらうときの id
                words.append({"id": f"w{len(words) + 1}", "word": word})
            if len(words) >= MAX_WORDS:
                break
    return {
        "topic": topic.strip()[:MAX_TOPIC_CHARS] if isinstance(topic, str) else None,
        "voice": cfg.get("voice") if cfg.get("voice") in VOICES else "matthew",
        "sensitivity": (
            cfg.get("sensitivity") if cfg.get("sensitivity") in SENSITIVITIES else "LOW"
        ),
        "words": words,
    }


@app.websocket
async def websocket_handler(websocket: Any, _context: Any) -> None:
    await websocket.accept()
    conv: Conversation | None = None
    try:
        first = await websocket.receive()
        cfg = json.loads(first.get("text") or "{}")
        if not isinstance(cfg, dict) or cfg.get("type") != "config":
            await websocket.send_json({"type": "error", "error": "first message must be config"})
            return
        opts = parse_config(cast(dict[str, Any], cfg))
        # 本人はセッション ID からではなく、検証した idToken から決める（auth.py）
        id_token = cfg.get("idToken")
        actor = await asyncio.to_thread(
            verify_id_token, id_token if isinstance(id_token, str) else ""
        )
        if actor is None:
            # ログインを確かめられない接続では会話を始めない（Nova Sonic と Claude の費用がかかるため）
            await websocket.send_json({"type": "error", "error": "unauthorized"})
            return
        targets = await asyncio.to_thread(load_targets, actor)
        log.info(
            "session start: targets=%d words=%d",
            len(targets),
            len(opts["words"]),
        )
        conv = Conversation(websocket, actor=actor, targets=targets, **opts)
        await conv.start()
        conv.emit({"type": "ready", "max_session_sec": MAX_SESSION_SEC})

        while True:
            msg = await websocket.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            if msg.get("bytes"):
                await conv.on_audio(msg["bytes"])
            elif msg.get("text"):
                data = json.loads(msg["text"])
                if isinstance(data, dict) and data.get("type") == "wrap_up":
                    await conv.wrap_up()
                    break
            if conv.done.is_set():
                break
    except Exception:
        log.exception("handler error")
        with contextlib.suppress(Exception):
            # 例外の中身（ロールの ARN などが入ることがある）はブラウザに返さず、ログにだけ残す
            await websocket.send_json({"type": "error", "error": "internal error"})
    finally:
        if conv:
            await conv.shutdown()
        with contextlib.suppress(Exception):
            await websocket.close()


if __name__ == "__main__":
    app.run()
