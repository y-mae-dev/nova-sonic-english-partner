import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

import auth

POOL, CLIENT = "us-east-1_example", "exampleclient"
ISS = f"https://cognito-idp.us-east-1.amazonaws.com/{POOL}"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeJwks:
    """公開鍵の取得の代わり。ネットワークにつながない。"""

    def get_signing_key_from_jwt(self, token):
        return type("K", (), {"key": KEY.public_key()})()


@pytest.fixture(autouse=True)
def pool(monkeypatch):
    monkeypatch.setattr(auth, "USER_POOL_ID", POOL)
    monkeypatch.setattr(auth, "USER_POOL_CLIENT_ID", CLIENT)
    monkeypatch.setattr(auth, "REGION", "us-east-1")


def token(key=KEY, **overrides):
    claims = {
        "sub": "user-1",
        "iss": ISS,
        "aud": CLIENT,
        "token_use": "id",
        "exp": int(time.time()) + 300,
        **overrides,
    }
    return jwt.encode(claims, key, algorithm="RS256")


def verify(t):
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
    assert verify(token(**bad)) is None


def test_rejects_wrong_signature():
    assert verify(token(key=OTHER_KEY)) is None


def test_rejects_empty_and_garbage():
    assert verify("") is None
    assert verify("not-a-jwt") is None
