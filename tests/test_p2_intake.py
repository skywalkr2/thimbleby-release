"""Phase 2, intake authorization: the go that connecting a source gives is kept per source, scope and spending policy
(S-0888); mail that reaches a source after its first read but belongs to its first window is held to the same window,
cap and go (S-0889); From now on (S-0892); the order of work (S-0891); a source unread past its allowance (S-0893).
Names and days come from the fixtures; nothing here uses the fixture that holds the first window."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from engine import source_intake
from engine.config.schema import MAIL_IMPORT_MAX_ITEMS
from engine.storage import WriteContext
from engine.today_queue import queue
from engine.watch import refresh
from tests import test_source_intake as simple
from tests.test_first_sign_in import TOKEN, from_person
from tests.test_first_sign_in import make as two_accounts

NOW = simple.NOW
_TEST = WriteContext(actor="pm", trust="trusted", op="test.p2-intake")


def _intake_lines(ws, cfg, store, at=NOW):
    return [x for x in queue(ws, store, cfg, at) if x.kind == "intake_go"]


def _held(store, source_id, scope=None, **extra):
    """A request held for the intake's go, as a source's intake makes one."""
    with store.transaction() as tx:
        return tx.create(
            "request",
            {
                "task": "notes",
                "origin": "input",
                "state": "needs_you",
                "approval": "required",
                "waiting": source_intake.WAITING,
                "intake": source_id,
                "created_at": NOW.isoformat(),
                **({"scope": scope} if scope else {}),
                **extra,
            },
            _TEST,
        ).id


# ---- A1: the authorization record ------------------------------------------------------------------------------------


def test_connecting_a_source_keeps_the_go_it_gave_with_its_window_policy_and_price(tmp_path):
    ws, cfg, store = simple.make(tmp_path, [simple.mail("new", 2), simple.mail("mid", 5)])
    try:
        simple.read((ws, cfg, store))
        entry = source_intake.authorization_of(store.read(), "m", source_intake.FIRST_WINDOW)
        assert entry["by"] == source_intake.CONNECT and entry["spending"] == source_intake.FIRST_WINDOW_CAPPED
        assert entry["days"] == cfg.watch.sources[0].first_run_days == 7
        assert entry["max_items"] == MAIL_IMPORT_MAX_ITEMS and entry["price_known"] is True
        assert entry["estimate_usd"] is not None and datetime.fromisoformat(entry["granted_at"]) == NOW
        taken = simple.requests_of(store, intake="m")
        assert taken and {r.data["scope"] for r in taken} == {"first_window"}
    finally:
        store.close()


def test_a_first_window_with_no_known_price_is_authorized_and_says_the_price_is_not_known(tmp_path):
    ws, cfg, store = simple.make(tmp_path, [simple.mail("new", 2)], price=None)
    try:
        simple.read((ws, cfg, store))
        entry = source_intake.authorization_of(store.read(), "m", source_intake.FIRST_WINDOW)
        assert entry["estimate_usd"] is None and entry["price_known"] is False
        assert entry["spending"] == source_intake.FIRST_WINDOW_CAPPED
    finally:
        store.close()


def test_a_stop_while_the_first_window_is_handed_in_still_leaves_its_go_kept(tmp_path, monkeypatch):
    """The go is kept before anything is handed in: a stop partway leaves the window bounded, so its later mail is never
    read as ordinary new mail."""
    ws, cfg, store = simple.make(tmp_path, [simple.mail("new", 2)])

    def stopped(*_args, **_kwargs):
        raise RuntimeError("stopped while handing in")

    monkeypatch.setattr(source_intake, "_take", stopped)
    try:
        with pytest.raises(RuntimeError):
            simple.read((ws, cfg, store))
        entry = source_intake.authorization_of(store.read(), "m", source_intake.FIRST_WINDOW)
        assert entry is not None and entry["days"] == cfg.watch.sources[0].first_run_days
        assert entry["estimate_usd"] is None and entry["price_known"] is False
    finally:
        store.close()


def test_choosing_a_reach_keeps_the_go_for_it_as_the_choice_showed_it(tmp_path):
    ws, cfg, store = two_accounts(tmp_path)
    try:
        first = cfg.watch.sources[0]
        refresh(ws, store, cfg, first.id, NOW)
        reach = cfg.watch.full_read_choices[1]
        source_intake.full_read_options(ws, store, cfg, first.id, NOW)  # the choice is shown, its counts kept
        source_intake.answer_full_read(ws, store, cfg, first.id, reach, NOW, by="the-person")
        entry = source_intake.authorization_of(store.read(), first.id, source_intake.REACH)
        assert (entry["days"], entry["by"], entry["spending"]) == (reach, "the-person", "reach_as_shown")
        assert entry["max_items"] == cfg.watch.full_read_max_items and first.id in entry["covered"]
        assert entry["count"] and entry["estimate_usd"] is not None and entry["price_known"] is True
        assert source_intake.authorization_of(store.read(), first.id, source_intake.FIRST_WINDOW) is not None
    finally:
        store.close()


# ---- A2: every request carries its scope, and a go approves only its own ---------------------------------------------


def test_a_full_read_answer_never_approves_a_look_further_back_held_on_its_own(tmp_path):
    ws, cfg, store = two_accounts(tmp_path)
    try:
        first = cfg.watch.sources[0]
        refresh(ws, store, cfg, first.id, NOW)
        window = _held(store, first.id, "first_window")
        look_back = _held(store, first.id, "look_back")
        source_intake.answer_full_read(ws, store, cfg, first.id, cfg.watch.full_read_choices[1], NOW)
        view = store.read()
        assert view.get("request", window).data["state"] == "queued"
        assert view.get("request", look_back).data["state"] == "needs_you"
        assert source_intake.waits_on_go(view.get("request", look_back).data)
    finally:
        store.close()


def test_a_held_request_with_no_scope_is_approved_by_any_go_as_before(tmp_path):
    ws, cfg, store = two_accounts(tmp_path)
    try:
        first = cfg.watch.sources[0]
        old = _held(store, first.id)
        other = _held(store, first.id, "look_back")
        assert source_intake.grant_go(ws, store, cfg, first.id, scope="reach") == 1
        assert store.read().get("request", old).data["state"] == "queued"
        assert store.read().get("request", other).data["state"] == "needs_you"
        # The person's go on Today's line for the source (no scope) approves everything that line shows.
        assert source_intake.grant_go(ws, store, cfg, first.id) == 1
        assert store.read().get("request", other).data["state"] == "queued"
    finally:
        store.close()


# ---- A3: a source added after the reach was answered ----------------------------------------------------------------


def _older(n=3):
    return [from_person(f"late{i}", i, 9 + i) for i in range(n)]


def test_a_source_added_after_the_reach_was_answered_takes_the_answer_but_holds_its_reach_with_its_own_cost(tmp_path):
    ws, cfg, store = two_accounts(tmp_path)
    try:
        first, second = cfg.watch.sources[0], cfg.watch.sources[1]
        second.settings["older"] = _older(6)
        cfg.watch.full_read_page_items = 2
        reach = cfg.watch.full_read_choices[1]
        first.account = "one-account"  # the answer is given while the account has one source
        source_intake.answer_full_read(ws, store, cfg, first.id, reach, NOW, by="the-person")
        assert source_intake.covered_ahead(ws)[first.id]["covered"] == [first.id]  # kept with the answer given ahead
        refresh(ws, store, cfg, first.id, NOW)
        assert source_intake.authorization_of(store.read(), first.id, "reach")["covered"] == [first.id]
        second.account = "one-account"  # the second source joins the account afterwards
        assert not source_intake.full_read_open(ws, store, cfg, second)  # it is not asked again
        refresh(ws, store, cfg, second.id, NOW)
        run = source_intake.intake_run(store.read(), second.id)
        assert run.data["full_read"] == reach  # it takes the answer
        assert not run.data["older_read"].get("go")  # not the go
        assert source_intake.authorization_of(store.read(), second.id, "reach") is None
        # The choice was never shown for it, so its first window waits too (connecting is the go for new mail only). The
        # account is answered, so nothing asks again: its own line offers it at once, and the reach beyond joins it.
        window = source_intake.waiting(store.read(), second.id)
        assert window and {r.data["scope"] for r in window} == {"first_window"}
        assert not any(r.data.get("awaits_reach") for r in window)
        assert any(x.source == second.id for x in _intake_lines(ws, cfg, store))
        done = source_intake.continue_older_read(ws, store, cfg, second.id, NOW, force=True, pages=1)
        held = source_intake.waiting(store.read(), second.id)
        assert done is not None and {r.data["scope"] for r in held} == {"first_window", "reach"}
        held = [r for r in held if r.data["scope"] == "reach"] + window
        assert any(x.source == second.id for x in _intake_lines(ws, cfg, store))
        # The person's go on that line carries the read from then on, and is kept as theirs.
        assert source_intake.grant_go(ws, store, cfg, second.id, by="the-person") == len(held)
        entry = source_intake.authorization_of(store.read(), second.id, "reach")
        assert entry["by"] == "the-person" and entry["spending"] == "reach_as_shown"
        assert source_intake.intake_run(store.read(), second.id).data["older_read"]["go"] is True
        more = source_intake.continue_older_read(ws, store, cfg, second.id, NOW, force=True, pages=1)
        assert more is not None and source_intake.waiting(store.read(), second.id) == []  # no second ask
    finally:
        store.close()


def test_a_source_that_existed_when_the_reach_was_answered_takes_the_go_with_it(tmp_path):
    ws, cfg, store = two_accounts(tmp_path)
    try:
        first, second = cfg.watch.sources[0], cfg.watch.sources[1]
        first.account = second.account = "one-account"
        source_intake.answer_full_read(ws, store, cfg, first.id, cfg.watch.full_read_choices[1], NOW)
        refresh(ws, store, cfg, second.id, NOW)
        assert source_intake.intake_run(store.read(), second.id).data["older_read"]["go"] is True
        assert source_intake.authorization_of(store.read(), second.id, "reach")["covered"] == sorted(
            [first.id, second.id]
        )
    finally:
        store.close()


# ---- A4: slices run under the recorded reach, and are held past it ---------------------------------------------------


def _reach_chosen(tmp_path):
    ws, cfg, store = two_accounts(tmp_path)
    first = cfg.watch.sources[0]
    refresh(ws, store, cfg, first.id, NOW)
    source_intake.answer_full_read(ws, store, cfg, first.id, cfg.watch.full_read_choices[-1], NOW)
    return ws, cfg, store, first


def _tighten(store, source_id, **changes):
    run = source_intake.intake_run(store.read(), source_id)
    with store.transaction() as tx:
        current = tx.get("watch_run", run.id)
        kept = {**current.data["authorization"], "reach": {**current.data["authorization"]["reach"], **changes}}
        tx.update("watch_run", run.id, {"authorization": kept}, _TEST, read_version=current.version)


def test_a_slice_inside_the_recorded_reach_runs_with_no_new_ask(tmp_path):
    ws, cfg, store, first = _reach_chosen(tmp_path)
    try:
        done = source_intake.continue_older_read(ws, store, cfg, first.id, NOW)
        assert done is not None and done.taken > 0
        assert source_intake.waiting(store.read(), first.id) == [] and _intake_lines(ws, cfg, store) == []
    finally:
        store.close()


def test_a_slice_past_the_recorded_messages_is_held_as_a_new_choice_and_never_started(tmp_path):
    ws, cfg, store, first = _reach_chosen(tmp_path)
    try:
        _tighten(store, first.id, max_items=1)
        done = source_intake.continue_older_read(ws, store, cfg, first.id, NOW)
        held = source_intake.waiting(store.read(), first.id)
        assert done is not None and held and {r.data["scope"] for r in held} == {"reach"}
        assert all(r.data["state"] == "needs_you" for r in held)
    finally:
        store.close()


def test_a_slice_past_the_recorded_days_is_held_as_a_new_choice(tmp_path):
    ws, cfg, store, first = _reach_chosen(tmp_path)
    try:
        _tighten(store, first.id, days=1)
        source_intake.continue_older_read(ws, store, cfg, first.id, NOW)
        assert source_intake.waiting(store.read(), first.id)
    finally:
        store.close()


# ---- A5: the real path, with no fixture that holds the window --------------------------------------------------------


def test_connecting_a_source_with_no_price_then_not_now_holds_nothing_and_asks_for_no_start(tmp_path):
    from api.app import create_app

    ws, cfg, store = two_accounts(tmp_path)
    store.close()
    cfg.ai.prices.pop(cfg.ai.tiers["routine"].use, None)
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        assert client.post("/api/watch/m/read").status_code == 200
        assert client.post("/api/watch/m/full-read", json={"days": 0}).status_code == 200
        live = app.state.store
        assert source_intake.waiting(live.read(), "m") == []
        lines = client.get("/api/today/queue").json()
        assert [x for x in lines if x["kind"] == "intake_go"] == []
        assert source_intake.authorization_of(live.read(), "m", "first_window")["price_known"] is False


# ---- B1: mail that reaches the source after its first read -----------------------------------------------------------


def _late(prefix, n, days, start=0):
    """`n` messages received `days` before NOW, a minute apart so their order is known."""
    return [{**simple.mail(f"{prefix}{i}", days, now=NOW - timedelta(minutes=start + i))} for i in range(n)]


def test_seven_hundred_window_messages_found_on_the_next_poll_stay_inside_the_five_hundred_cap(tmp_path):
    ws, cfg, store = simple.make(tmp_path, [simple.mail("first", 1)], first_run_days=7)
    try:
        simple.read((ws, cfg, store))
        cfg.watch.sources[0].settings["items"].extend(_late("late", 700, 2))
        result = refresh(ws, store, cfg, "m", NOW + timedelta(minutes=30))
        handed = simple.requests_of(store, intake="m")
        assert len(handed) <= MAIL_IMPORT_MAX_ITEMS and len(handed) == MAIL_IMPORT_MAX_ITEMS
        assert result.new == [] and len(result.taken_in) == MAIL_IMPORT_MAX_ITEMS - 1
        late = [r for r in handed if r.id in result.taken_in]
        assert {(r.data["scope"], r.data["state"], r.data["approval"]) for r in late} == {
            ("first_window", "queued", "granted")
        }
        from engine.worker import run_rank

        assert {run_rank(r.data) for r in late} == {1}
        # The rest is noted: kept as items the source holds, counted with what the first read looked at.
        noted = [s for s in store.read().find("snapshot", {"source": "m"}) if s.data["key"].startswith("late")]
        assert len(noted) == 700
        assert source_intake.messages_looked_at(store.read(), "m", None, NOW + timedelta(hours=1)) == 701
        # A further poll hands in nothing more of it.
        again = refresh(ws, store, cfg, "m", NOW + timedelta(minutes=60))
        assert again.taken_in == [] and len(simple.requests_of(store, intake="m")) == MAIL_IMPORT_MAX_ITEMS
    finally:
        store.close()


def test_late_mail_dated_before_the_window_is_noted_and_dated_after_the_first_read_is_ordinary(tmp_path):
    ws, cfg, store = simple.make(tmp_path, [simple.mail("first", 1)], first_run_days=7)
    try:
        simple.read((ws, cfg, store))
        later = NOW + timedelta(hours=2)
        cfg.watch.sources[0].settings["items"].extend(
            [
                simple.mail("inside", 3),
                simple.mail("before", 20),
                simple.mail("fresh", 0, now=NOW + timedelta(hours=1)),
            ]
        )
        result = refresh(ws, store, cfg, "m", later)
        view = store.read()
        keys = {r.data["watched"]["key"]: r for r in view.list("source") if r.data.get("watched")}
        inside = [r for r in simple.requests_of(store, intake="m") if r.id in result.taken_in]
        assert len(inside) == 1 and inside[0].data["scope"] == "first_window"
        assert "before" not in {s.data["watched"]["key"] for s in view.list("source") if s.data.get("watched")}
        assert any(s.data["key"] == "before" for s in view.find("snapshot", {"source": "m"}))  # noted
        (fresh,) = [r for r in simple.requests_of(store) if r.id in result.new]
        assert not fresh.data.get("intake") and keys  # ordinary new mail, as before
    finally:
        store.close()


# ---- B2: no flag nobody sets -----------------------------------------------------------------------------------------


def test_nothing_in_the_engine_sets_the_onboarding_flag_the_dead_branch_read():
    import pathlib

    root = pathlib.Path(source_intake.__file__).parent
    for path in list(root.rglob("*.py")) + list((root.parent / "api").rglob("*.py")):
        assert '"onboarding"' not in path.read_text(encoding="utf-8"), path


# ---- D1: From now on -------------------------------------------------------------------------------------------------


def test_from_now_on_chosen_before_the_first_read_notes_everything_and_hands_in_nothing(tmp_path):
    ws, cfg, store = two_accounts(tmp_path)
    try:
        first = cfg.watch.sources[0]
        assert source_intake.can_start_from_now(store, cfg, first.id)
        said = source_intake.answer_full_read(ws, store, cfg, first.id, 0, NOW, by="the-person", from_now=True)
        assert said is None and source_intake.from_now_chosen(ws, first.id)
        refresh(ws, store, cfg, first.id, NOW)
        assert simple.requests_of(store, intake=first.id) == []
        assert store.read().find("snapshot", {"source": first.id})  # everything noted
        run = source_intake.intake_run(store.read(), first.id)
        assert run.data["full_read"] == 0 and not run.data.get("older_read")
        assert source_intake.authorization_of(store.read(), first.id, "first_window")["days"] == 0
        assert not source_intake.from_now_chosen(ws, first.id) and not source_intake.can_start_from_now(
            store, cfg, first.id
        )
        # Mail dated before that read that turns up later is older, so it is noted, never handed in.
        first.settings["items"].append(from_person("older-late", 0, 1))
        later = refresh(ws, store, cfg, first.id, NOW + timedelta(hours=1))
        assert later.taken_in == [] and simple.requests_of(store, intake=first.id) == []
    finally:
        store.close()


def test_from_now_on_is_refused_with_plain_words_once_the_source_has_been_read(tmp_path):
    from api.app import create_app

    ws, cfg, store = two_accounts(tmp_path)
    store.close()
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        before = client.get("/api/watch/m/full-read").json()
        assert before["can_start_from_now"] is True
        assert client.post("/api/watch/m/read").status_code == 200
        assert client.get("/api/watch/m/full-read").json()["can_start_from_now"] is False
        refused = client.post("/api/watch/m/full-read", json={"days": 0, "from_now": True})
        assert refused.status_code == 409 and "from now on" in refused.json()["detail"]
        assert client.post("/api/watch/m2/full-read", json={"days": 0, "from_now": True}).status_code == 200
        assert client.post("/api/watch/m2/full-read", json={"days": 7, "from_now": True}).status_code == 409


# ---- F1: a source unread past its allowance, offline or throttled ----------------------------------------------------


def _quiet_source(tmp_path):
    from tests.test_watch import make as watch_make

    return watch_make(
        tmp_path,
        [{"id": "s", "connector": "fake", "label": "Board", "every_minutes": 30, "settings": {}}],
    )


@pytest.mark.parametrize(("kind", "words"), [("offline", "no connection"), ("throttled", "asked to wait")])
def test_a_source_that_could_not_be_read_for_longer_than_its_allowance_is_named_and_not_called_failing(
    tmp_path, kind, words
):
    ws, cfg, store = _quiet_source(tmp_path)
    try:
        refresh(ws, store, cfg, "s", NOW)  # a good read
        cfg.watch.sources[0].settings["error"] = kind
        for hours in (1, 2, 3):
            assert refresh(ws, store, cfg, "s", NOW + timedelta(hours=hours)).outcome == kind
        (line,) = [x for x in queue(ws, store, cfg, NOW + timedelta(hours=3)) if x.kind == "source_unread"]
        assert line.problem_kind == kind and words in line.text and "fail" not in line.text.lower()
        assert datetime.fromisoformat(line.waiting_since) == NOW  # since the last good read
    finally:
        store.close()


@pytest.mark.parametrize("kind", ["offline", "throttled"])
def test_a_source_that_waited_for_less_than_its_allowance_has_no_line(tmp_path, kind):
    ws, cfg, store = _quiet_source(tmp_path)
    try:
        refresh(ws, store, cfg, "s", NOW)
        cfg.watch.sources[0].settings["error"] = kind
        refresh(ws, store, cfg, "s", NOW + timedelta(minutes=30))
        assert [x for x in queue(ws, store, cfg, NOW + timedelta(minutes=45)) if x.kind == "source_unread"] == []
    finally:
        store.close()


# ---- G1: the guide and getting-started say what connecting does ------------------------------------------------------


def test_the_guide_and_getting_started_say_older_mail_waits_for_the_choice_and_promise_nothing_about_the_bill():
    import pathlib

    root = pathlib.Path(source_intake.__file__).parent.parent
    for path in (root / "engine" / "guide" / "guide.md", root / "docs" / "getting-started.md"):
        text = " ".join(path.read_text(encoding="utf-8").split())
        assert "nothing is read until you press Start" not in text, path
        assert "waits until you choose how far back" in text and "From now on" in text and "isn't known" in text, path
        assert "not limits on what a service bills" in text, path
