from review import add_totals, estimate_cost, parse_phrases, parse_used


def test_parse_phrases_with_surrounding_text():
    text = 'Sure:\n{"phrases": [{"said": "I go gym", "natural": "I went to the gym", "note": "過去形"}]}'
    assert parse_phrases(text) == [
        {"said": "I go gym", "natural": "I went to the gym", "note": "過去形"}
    ]


def test_parse_phrases_broken_json_is_empty():
    assert parse_phrases('{"phrases": [') == []


def test_parse_phrases_keeps_up_to_three():
    items = ",".join('{"said": "a", "natural": "b"}' for _ in range(5))
    assert len(parse_phrases('{"phrases": [' + items + "]}")) == 3


def test_parse_used_ignores_unknown_ids():
    text = '{"phrases": [], "used": ["a", "zzz"], "words_used": ["w1"]}'
    assert parse_used(text, {"a", "b"}, "used") == {"a"}
    assert parse_used(text, {"w1"}, "words_used") == {"w1"}


def test_usage_is_added_across_streams():
    a = {"input": {"speechTokens": 10, "textTokens": 1}, "output": {"speechTokens": 5}}
    b = {"input": {"speechTokens": 2}, "output": {"speechTokens": 1, "textTokens": 3}}
    assert add_totals(a, b) == {
        "input": {"speechTokens": 12, "textTokens": 1},
        "output": {"speechTokens": 6, "textTokens": 3},
    }


def test_estimate_cost():
    one_million_each = {
        "input": {"speechTokens": 1_000_000, "textTokens": 0},
        "output": {"speechTokens": 1_000_000, "textTokens": 0},
    }
    assert estimate_cost(one_million_each) == 15.0
