"""Private discussion becomes scoped work (design 6.25, S-0981; the trust boundary). The person confirms an
instruction and ticks the originals that may go; the server makes one request bound to the chosen side, whose packet
holds that instruction and those originals only: no turn, answer or summary of the discussion, and no input on another
side, whatever the screen sent. The AI is the stub; sides, names and ids come from the fixtures."""

from __future__ import annotations

import hashlib
from datetime import date

import pytest
from fastapi.testclient import TestClient

from engine import packet as packets
from engine import provenance, sides
from engine.ai.adapters.stub import set_responder
from engine.storage import WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_A, without_first_go

TODAY = date(2026, 10, 20)
FIRST_WORDS = "Fictional private worry that stays in the discussion."
ANSWER_WORDS = "Fictional answer that stays in the discussion."
LATEST_WORDS = "Fictional latest message from the person."
INSTRUCTION = "Fictional confirmed instruction, edited by the person."
_PM = WriteContext("pm", "trusted", "ui")


@pytest.fixture
def world(tmp_path):
    from api.app import create_app

    ws = init_workspace(tmp_path / "ws", template=DEMO_A, git=False)
    without_first_go(ws.config_dir)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    application = create_app(ws, cfg, "t", start_worker=False)
    store = application.state.store
    here, there = sides.side_ids(store.read(), cfg)[:2]
    yield TestClient(application, headers={"Authorization": "Bearer t"}), ws, cfg, store, here, there
    set_responder(None)


def saved(ws, store, text: str, project: str, *, trust: str = "untrusted") -> str:
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    ws.sources_dir.mkdir(parents=True, exist_ok=True)
    (ws.sources_dir / f"{digest}.txt").write_text(text, encoding="utf-8")
    with store.transaction() as tx:
        return tx.create(
            "source",
            {
                "received_at": "2026-10-01T09:00:00+00:00",
                "kind": "pasted",
                "title": text[:40],
                "content_hash": digest,
                "trust": trust,
                "projects": [project],
                "sensitivity": "internal",
            },
            WriteContext("watcher", "untrusted", "test.saved"),
        ).id


def discussion(world, drew_on: list[str]):
    """A private discussion about the first side's own project: two messages, an answer to the first, and the saved
    inputs it drew on (the first message read them). Returns the ids of the first request and the answer."""
    c, ws, cfg, store, here, there = world
    first = c.post(f"/api/records/project/{here}/conversation", json={"message": FIRST_WORDS}).json()["id"]
    with store.transaction() as tx:
        cur = tx.get("request", first)
        tx.update(
            "request",
            first,
            {"state": "done", "pointed": {"read": [{"source": s} for s in drew_on], "unread": []}},
            _PM,
            read_version=cur.version,
        )
        answer = tx.create("answer", {"request": first, "text": ANSWER_WORDS, "cites": []}, _PM).id
    c.post(f"/api/records/project/{here}/conversation", json={"message": LATEST_WORDS})
    return first, answer


def work(c, here, **body):
    return c.post(f"/api/records/project/{here}/conversation/work", json=body)


def whole_packet(world, request: str) -> str:
    _, ws, cfg, store, _, _ = world
    task = packets.build(ws, store, cfg, request, TODAY).task
    return f"{task.stable}\n{task.request}"


def test_the_scoped_packet_holds_only_the_instruction_and_the_included_originals(world):
    c, ws, cfg, store, here, there = world
    ticked = saved(ws, store, "Fictional original that the person ticked.", here)
    left = saved(ws, store, "Fictional original the person left unticked.", here)
    other = saved(ws, store, "Fictional original from the other side.", there)
    discussion(world, [ticked, left, other])
    made = work(c, here, side=here, instruction=INSTRUCTION, originals=[ticked])
    assert made.status_code == 200, made.text
    text = whole_packet(world, made.json()["request"])
    assert INSTRUCTION in text and "Fictional original that the person ticked." in text
    assert "Fictional original the person left unticked." not in text
    assert "Fictional original from the other side." not in text


def test_no_answer_or_summary_from_the_private_thread_enters_the_scoped_packet(world):
    c, ws, cfg, store, here, there = world
    ticked = saved(ws, store, "Fictional original that the person ticked.", here)
    _, answer = discussion(world, [ticked])
    with store.transaction() as tx:
        tx.create(
            "changeset",
            {
                "request": store.read().list("request")[0].id,
                "summary": "Fictional summary of the discussion.",
                "ops": [],
                "status": "applied",
                "trust": "trusted",
                "created_at": "2026-10-20T12:00:00+00:00",
            },
            _PM,
        )
    made = work(c, here, side=here, instruction=INSTRUCTION, originals=[ticked]).json()["request"]
    text = whole_packet(world, made)
    for private in (FIRST_WORDS, ANSWER_WORDS, LATEST_WORDS, "Fictional summary of the discussion."):
        assert private not in text
    data = store.read().get("request", made).data
    assert not data.get("about") and not data.get("thread") and not data.get("carries"), "no link back to the thread"
    # The discussion stays open: its messages are all still there, and nothing was made of them by this.
    turns = c.get(f"/api/records/project/{here}/conversation").json()["turns"]
    assert [t["question"] for t in turns] == [FIRST_WORDS, LATEST_WORDS]
    assert store.read().get("answer", answer) is not None


