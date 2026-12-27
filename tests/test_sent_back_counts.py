"""What a problem report says of answers sent back: for each kind of work, how many requests were read, how many were
sent back, how many went to the stronger model, and which checks did it. Counts and the names of checks only."""

import json
import re
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine.storage import WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, add_example_account, fixture_records

TOKEN = "test-token"
WRITE = WriteContext(actor="engine", trust="trusted", op="test")


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("EXAMPLE_TEST_AI_KEY", "plainresolvedvalue")
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    name, _, _ = add_example_account(ws.config_dir / "ai.yaml")
    cfg = ws.config(env={}, flags={"storage.backups.automatic": False})
    app = create_app(ws, cfg, TOKEN, ui_dist=ws.root / "no-ui")
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client, app.state.store, app.state.worker, cfg, name


def tiers(cfg) -> tuple[str, str]:
    """A tier and the stronger one its work goes to when its checks still fail."""
    return next((name, tier.escalate_to) for name, tier in cfg.ai.tiers.items() if tier.escalate_to)


def request(store, at, task, rounds=(), *, state="review", ran=("",), account="example", title="", answer=None) -> str:
    """One request with the rounds sent back and one run for each tier in `ran`."""
    data = {
        "task": task,
        "origin": "input",
        "state": state,
        "created_at": at.isoformat(),
        "stopped_rounds": [
            {"attempt": 1, "round": n + 1, "reasons": [f"The quote '{title}' isn't in the input."], "checks": checks}
            for n, checks in enumerate(rounds)
        ],
        "stopped_answer": answer,
    }
    with store.transaction() as tx:
        if title:
            mail = {
                "received_at": at.isoformat(),
                "kind": "watched:mail",
                "title": title,
                "content_hash": title,
                "trust": "untrusted",
            }
            data["source"] = tx.create("source", mail, WRITE).id
        made = tx.create("request", data, WRITE)
        rid = made.id
        for tier in ran:
            run = {
                "task": task,
                "provider": account,
                "model": "example-small-model",
                "tier": tier,
                "outcome": "ok",
                "started_at": at.isoformat(),
                "request": rid,
            }
            tx.create("run", run, WRITE)
    return rid


def test_the_report_counts_what_was_read_sent_back_and_passed_on_and_names_the_checks(api):
    client, store, worker, cfg, account = api
    small, strong = tiers(cfg)
    first, second = list(cfg.ai.tasks)[:2]
    now = worker.now()
    base = {"account": account}
    request(store, now, first, ran=[small], **base)
    request(store, now, first, [["evidence", "targets"]], ran=[small, small], **base)
    request(store, now, first, [["evidence"], ["evidence"]], ran=[small, small, strong], **base)
    request(store, now, first, [["cut-off"]], state="needs_you", ran=[small], **base)
    request(store, now, second, ran=[strong], **base)  # its own model: nothing was passed on
    request(store, now, second, state="queued", ran=[], **base)  # still in line: nothing was read
    long_ago = now - timedelta(days=cfg.ui.feedback_problem_days + 2)
    request(store, long_ago, first, [["evidence"]], ran=[small, strong], **base)

    said = client.get("/api/feedback/problems").json()
    assert said["days"] == cfg.ui.feedback_problem_days
    by_kind = {a["what"]: a for a in said["answers"]}
    assert by_kind[first] == {
        "what": first,
        "read": 4,
        "sent_back_once": 2,
        "sent_back_more": 1,
        "stronger": 1,
        "checks": [{"name": "evidence", "count": 3}, {"name": "cut-off", "count": 1}, {"name": "targets", "count": 1}],
    }
    assert by_kind[second] == {
        "what": second,
        "read": 1,
        "sent_back_once": 0,
        "sent_back_more": 0,
        "stronger": 0,
        "checks": [],
    }


def test_no_word_of_a_message_an_answer_a_name_an_address_or_a_title_is_in_the_counts(api):
    """A workspace full of made-up mail: every person's name and address, every message's title, the reasons that quote
    them and the answers are in the records the counts are made from, and in a check's own name."""
    client, store, worker, cfg, account = api
    small, strong = tiers(cfg)
    kinds = list(cfg.ai.tasks)[:3]
    now = worker.now()
    private = []
    for n, person in enumerate(fixture_records(DEMO_B, "person")):
        address = next(iter((person.get("how_to_reach") or {}).values()), f"person{n}@example.com")
        title = f"Lantern supper {n} with {person['full_name']} at {address}"
        private += [title, person["full_name"], address, "Lantern supper", "tide chart"]
        request(
            store,
            now,
            kinds[n % len(kinds)],
            [["evidence", title], ["targets"]],
            ran=[small, strong],
            account=account,
            title=title,
            answer=f"The tide chart for {person['full_name']}.",
        )
    answers = client.get("/api/feedback/problems").json()["answers"]
    assert sum(a["read"] for a in answers) == len(fixture_records(DEMO_B, "person"))
    sent = json.dumps(answers).casefold()
    assert not [words for words in private if words.casefold() in sent]
    names = {c["name"] for a in answers for c in a["checks"]}
    assert names == {"evidence", "targets", "other"}  # a name that isn't shaped like a check's is only counted
    assert {a["what"] for a in answers} <= set(cfg.ai.tasks)
    assert all(re.fullmatch(r"[a-z0-9_/.-]+", name) for name in names)


def test_with_nothing_read_in_those_days_there_is_nothing_to_count(api):
    client, *_ = api
    assert client.get("/api/feedback/problems").json()["answers"] == []
