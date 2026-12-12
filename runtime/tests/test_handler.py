import asyncio
import json

import main


class FakeWs:
    def __init__(self, first: dict):
        self.first = first
        self.sent: list = []

    async def accept(self):
        pass

    async def receive(self):
        return {"text": json.dumps(self.first)}

    async def send_json(self, item):
        self.sent.append(item)

    async def close(self):
        pass


def test_rejects_connection_without_valid_id_token(monkeypatch):
    called = []
    monkeypatch.setattr(main, "verify_id_token", lambda token: None)
    monkeypatch.setattr(main, "load_targets", lambda actor: called.append(actor) or [])
    monkeypatch.setattr(main, "Conversation", lambda *a, **k: called.append("conversation"))
    ws = FakeWs({"type": "config", "idToken": "bad"})
    asyncio.run(main.websocket_handler(ws, None))
    assert ws.sent == [{"type": "error", "error": "unauthorized"}]
    assert called == []  # 記録も読まず、会話も作らない


def test_rejects_first_message_that_is_not_config():
    ws = FakeWs({"type": "hello"})
    asyncio.run(main.websocket_handler(ws, None))
    assert ws.sent == [{"type": "error", "error": "first message must be config"}]
