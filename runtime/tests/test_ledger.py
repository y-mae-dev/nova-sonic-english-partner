from ledger import (
    MAX_SHOWN,
    LedgerStore,
    phrase_id,
    pick_targets,
    settle,
    stage,
)

ACTOR = "0123456789abcdef"


def test_phrase_id_ignores_case_and_punctuation():
    assert phrase_id("I've been there!") == phrase_id("i've  been there")


def test_pick_targets_oldest_two_active():
    items = [
        {"phrase_id": "c", "status": "active", "created_at": 3},
        {"phrase_id": "a", "status": "active", "created_at": 1},
        {"phrase_id": "x", "status": "graduated", "created_at": 0},
        {"phrase_id": "b", "status": "active", "created_at": 2},
    ]
    assert [i["phrase_id"] for i in pick_targets(items)] == ["a", "b"]


def test_stage_and_settle():
    assert stage({"shown": 0}) == "model"
    assert stage({"shown": 1}) == "elicit"
    assert settle({"shown": 0}, used=True) == {"shown": 1, "status": "graduated"}
    assert settle({"shown": 0}, used=False) == {"shown": 1, "status": "active"}
    assert settle({"shown": MAX_SHOWN - 1}, used=False)["status"] == "shelved"


class FakeTable:
    def __init__(self):
        self.items: dict[tuple[str, str], dict] = {}

    def put_item(self, Item, ConditionExpression=None):
        from botocore.exceptions import ClientError

        key = (Item["actor"], Item["phrase_id"])
        if ConditionExpression and key in self.items:
            raise ClientError({"Error": {"Code": "ConditionalCheckFailedException"}}, "PutItem")
        self.items[key] = dict(Item)


def test_add_phrases_skips_same_expression():
    store = LedgerStore(FakeTable())
    p = {"said": "x", "natural": "I've been there."}
    assert store.add_phrases(ACTOR, [p]) == 1
    assert store.add_phrases(ACTOR, [{**p, "natural": "i've been there"}]) == 0