def test_a_source_on_another_side_cannot_be_included(world):
    c, ws, cfg, store, here, there = world
    mine = saved(ws, store, "Fictional original on the discussion's side.", here)
    other = saved(ws, store, "Fictional original from the other side.", there)
    discussion(world, [mine, other])
    before = len(store.read().list("request"))
    refused = work(c, here, side=here, instruction=INSTRUCTION, originals=[other])
    assert refused.status_code == 400 and len(store.read().list("request")) == before, "nothing was made"
    assert "Fictional original from the other side." not in refused.text
    # The same refusal when the work is for the other side and the original is the discussion's own.
    assert work(c, here, side=there, instruction=INSTRUCTION, originals=[mine]).status_code == 400
    assert len(store.read().list("request")) == before
    # A request that names one anyway (as a forged screen would) still reads nothing from another side when it runs.
    with store.transaction() as tx:
        forged = tx.create(
            "request",
            {
                "task": "notes",
                "note": INSTRUCTION,
                "origin": "pm",
                "side": here,
                "state": "queued",
                "created_at": "2026-10-20T12:00:00+00:00",
                "included": [mine, other],
            },
            _PM,
        ).id
    text = whole_packet(world, forged)
    assert "Fictional original on the discussion's side." in text
    assert "Fictional original from the other side." not in text


def test_a_request_naming_a_turn_an_answer_or_an_unseen_input_is_refused_and_nothing_is_made(world):
    c, ws, cfg, store, here, there = world
    mine = saved(ws, store, "Fictional original on the discussion's side.", here)
    never_drawn_on = saved(ws, store, "Fictional original nobody pointed at.", here)
    first, answer = discussion(world, [mine])
    before = len(store.read().list("request"))
    for named in (first, answer, never_drawn_on, "SRC-9999"):
        got = work(c, here, side=here, instruction=INSTRUCTION, originals=[named])
        assert got.status_code == 400, named
    assert work(c, here, side="PRJ-none", instruction=INSTRUCTION, originals=[]).status_code == 400
    assert work(c, here, side=here, instruction="   ", originals=[]).status_code in (400, 422)
    assert len(store.read().list("request")) == before


def test_the_scoped_request_is_bound_to_the_chosen_side(world):
    c, ws, cfg, store, here, there = world
    ticked = saved(ws, store, "Fictional original that the person ticked.", here, trust="trusted")
    discussion(world, [ticked])
    step = c.get(f"/api/records/project/{here}/conversation/work", params={"side": here}).json()
    assert step["instruction"] == LATEST_WORDS, "it starts as the person's own latest message"
    assert [o["source"] for o in step["goes"]] == [ticked] and step["stays_out"] == []
    assert step["side"] == here and step["side_name"] == sides.side_names(store.read(), cfg)[here]
    away = c.get(f"/api/records/project/{here}/conversation/work", params={"side": there}).json()
    assert away["goes"] == [] and len(away["stays_out"]) == 1 and away["stays_out"][0]["title"]
    made = work(c, here, side=there, instruction=INSTRUCTION, originals=[]).json()
    data = store.read().get("request", made["request"]).data
    assert data["origin"] == "pm" and data["task"] == "notes" and data["note"] == INSTRUCTION
    assert data["side"] == there and made["side"] == there
    request = {k: v for k, v in data.items()}
    assert provenance.request_sides(store, cfg, request) == (frozenset({there}), False)
    assert provenance.search_sides(store, cfg, request) == frozenset({there})
    on_here = work(c, here, side=here, instruction=INSTRUCTION, originals=[ticked]).json()["request"]
    kept = store.read().get("request", on_here).data
    assert kept["included"] == [ticked] and kept["side"] == here
    assert kept["pointed"]["read"] == [{"source": ticked}]


def test_the_scoped_work_is_untrusted_only_when_an_included_original_is_from_outside(world):
    c, ws, cfg, store, here, there = world
    outside = saved(ws, store, "Fictional original from outside.", here)
    own = saved(ws, store, "Fictional original the person wrote.", here, trust="trusted")
    discussion(world, [outside, own])
    for ticked, untrusted in (([own], False), ([outside], True), ([own, outside], True), ([], False)):
        made = work(c, here, side=here, instruction=INSTRUCTION, originals=ticked).json()["request"]
        assert packets.build(ws, store, cfg, made, TODAY).untrusted_material is untrusted


def test_an_original_that_leaves_the_side_after_the_yes_is_not_in_the_packet_when_the_work_runs(world):
    c, ws, cfg, store, here, there = world
    stays = saved(ws, store, "Fictional original that stays on the side.", here)
    moves = saved(ws, store, "Fictional original moved to the other side later.", here)
    discussion(world, [stays, moves])
    made = work(c, here, side=here, instruction=INSTRUCTION, originals=[stays, moves])
    assert made.status_code == 200, made.text
    with store.transaction() as tx:
        cur = tx.get("source", moves)
        tx.update("source", moves, {"projects": [there]}, _PM, read_version=cur.version)
    text = whole_packet(world, made.json()["request"])
    assert INSTRUCTION in text and "Fictional original that stays on the side." in text
    assert "Fictional original moved to the other side later." not in text
    assert moves not in text, "an original the side may no longer read is not named either"


def test_an_instruction_over_the_limit_is_refused_by_the_route_and_by_the_engine(world):
    from engine import conversation_scope
    from engine.storage import StoreError

    c, ws, cfg, store, here, there = world
    discussion(world, [])
    before = len(store.read().list("request"))
    too_long = "x" * (conversation_scope.INSTRUCTION_CHARS + 1)
    assert work(c, here, side=here, instruction=too_long).status_code == 422
    with pytest.raises(StoreError):
        conversation_scope.make(
            ws,
            store,
            cfg,
            "project",
            here,
            side=here,
            instruction=too_long,
            originals=[],
            now="2026-10-20T12:00:00+00:00",
        )
    assert len(store.read().list("request")) == before, "nothing is made"
    padded = " " + "x" * conversation_scope.INSTRUCTION_CHARS + " "
    assert work(c, here, side=here, instruction=padded.strip()).status_code == 200
