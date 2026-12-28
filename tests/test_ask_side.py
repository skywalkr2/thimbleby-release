"""An answer's side is nothing when none is given, and the schema says so (S-2883)."""

import warnings

import pytest

from api.schemas import AskView

MADE = {"id": "RUN-1", "question": "What is due?", "state": "queued", "created_at": "2026-12-01"}


@pytest.mark.parametrize(("given", "side"), [({}, None), ({"side": None}, None), ({"side": "PRJ-1"}, "PRJ-1")])
def test_a_side_left_out_or_given_as_nothing_or_as_a_side_comes_out_as_it_is(given, side):
    item = AskView(**MADE, **given)
    assert item.side == side and item.model_dump(mode="json")["side"] == side


def test_the_whole_schema_is_written_without_a_warning():
    from api.openapi import build

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert '"side"' in build()
