import asyncio

import conversation
from conversation import MAX_FRAME_BYTES, MAX_RENEW_FAILURES, Conversation


class FakeStream:
    active = True

    def __init__(self):
        self.sent: list[bytes] = []

    async def send_audio(self, pcm: bytes) -> None:
        self.sent.append(pcm)


def make() -> Conversation:
    return Conversation(
        None, topic=None, voice="matthew", sensitivity="LOW", actor="a" * 16, targets=[], words=[]
    )


def test_oversized_audio_frame_is_dropped():
    conv = make()
    conv.cur = FakeStream()
    asyncio.run(conv.on_audio(b"\x00" * MAX_FRAME_BYTES))
    asyncio.run(conv.on_audio(b"\x00" * (MAX_FRAME_BYTES + 2)))
    assert [len(f) for f in conv.cur.sent] == [MAX_FRAME_BYTES]


def test_conversation_ends_after_repeated_renew_failures(monkeypatch):
    async def run() -> Conversation:
        conv = make()

        async def fail(upto=None):
            raise RuntimeError("cannot open")

        ended = asyncio.Event()

        async def wrap_up():
            ended.set()

        monkeypatch.setattr(conv, "open_stream", fail)
        monkeypatch.setattr(conv, "wrap_up", wrap_up)
        for _ in range(MAX_RENEW_FAILURES):
            await conv.renew()
        await asyncio.wait_for(ended.wait(), 1)
        return conv

    conv = asyncio.run(run())
    assert conv.renew_failures == MAX_RENEW_FAILURES


def test_module_has_no_ledger_without_table():
    assert conversation.LEDGER_TABLE is None


def test_shutdown_waits_for_automatic_wrap_up(monkeypatch):
    async def run() -> list:
        sent: list = []

        class FakeWs:
            async def send_json(self, item):
                sent.append(item)

            async def send_bytes(self, item):
                sent.append(item)

        conv = Conversation(
            FakeWs(), topic=None, voice="matthew", sensitivity="LOW", actor="a" * 16, targets=[], words=[]
        )
        conv.tasks.append(asyncio.create_task(conv.sender()))

        async def slow_wrap_up():
            conv.done.set()
            await asyncio.sleep(0.2)  # 振り返りを作っている時間
            conv.emit({"type": "review"})

        monkeypatch.setattr(conv, "wrap_up", slow_wrap_up)
        conv.end_soon()
        await asyncio.sleep(0)
        await conv.shutdown()
        return sent

    assert {"type": "review"} in asyncio.run(run())
