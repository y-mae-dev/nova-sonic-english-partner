"""振り返り（Claude の返事）の読み取りと、使用量からの費用の目安。"""

from __future__ import annotations

import json
import re
from typing import Any, cast

#: usageEvent の total（{input: {speechTokens, textTokens}, output: {...}}）
Totals = dict[str, dict[str, int]]

MAX_PHRASES = 3

# Nova 2.5 Sonic の単価（USD / 100 万トークン）。AWS Pricing API の us-east-1 の値（2026-12-13 に確認）。
# 文字の出力だけは 2.5 の項目が取れなかったので、価格が同じと発表されている Nova 2 Sonic の値を使っている
PRICE = {"speech_in": 3.0, "speech_out": 12.0, "text_in": 0.33, "text_out": 2.75}


def _json_object(text: str) -> dict[str, Any] | None:
    """返事の中の JSON を取り出す。前後に説明が付いていても読めるようにする。"""
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        data: Any = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    return cast(dict[str, Any], data) if isinstance(data, dict) else None


def parse_phrases(text: str) -> list[dict[str, str]]:
    """言えなかった表現を取り出す。形が崩れていたら空にする（会話の記録は止めない）。"""
    data = _json_object(text)
    phrases: Any = data.get("phrases") if data else None
    if not isinstance(phrases, list):
        return []
    out: list[dict[str, str]] = []
    for raw in cast(list[Any], phrases)[:MAX_PHRASES]:
        if not isinstance(raw, dict):
            continue
        p = cast(dict[str, Any], raw)
        if p.get("said") and p.get("natural"):
            out.append(
                {
                    "said": str(p["said"]),
                    "natural": str(p["natural"]),
                    "note": str(p.get("note", "")),
                }
            )
    return out


def parse_used(text: str, ids: set[str], key: str) -> set[str]:
    """自分で言えた表現（key="used"）や語（key="words_used"）の id を取り出す。

    渡していない id は捨てる。形が崩れていたら、言えなかったものとして扱う。
    """
    data = _json_object(text)
    used: Any = data.get(key) if data else None
    if not isinstance(used, list):
        return set()
    return {str(u) for u in cast(list[Any], used)} & ids


def add_totals(a: Totals, b: Totals) -> Totals:
    """接続ごとの使用量を足す。つなぎ直すと、使用量は 0 から数え直しになる。"""
    out: Totals = {}
    for side in ("input", "output"):
        out[side] = {
            k: a.get(side, {}).get(k, 0) + b.get(side, {}).get(k, 0)
            for k in ("speechTokens", "textTokens")
        }
    return out


def estimate_cost(totals: Totals) -> float:
    """Nova Sonic の分の費用の目安（USD）。振り返りと Runtime の分は含まない。"""
    i, o = totals.get("input", {}), totals.get("output", {})
    usd = (
        i.get("speechTokens", 0) * PRICE["speech_in"]
        + o.get("speechTokens", 0) * PRICE["speech_out"]
        + i.get("textTokens", 0) * PRICE["text_in"]
        + o.get("textTokens", 0) * PRICE["text_out"]
    ) / 1_000_000
    return round(usd, 4)
