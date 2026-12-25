"""Filling in a `$new:<n>` placeholder keeps every value the op was given, a null among them, and an op that no longer
validates once the placeholder is filled in is a refusal with its reason, never an error that stops the run
(S-1773, records#6)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from pydantic import field_validator

from engine.new_refs import NewRefs
from engine.ops import CHANGESET, OP_MODELS, RecordSetOp
from engine.storage import StoreError

MADE = "ACT-9"


def _store(models: dict) -> SimpleNamespace:
    return SimpleNamespace(plugins=SimpleNamespace(ops=models))


def _made_by_step_zero() -> NewRefs:
    news = NewRefs()
    news.made(0, "action.add", ("action", MADE))
    return news


def _record_set(value: object) -> RecordSetOp:
    op = {"op": "record.set", "kind": "action", "id": "$new:0", "field": "due", "value": value}
    return CHANGESET.validate_python({"ops": [op]}).ops[0]


def test_a_null_value_is_kept_when_the_placeholder_is_filled_in():
    resolved = _made_by_step_zero().resolve(_record_set(None), 1, _store(OP_MODELS))
    assert resolved.id == MADE
    assert resolved.value is None
    assert "value" in resolved.model_fields_set


def test_a_value_given_is_kept_as_given():
    resolved = _made_by_step_zero().resolve(_record_set("2026-12-30"), 1, _store(OP_MODELS))
    assert (resolved.id, resolved.value) == (MADE, "2026-12-30")


class _RefusesTheMadeId(RecordSetOp):
    @field_validator("id")
    @classmethod
    def not_this_one(cls, value: str) -> str:
        if value == MADE:
            raise ValueError("this record can't be changed here")
        return value


def test_an_op_that_no_longer_validates_once_filled_in_is_a_refusal_not_an_error():
    models = {**OP_MODELS, "record.set": _RefusesTheMadeId}
    with pytest.raises(StoreError, match="can't be changed here"):
        _made_by_step_zero().resolve(_record_set(None), 1, _store(models))
