"""言えなかった表現の記録（DynamoDB）。

振り返りで出た表現を溜め、次のセッション（次に接続したとき）の開始時に古い順に 2 つ読み、相手に使ってもらう。

- 初めての回は、相手が返事の中で使って見せる（model）
- 2 回目からは、こちらがその表現を言いたくなる場面を相手が作る（elicit）
- 自分で言えたら卒業（graduated）。5 回使ってもらっても言えなければ保留（shelved）にして、
  同じ表現ばかりにならないようにする

誰の記録かは、検証した idToken から決めた本人の ID で決める（auth.py）。

判定の規則は関数に分け、DynamoDB を触るのは LedgerStore だけにしている。
"""

from __future__ import annotations

import hashlib
import re
import time
from typing import Any

MAX_TARGETS = 2
MAX_SHOWN = 5
# 振り返りのモデルが返した文字列を、この長さで切ってから残す
MAX_TEXT_CHARS = 200

def phrase_id(natural: str) -> str:
    """同じ表現を 2 件にしないためのキー。大文字・小文字、句読点、空白の違いは同じとみなす。"""
    norm = re.sub(r"[^a-z0-9' ]+", " ", natural.lower())
    norm = re.sub(r"\s+", " ", norm).strip()
    return hashlib.sha256(norm.encode()).hexdigest()[:16]


def pick_targets(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """今回使ってもらう表現。溜まった順に 2 つまで。"""
    active = [i for i in items if i.get("status") == "active"]
    active.sort(key=lambda i: (i.get("created_at", 0), i.get("phrase_id", "")))
    return active[:MAX_TARGETS]


def stage(item: dict[str, Any]) -> str:
    return "model" if int(item.get("shown", 0)) == 0 else "elicit"


def settle(item: dict[str, Any], used: bool) -> dict[str, Any]:
    """使ってもらった表現 1 つの、会話のあとの状態。"""
    shown = int(item.get("shown", 0)) + 1
    if used:
        status = "graduated"
    elif shown >= MAX_SHOWN:
        status = "shelved"
    else:
        status = "active"
    return {"shown": shown, "status": status}


class LedgerStore:
    """DynamoDB のテーブル。パーティションキー actor、ソートキー phrase_id。"""

    def __init__(self, table: Any):
        self.table = table

    def load(self, actor: str) -> list[dict[str, Any]]:
        from boto3.dynamodb.conditions import Key

        items: list[dict[str, Any]] = []
        kwargs: dict[str, Any] = {"KeyConditionExpression": Key("actor").eq(actor)}
        while True:
            res = self.table.query(**kwargs)
            items += res.get("Items", [])
            if "LastEvaluatedKey" not in res:
                return items
            kwargs["ExclusiveStartKey"] = res["LastEvaluatedKey"]

    def settle_targets(
        self, actor: str, targets: list[dict[str, Any]], used_ids: set[str]
    ) -> list[dict[str, Any]]:
        now = int(time.time())
        out = []
        for t in targets:
            nxt = settle(t, t["phrase_id"] in used_ids)
            self.table.update_item(
                Key={"actor": actor, "phrase_id": t["phrase_id"]},
                UpdateExpression="SET shown = :s, #st = :st, updated_at = :now",
                ExpressionAttributeNames={"#st": "status"},
                ExpressionAttributeValues={
                    ":s": nxt["shown"],
                    ":st": nxt["status"],
                    ":now": now,
                },
            )
            out.append({"phrase_id": t["phrase_id"], **nxt})
        return out

    def add_phrases(self, actor: str, phrases: list[dict[str, str]]) -> int:
        """新しく出た表現を足し、足した数を返す。同じ表現があれば（卒業・保留でも）足さない。"""
        from botocore.exceptions import ClientError

        now = int(time.time())
        added = 0
        for p in phrases:
            try:
                self.table.put_item(
                    Item={
                        "actor": actor,
                        "phrase_id": phrase_id(p["natural"]),
                        "natural": p["natural"][:MAX_TEXT_CHARS],
                        "said": p["said"][:MAX_TEXT_CHARS],
                        "note": p.get("note", "")[:MAX_TEXT_CHARS],
                        "status": "active",
                        "shown": 0,
                        "created_at": now,
                        "updated_at": now,
                    },
                    ConditionExpression="attribute_not_exists(phrase_id)",
                )
                added += 1
            except ClientError as e:
                if e.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                    raise
        return added
