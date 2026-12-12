# ruff: noqa: E501  プロンプトの本文は折り返さない（改行がそのままモデルに渡るため）
"""相手（Nova Sonic）への指示と、会話のあとの振り返り（Claude）への指示。

相手には聞き役に回ってもらう。指示しないと 1 ターンに 2〜3 文話し、こちらが話す時間が減る。
"""

from __future__ import annotations

import json
from typing import Any

# 自分のレベルや話したい場面に合わせて書き換える（B1 は CEFR の中級の入り口）
SYSTEM_PROMPT = """You are my English conversation partner. We are two friends catching up at night, chatting casually about our day.
I'm a Japanese learner of English at around B1 level, and I want to practice natural everyday conversation.

- Talk like a friend, not a teacher. React naturally and share a little about yourself sometimes, but let me do most of the talking.
- Keep each of your turns to one or two short sentences, with at most one question.
- Use everyday words.
- If I make a mistake, just rephrase it naturally in your reply. Never stop to explain grammar.
- If I get stuck or ask "how do you say ...", casually give me a natural way to say it, then keep going.
- Be patient with long pauses. Don't rush me."""

# 話題は日本語のまま渡し、英語で切り出してもらう
TOPIC_INTRO = "Here is a hint about what I want to talk about. Use it to start the chat, in English: "

# 言えなかった表現。初めての回は相手が使って見せ（model）、2 回目からは言いたくなる場面を作る（elicit）
TARGETS_HEAD = """

I've struggled with these expressions before. Work them in quietly. Never mention that you are doing this, never correct me about them, and keep chatting as a friend:
"""
TARGETS_MODEL = "- Use this expression yourself once, naturally, somewhere in your replies: "
TARGETS_ELICIT = "- Once, steer the chat to a moment where I would naturally want to say this, and let me say it. Don't say it first, and don't quiz me: "

# 覚えたい語。相手がまず使って見せ、何ターンかあとに、答えにその語が要る質問をする
WORDS_HEAD = """

I'm also learning these English words. For each word, do two things during our conversation, one word at a time:
1. Use the word yourself once, naturally, in one of your replies.
2. A few turns later, ask me one question where I would naturally need to use that word in my answer.
Never explain what the words mean, never quiz me on them, and never mention that you are doing this. If a word doesn't fit the conversation at all, skip it.
"""

REVIEW_PROMPT = """Below is a transcript of English conversation practice between a Japanese learner (USER, around B1) and a partner (ASSISTANT).
Pick up to 3 things the USER struggled to say or said unnaturally. Prefer expressions they could not find over minor grammar slips.
Return only JSON in this shape, with no other text:
{"phrases": [{"said": "<what the user said>", "natural": "<a natural way to say it>", "note": "<a short note in Japanese>"}]}

Transcript:
"""

REVIEW_TARGETS = """
The USER has been practicing these expressions (id: expression):
{targets}
For each one, decide whether the USER said it (or the same pattern with small wording changes) on their own.
Do not count it if the ASSISTANT had used it in the turn right before the USER said it (that is just echoing).
Add their ids to "used" in the JSON, e.g. {{"phrases": [...], "used": ["<id>"]}}. Use an empty list if none.
"""

REVIEW_WORDS = """
The USER is also learning these words (id: word):
{words}
For each one, decide whether the USER used the word (any inflected form counts) in their own sentence.
Do not count it if the USER only repeated the ASSISTANT's sentence word for word.
Add their ids to "words_used" in the JSON, e.g. {{"phrases": [...], "words_used": ["<id>"]}}. Use an empty list if none.
"""


def build_system_prompt(
    topic: str | None,
    targets: list[dict[str, Any]] | None = None,
    words: list[dict[str, str]] | None = None,
) -> str:
    """相手への指示。話題・言えなかった表現・覚えたい語を、あるものだけ足す。"""
    prompt = SYSTEM_PROMPT
    if topic and topic.strip():
        prompt += "\n\n" + TOPIC_INTRO + topic.strip()
    if targets:
        prompt += TARGETS_HEAD + "\n".join(
            (TARGETS_MODEL if t["stage"] == "model" else TARGETS_ELICIT)
            + json.dumps(t["natural"], ensure_ascii=False)
            for t in targets
        )
    if words:
        prompt += WORDS_HEAD + "\n".join(
            "- " + json.dumps(w["word"], ensure_ascii=False) for w in words
        )
    return prompt


def build_review_prompt(
    transcript: str,
    targets: list[dict[str, Any]] | None = None,
    words: list[dict[str, str]] | None = None,
) -> str:
    """振り返りの指示。言えたかの判定は、会話ログより前に置く。"""
    extra = ""
    if targets:
        extra += REVIEW_TARGETS.format(
            targets="\n".join(
                f"{t['phrase_id']}: {json.dumps(t['natural'], ensure_ascii=False)}"
                for t in targets
            )
        )
    if words:
        extra += REVIEW_WORDS.format(
            words="\n".join(
                f"{w['id']}: {json.dumps(w['word'], ensure_ascii=False)}" for w in words
            )
        )
    prompt = REVIEW_PROMPT
    if extra:
        # "Transcript:" の直後は会話ログだけにする
        head, sep, tail = prompt.rpartition("Transcript:")
        prompt = head + extra + "\n" + sep + tail
    return prompt + transcript
