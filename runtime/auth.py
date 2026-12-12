"""接続してきた本人を、Cognito の idToken から決める。

本人をセッション ID から決めてはいけない。セッション ID は署名つき URL のクエリに入っているが、
AgentCore は、署名の対象にならない同じ名前のヘッダー（X-Amzn-Bedrock-AgentCore-Runtime-Session-Id）が
付いていると、そちらを使う（実測）。ブラウザの WebSocket はヘッダーを付けられないが、スクリプトから
接続すれば付けられるので、セッション ID は誰でも選べる値として扱う。

そのため、ブラウザには最初の設定のメッセージで idToken を送ってもらい、ここで検証する。
"""

from __future__ import annotations

import hashlib
import logging
import os
from functools import cache
from typing import Protocol

import jwt

log = logging.getLogger(__name__)

REGION = os.getenv("AWS_REGION", "us-east-1")
USER_POOL_ID = os.getenv("USER_POOL_ID", "")
USER_POOL_CLIENT_ID = os.getenv("USER_POOL_CLIENT_ID", "")
if not (USER_POOL_ID and USER_POOL_CLIENT_ID):
    # 設定が無いと、すべての idToken を受け付けない（会話も始まらない）。設定漏れに気づけるように残す
    log.warning("USER_POOL_ID / USER_POOL_CLIENT_ID is not set; every id token is rejected")


class JwksClient(Protocol):
    """署名の公開鍵を返すもの（jwt.PyJWKClient と、テストの偽物）。"""

    def get_signing_key_from_jwt(self, token: str) -> jwt.PyJWK: ...


def actor_of(sub: str) -> str:
    """本人の ID。Cognito の sub をそのまま記録やログに残さないよう、ハッシュの先頭 16 桁にする。"""
    return hashlib.sha256(sub.encode()).hexdigest()[:16]


@cache
def _jwks_client() -> jwt.PyJWKClient:
    url = f"https://cognito-idp.{REGION}.amazonaws.com/{USER_POOL_ID}/.well-known/jwks.json"
    # 公開鍵は取得したものを使い回す（鍵 ID が変わったときだけ取り直す）
    return jwt.PyJWKClient(url, cache_keys=True, timeout=5)


def verify_id_token(token: str, jwks_client: JwksClient | None = None) -> str | None:
    """idToken を検証し、本人の ID を返す。検証できなければ None。

    確かめること: 署名（ユーザープールの公開鍵）、有効期限、発行元（ユーザープール）、
    対象のクライアント ID（aud）、トークンの種類（id。access トークンは受けない）。
    """
    if not (token and USER_POOL_ID and USER_POOL_CLIENT_ID):
        return None
    try:
        key = (jwks_client or _jwks_client()).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token,
            key,
            algorithms=["RS256"],
            audience=USER_POOL_CLIENT_ID,
            issuer=f"https://cognito-idp.{REGION}.amazonaws.com/{USER_POOL_ID}",
            options={"require": ["exp", "iss", "aud", "sub", "token_use"]},
            # 端末と Cognito の時計のずれを数秒だけ許す
            leeway=5,
        )
    except jwt.PyJWTError as e:
        log.info("id token rejected: %s", type(e).__name__)
        return None
    if claims.get("token_use") != "id":
        return None
    return actor_of(str(claims["sub"]))
