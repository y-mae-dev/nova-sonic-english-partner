from main import parse_config


def test_defaults_for_bad_values():
    opts = parse_config({"type": "config", "voice": "nobody", "sensitivity": "MAX", "topic": 3})
    assert opts == {"topic": None, "voice": "matthew", "sensitivity": "LOW", "words": []}


def test_words_are_trimmed_deduped_and_capped():
    opts = parse_config(
        {"words": ["  anticipate ", "Anticipate", 5, "abundant", "eschew", "extra"]}
    )
    assert opts["words"] == [
        {"id": "w1", "word": "anticipate"},
        {"id": "w2", "word": "abundant"},
        {"id": "w3", "word": "eschew"},
    ]


def test_topic_is_cut():
    assert len(parse_config({"topic": "a" * 1000})["topic"]) == 300
