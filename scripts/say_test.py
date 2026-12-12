# /// script
# requires-python = ">=3.12"
# dependencies = ["websockets==17.4", "bedrock-agentcore==1.23.1", "boto3==1.44.23", "pycognito==2024.5.1"]
# ///
"""デプロイした Runtime に、macOS の say で読み上げた英文で話しかける確認用のスクリプト（macOS 専用）。

英文 4 つを、マイクと同じ速さ（100ms ごと）で流す。発話のあとも無音を送り続け、相手に返事をする
時間を作る。--minutes を 8 分より長くすると、会話の途中で Nova Sonic につなぎ直す様子を確かめられる。

Runtime は idToken の無い接続を切るので、Cognito のユーザーでログインしてから話しかける。
パスワードは端末で入力する（画面には出さない）。ユーザープールの情報は amplify_outputs.json から読む。
署名つき URL は、手元の AWS の認証情報で作る（画面のように presign Lambda は通らない）。

  uv run scripts/say_test.py --runtime-arn arn:aws:bedrock-agentcore:... --email you@example.com
  uv run scripts/say_test.py --runtime-arn ... --email you@example.com --minutes 10
"""

import argparse
import asyncio
import getpass
import json
import pathlib
import subprocess
import tempfile
import time
import uuid

import boto3
import websockets

UTTERANCES = [
    "I went to the gym today.",
    "I did push ups and squats with my trainer.",
    "I am a little tired, but I feel good.",
    "By the way, what exercises did I say I did today?",
]
CHUNK = 3200  # 100ms 分（16kHz の PCM16）
GAP_SEC = 9.0  # 発話のあとに無音を送る長さ（相手が返事をする時間）


def synth(text: str, workdir: pathlib.Path, i: int) -> bytes:
    """say で読み上げ、16kHz の PCM16 にする。"""
    aiff, raw = workdir / f"u{i}.aiff", workdir / f"u{i}.wav"
    subprocess.run(["say", "-v", "Samantha", "-o", str(aiff), text], check=True)
    subprocess.run(
        ["afconvert", "-f", "WAVE", "-d", "LEI16@16000", "-c", "1", str(aiff), str(raw)],
        check=True,
    )
    import wave

    with wave.open(str(raw)) as w:
        return w.readframes(w.getnframes())


def sign_in(outputs_path: str, email: str) -> str:
    """Cognito にログインして idToken を返す（画面と同じ SRP のやり方）。"""
    from pycognito.aws_srp import AWSSRP

    auth = json.loads(pathlib.Path(outputs_path).read_text())["auth"]
    client = boto3.client("cognito-idp", region_name=auth["aws_region"])
    srp = AWSSRP(
        username=email,
        password=getpass.getpass("パスワード: "),
        pool_id=auth["user_pool_id"],
        client_id=auth["user_pool_client_id"],
        client=client,
    )
    return srp.authenticate_user()["AuthenticationResult"]["IdToken"]


def presigned_url(runtime_arn: str, region: str) -> str:
    from bedrock_agentcore.runtime import AgentCoreRuntimeClient

    client = AgentCoreRuntimeClient(region=region)
    return client.generate_presigned_url(
        runtime_arn=runtime_arn, session_id=str(uuid.uuid4()), expires=300
    )


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runtime-arn", required=True)
    ap.add_argument("--email", required=True, help="Cognito のユーザー（メールアドレス）")
    ap.add_argument("--outputs", default="amplify_outputs.json")
    ap.add_argument("--region", default=boto3.Session().region_name or "us-east-1")
    ap.add_argument("--minutes", type=float, default=0, help="英文 4 つを、この時間まで繰り返す")
    args = ap.parse_args()

    id_token = sign_in(args.outputs, args.email)

    with tempfile.TemporaryDirectory() as d:
        clips = [synth(t, pathlib.Path(d), i) for i, t in enumerate(UTTERANCES)]

    t0 = time.monotonic()

    def log(line: str) -> None:
        print(f"{time.monotonic() - t0:6.1f}  {line}", flush=True)

    url = presigned_url(args.runtime_arn, args.region)
    async with websockets.connect(url, max_size=2**20) as ws:
        await ws.send(json.dumps({"type": "config", "idToken": id_token}))
        review: asyncio.Future = asyncio.get_running_loop().create_future()

        async def reader() -> None:
            async for msg in ws:
                if isinstance(msg, bytes):
                    continue  # 相手の音声は使わない
                data = json.loads(msg)
                if data["type"] == "review":
                    review.set_result(data)
                    return
                if data["type"] == "transcript":
                    log(f"{data['role'].upper():8} {data['text']}")
                else:
                    log(json.dumps(data, ensure_ascii=False))

        reader_task = asyncio.create_task(reader())

        async def stream(pcm: bytes) -> None:
            for i in range(0, len(pcm), CHUNK):
                await ws.send(pcm[i : i + CHUNK].ljust(CHUNK, b"\x00"))
                await asyncio.sleep(0.1)

        silence = b"\x00" * int(16000 * 2 * GAP_SEC)
        await stream(silence)
        while True:
            for text, pcm in zip(UTTERANCES, clips, strict=True):
                log(f"{'>>>':8} {text}")
                await stream(pcm)
                await stream(silence)
            if time.monotonic() - t0 >= args.minutes * 60:
                break

        await ws.send(json.dumps({"type": "wrap_up"}))
        data = await asyncio.wait_for(review, timeout=90)
        reader_task.cancel()

    print("\n=== 振り返り")
    print(json.dumps(data, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    asyncio.run(main())
