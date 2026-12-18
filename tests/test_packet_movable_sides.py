"""The two drafting kinds that need the person's four sides (S-1177, batch 2): their packets build the same on a store
that refuses writes and survive a pickle round trip, as the other task kinds' do in `test_packet_movable.py`. The
requests come from the same flows the side and offer tests use, on the same fixtures."""

from __future__ import annotations

import pickle

import pytest

from engine.ai.adapters.stub import set_responder
from engine.side_needed import TASK as SIDE_DRAFT
from tests import trust_fixture as shared
from tests.test_draft_offer import go, read, runs
from tests.test_packet_movable import built_both_ways
from tests.test_side_needed import asked, drafts, pick

base, env, four = shared.base, shared.env, shared.four


@pytest.fixture(autouse=True)
def _no_responder():
    yield
    set_responder(None)


def _assert_movable(f, request_id: str) -> None:
    normal, reads, held, held_reads = built_both_ways(f.ws, f.cfg, f.store, request_id)
    assert held == normal and held_reads == reads
    assert pickle.loads(pickle.dumps(normal)) == normal
    assert pickle.loads(pickle.dumps(reads)) == reads


def test_the_side_draft_packet_is_movable(four):
    request = asked(four)
    pick(four, request, four.ids["job"])
    (queued,) = drafts(four)
    assert queued.data["task"] == SIDE_DRAFT
    _assert_movable(four, queued.id)


def test_the_offer_draft_packet_is_movable(four):
    read(four)
    go(four)
    (queued,) = runs(four)
    _assert_movable(four, queued.id)
