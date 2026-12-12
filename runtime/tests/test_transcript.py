from transcript import MAX_HISTORY_BYTES, Transcript


def make(*turns: tuple[str, str]) -> Transcript:
    t = Transcript()
    for role, text in turns:
        t.add(role, text)
    return t


def test_same_speaker_is_joined():
    t = make(("ASSISTANT", "Hi."), ("ASSISTANT", "How was your day?"))
    assert t.turns == [{"role": "ASSISTANT", "text": "Hi. How was your day?"}]


def test_answered_count_stops_before_pending_user():
    t = make(("USER", "I went to the gym."), ("ASSISTANT", "Nice!"), ("USER", "What did I do?"))
    assert t.answered_count() == 2
    assert t.pending_user_text(since=2) == "What did I do?"


def test_nothing_pending_after_partner_answered():
    t = make(("USER", "Hello."), ("ASSISTANT", "Hi!"))
    assert t.answered_count() == 2
    assert t.pending_user_text(since=2) == ""


def test_history_starts_with_user():
    t = make(("ASSISTANT", "Hi!"), ("USER", "Hello."))
    events = t.history_events("p")
    first = events[0]["contentStart"]
    assert first["role"] == "USER" and first["interactive"] is False
    assert events[1]["textInput"]["content"] == "Hi."


def test_history_drops_oldest_over_limit():
    t = Transcript()
    for i in range(400):
        t.add("USER" if i % 2 == 0 else "ASSISTANT", f"{i} " + "x" * 300)
    texts = [e["textInput"]["content"] for e in t.history_events("p") if "textInput" in e]
    assert len("".join(texts).encode()) < MAX_HISTORY_BYTES
    assert texts[-1].startswith("399 ")
