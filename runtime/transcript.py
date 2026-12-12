"""会話ログ。つなぎ直すときに新しい接続へ渡す履歴と、返事待ちの発話もここから作る。"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any

#: {"role": "USER" | "ASSISTANT", "text": str}
Turn = dict[str, str]
#: Nova Sonic への入力イベント 1 つ（"event" の中身）
Event = dict[str, Any]

# 新しい接続に渡す履歴の上限。公式サンプルの既定（200KB）より小さくしている。
# 20 分の雑談でも数 KB なので、上限に当たるのは想定より長い会話のときだけ
MAX_HISTORY_BYTES = 64 * 1024


@dataclass
class Transcript:
    """Nova Sonic の textOutput を発話ごとにまとめたもの。

    Nova Sonic は 1 回の返事を文ごとに分けて送ってくるので、同じ話者が続く間は 1 つにつなげる。
    """

    turns: list[Turn] = field(default_factory=lambda: list[Turn]())

    def add(self, role: str, text: str) -> None:
        text = text.strip()
        if not text:
            return
        if self.turns and self.turns[-1]["role"] == role:
            self.turns[-1]["text"] += " " + text
        else:
            self.turns.append({"role": role, "text": text})

    def user_lines(self) -> list[str]:
        return [t["text"] for t in self.turns if t["role"] == "USER"]

    def as_text(self) -> str:
        """振り返りに渡す形（USER: / ASSISTANT: の行）。"""
        return "\n".join(f"{t['role']}: {t['text']}" for t in self.turns)

    def answered_count(self) -> int:
        """相手が返事を済ませたところまでの発話の数。末尾に続く USER は返事待ち。"""
        n = len(self.turns)
        while n and self.turns[n - 1]["role"] == "USER":
            n -= 1
        return n

    def pending_user_text(self, since: int) -> str:
        """since 以降の自分の発話（まだ返事をもらっていない分）。"""
        return " ".join(t["text"] for t in self.turns[since:] if t["role"] == "USER")

    def history_events(self, prompt_name: str, upto: int | None = None) -> list[Event]:
        """新しい接続に渡す会話の履歴（interactive=false の TEXT）。"""
        turns = list(self.turns[:upto])
        # 上限を超えたら古いほうから落とす
        while turns and len(json.dumps(turns).encode()) > MAX_HISTORY_BYTES:
            turns.pop(0)
        # 履歴が USER から始まる必要があるかは公式ドキュメントで確かめられなかったので、
        # USER から始まるようにそろえておく
        if turns and turns[0]["role"] != "USER":
            turns.insert(0, {"role": "USER", "text": "Hi."})
        events: list[Event] = []
        for t in turns:
            name = str(uuid.uuid4())
            events += [
                {
                    "contentStart": {
                        "promptName": prompt_name,
                        "contentName": name,
                        "type": "TEXT",
                        "role": t["role"],
                        "interactive": False,
                        "textInputConfiguration": {"mediaType": "text/plain"},
                    }
                },
                {
                    "textInput": {
                        "promptName": prompt_name,
                        "contentName": name,
                        "content": t["text"],
                    }
                },
                {"contentEnd": {"promptName": prompt_name, "contentName": name}},
            ]
        return events
