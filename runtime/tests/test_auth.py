import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

import auth

POOL, CLIENT = "us-east-1_example", "exampleclient"
ISS = f"https://cognito-idp.us-east-1.amazonaws.com/{POOL}"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeJwks:
    """公開鍵の取得の代わり。ネットワークにつながない。"""

    def get_signing_key_from_jwt(self, token: str) -> jwt.PyJWK:
        return jwt.PyJWK(RSAAlgorithm.to_jwk(KEY.public_key(), as_dict=True), "RS256")


@pytest.fixture(autouse=True)
def pool(monkeypatch):
    monkeypatch.setattr(auth, "USER_POOL_ID", POOL)
    monkeypatch.setattr(auth, "USER_POOL_CLIENT_ID", CLIENT)
    monkeypatch.setattr(auth, "REGION", "us-east-1")


def token(key: rsa.RSAPrivateKey = KEY, update: dict[str, object] | None = None) -> str:
    claims: dict[str, object] = {
        "sub": "user-1",
        "iss": ISS,
        "aud": CLIENT,
        "token_use": "id",
        "exp": int(time.time()) + 300,
        **(update or {}),
    }
    return jwt.encode(claims, key, algorithm="RS256")


def verify(t: str) -> str | None:
    return auth.verify_id_token(t, FakeJwks())


def test_valid_id_token_gives_actor():
    assert verify(token()) == auth.actor_of("user-1")


@pytest.mark.parametrize(
    "bad",
    [
        {"aud": "otherclient"},
        {"iss": "https://cognito-idp.us-east-1.amazonaws.com/us-east-1_other"},
        {"token_use": "access"},
        {"exp": int(time.time()) - 10},
    ],
)
def test_rejects_wrong_claims(bad):
    assert verify(token(update=bad)) is None


def test_rejects_wrong_signature():
    assert verify(token(key=OTHER_KEY)) is None


def test_rejects_empty_and_garbage():
    assert verify("") is None
    assert verify("not-a-jwt") is None


@pytest.mark.parametrize("missing", ["USER_POOL_ID", "USER_POOL_CLIENT_ID"])
def test_rejects_every_token_when_pool_is_not_configured(monkeypatch, missing):
    monkeypatch.setattr(auth, missing, "")
    assert verify(token()) is None


def test_allows_small_clock_skew():
    # 期限を 3 秒過ぎた idToken は、時計のずれの範囲として受け付ける
    assert verify(token(update={"exp": int(time.time()) - 3})) == auth.actor_of("user-1")


def test_actor_is_sha256_prefix_of_sub():
    assert auth.actor_of("user-1") == "c6c289e49e9c05b2"
