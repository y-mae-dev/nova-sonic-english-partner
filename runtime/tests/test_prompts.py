from prompts import build_review_prompt, build_system_prompt


def test_system_prompt_adds_only_what_is_given():
    assert "hint" not in build_system_prompt(None)
    p = build_system_prompt(
        "週末の予定",
        targets=[
            {"natural": "I've been through something similar", "stage": "model"},
            {"natural": "the exam was two hours long", "stage": "elicit"},
        ],
        words=[{"id": "w1", "word": "anticipate"}],
    )
    assert "週末の予定" in p
    assert "Use this expression yourself once" in p
    assert "steer the chat" in p
    assert '"anticipate"' in p


def test_review_prompt_keeps_transcript_last():
    p = build_review_prompt(
        "USER: hi\nASSISTANT: hello",
        targets=[{"phrase_id": "abc", "natural": "x"}],
        words=[{"id": "w1", "word": "abundant"}],
    )
    assert p.endswith("Transcript:\nUSER: hi\nASSISTANT: hello")
    assert p.index("abc:") < p.index("Transcript:")
    assert p.index("w1:") < p.index("Transcript:")
