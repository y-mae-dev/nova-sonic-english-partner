"""Nova Sonic との双方向ストリーム 1 本分。

boto3 は双方向ストリーミングに対応していないので、AWS が Python 向けに公開している
実験的な SDK（aws_sdk_bedrock_runtime）を使う。
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import time
import uuid

import boto3
from aws_sdk_bedrock_runtime.client import (
    BedrockRuntimeClient,
    InvokeModelWithBidirectionalStreamOperationInput,
)
from aws_sdk_bedrock_runtime.config import Config
from aws_sdk_bedrock_runtime.models import (
    BidirectionalInputPayloadPart,
    InvokeModelWithBidirectionalStreamInputChunk,
)
from smithy_aws_core.identity.components import (
    AWSCredentialsIdentity,
    AWSIdentityProperties,
)
from smithy_core.aio.interfaces.identity import IdentityResolver

log = logging.getLogger(__name__)

MODEL_ID = os.getenv("SONIC_MODEL_ID", "amazon.nova-2-5-sonic")
IN_RATE = 16000  # マイクの音声（PCM16 mono）
OUT_RATE = 24000  # 相手の音声（PCM16 mono）


def _normalize(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalnum())


def is_injected_echo(stream: SonicStream, text: str) -> bool:
    """send_text で渡した発話が、自分の発話の文字起こしとして戻ってきたものか。"""
    return _normalize(text) in stream.injected


class Boto3CredentialsResolver(
    IdentityResolver[AWSCredentialsIdentity, AWSIdentityProperties]
):
    """boto3 の認証情報を SDK に渡す。

    SDK の EnvironmentCredentialsResolver は最初に読んだ値を持ち続けるので、
    長く使うクライアントでは期限切れの認証情報が残る。boto3 に任せれば、手元の
    プロファイルでも Runtime のロールでも同じコードで動き、期限前の更新も boto3 が行う。
    """

    def __init__(self, session: boto3.Session | None = None):
        self._session = session or boto3.Session()

    async def get_identity(
        self, *, properties: AWSIdentityProperties
    ) -> AWSCredentialsIdentity:
        creds = self._session.get_credentials()
        if creds is None:
            raise RuntimeError("AWS credentials not found")
        frozen = creds.get_frozen_credentials()
        return AWSCredentialsIdentity(
            access_key_id=frozen.access_key,
            secret_access_key=frozen.secret_key,
            session_token=frozen.token,
        )


def make_client(region: str) -> BedrockRuntimeClient:
    return BedrockRuntimeClient(
        config=Config(
            endpoint_uri=f"https://bedrock-runtime.{region}.amazonaws.com",
            region=region,
            aws_credentials_identity_resolver=Boto3CredentialsResolver(),
        )
    )


class SonicStream:
    """Nova Sonic との接続 1 本。1 本 8 分で切れるので、長い会話ではつなぎ直して使う。

    受け取ったイベントは events に入る。接続が閉じると {"_closed": 理由} が入る。
    """

    def __init__(
        self,
        client: BedrockRuntimeClient,
        *,
        system_prompt: str,
        history_events: list[dict],
        voice: str,
        sensitivity: str,
    ):
        self._client = client
        self._system = system_prompt
        self._history = history_events
        self._voice = voice
        self._sensitivity = sensitivity
        self.prompt_name = str(uuid.uuid4())
        self._audio_name = str(uuid.uuid4())
        self._stream = None
        self._send_lock = asyncio.Lock()
        self._reader: asyncio.Task | None = None
        self.active = False
        self.opened_at = 0.0
        self.events: asyncio.Queue[dict] = asyncio.Queue()
        #: send_text で渡した発話。文字起こしとして戻ってきても二重に数えない
        self.injected: set[str] = set()

    async def open(self) -> None:
        """接続を開き、指示・会話の履歴を送ってから、マイク音声の入口を開ける。"""
        self._stream = await self._client.invoke_model_with_bidirectional_stream(
            InvokeModelWithBidirectionalStreamOperationInput(model_id=MODEL_ID)
        )
        self.active = True
        self.opened_at = time.monotonic()
        sys_name = str(uuid.uuid4())
        setup = [
            {
                "sessionStart": {
                    "inferenceConfiguration": {
                        "maxTokens": 1024,
                        "topP": 0.9,
                        "temperature": 0.7,
                    },
                    "turnDetectionConfiguration": {
                        "endpointingSensitivity": self._sensitivity
                    },
                }
            },
            {
                "promptStart": {
                    "promptName": self.prompt_name,
                    "textOutputConfiguration": {"mediaType": "text/plain"},
                    "audioOutputConfiguration": {
                        "mediaType": "audio/lpcm",
                        "sampleRateHertz": OUT_RATE,
                        "sampleSizeBits": 16,
                        "channelCount": 1,
                        "voiceId": self._voice,
                        "encoding": "base64",
                        "audioType": "SPEECH",
                    },
                }
            },
            {
                "contentStart": {
                    "promptName": self.prompt_name,
                    "contentName": sys_name,
                    "type": "TEXT",
                    "interactive": True,
                    "role": "SYSTEM",
                    "textInputConfiguration": {"mediaType": "text/plain"},
                }
            },
            {
                "textInput": {
                    "promptName": self.prompt_name,
                    "contentName": sys_name,
                    "content": self._system,
                }
            },
            {"contentEnd": {"promptName": self.prompt_name, "contentName": sys_name}},
        ]
        # promptName は接続ごとに違うので、履歴のイベントもこの接続の名前に差し替える
        for ev in self._history:
            body = next(iter(ev.values()))
            body["promptName"] = self.prompt_name
            setup.append(ev)
        setup.append(
            {
                "contentStart": {
                    "promptName": self.prompt_name,
                    "contentName": self._audio_name,
                    "type": "AUDIO",
                    "interactive": True,
                    "role": "USER",
                    "audioInputConfiguration": {
                        "mediaType": "audio/lpcm",
                        "sampleRateHertz": IN_RATE,
                        "sampleSizeBits": 16,
                        "channelCount": 1,
                        "audioType": "SPEECH",
                        "encoding": "base64",
                    },
                }
            }
        )
        for ev in setup:
            await self._send(ev)
        self._reader = asyncio.create_task(self._read())

    async def send_audio(self, pcm: bytes) -> None:
        await self._send(
            {
                "audioInput": {
                    "promptName": self.prompt_name,
                    "contentName": self._audio_name,
                    "content": base64.b64encode(pcm).decode(),
                }
            }
        )

    async def send_text(self, text: str) -> None:
        """自分の発話を文字で渡して、返事をさせる（マイク音声と同じ接続で混ぜられる）。

        つなぎ直す前に返事をもらえなかった発話を、新しい接続に渡すのに使う。
        """
        name = str(uuid.uuid4())
        self.injected.add(_normalize(text))
        for ev in (
            {
                "contentStart": {
                    "promptName": self.prompt_name,
                    "contentName": name,
                    "type": "TEXT",
                    "interactive": True,
                    "role": "USER",
                    "textInputConfiguration": {"mediaType": "text/plain"},
                }
            },
            {
                "textInput": {
                    "promptName": self.prompt_name,
                    "contentName": name,
                    "content": text,
                }
            },
            {"contentEnd": {"promptName": self.prompt_name, "contentName": name}},
        ):
            await self._send(ev)

    async def close(self) -> None:
        if not self.active:
            return
        try:
            for ev in (
                {
                    "contentEnd": {
                        "promptName": self.prompt_name,
                        "contentName": self._audio_name,
                    }
                },
                {"promptEnd": {"promptName": self.prompt_name}},
                {"sessionEnd": {}},
            ):
                await self._send(ev)
            await self._stream.input_stream.close()
        except Exception as e:
            # 閉じる途中で、相手が先に接続を切っていることがある
            log.info("close: %s", e)
        finally:
            # 受け取りのタスクは cancel しない。受け取りの途中で止めると、awscrt が
            # InvalidStateError を出す。相手が閉じれば _read は自然に抜ける
            self.active = False

    def age(self) -> float:
        """接続を開いてからの秒数。"""
        return time.monotonic() - self.opened_at

    async def _send(self, event: dict) -> None:
        if not self.active:
            return
        chunk = InvokeModelWithBidirectionalStreamInputChunk(
            value=BidirectionalInputPayloadPart(
                bytes_=json.dumps({"event": event}).encode()
            )
        )
        async with self._send_lock:
            await self._stream.input_stream.send(chunk)

    async def _read(self) -> None:
        try:
            while self.active:
                out = await self._stream.await_output()
                result = await out[1].receive()
                if result.value and result.value.bytes_:
                    data = json.loads(result.value.bytes_.decode())
                    if "event" in data:
                        await self.events.put(data["event"])
        except asyncio.CancelledError:
            raise
        except Exception as e:
            await self.events.put({"_closed": f"{type(e).__name__}: {e}"[:300]})
        else:
            await self.events.put({"_closed": "ended"})
        finally:
            self.active = False
