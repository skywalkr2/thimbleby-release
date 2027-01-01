"""From now on is the person's choice for a mail account, so it holds for every source of that account whenever each
one's first read comes: a source read after the answer reads nothing older than that read, and a source read before it
has what is still unstarted of its first window withdrawn (S-1111). Names and days come from the fixtures."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from engine import source_intake
from engine.watch import refresh
from tests import test_source_intake as simple
from tests.test_first_sign_in import make as two_accounts

NOW = simple.NOW
ACCOUNT = "person@example.com"


@pytest.fixture
def account(tmp_path):
    """One mail account with two sources, the inbox and the other one, each holding mail inside its first window."""
    ws, cfg, store = two_accounts(tmp_path)
    for source in cfg.watch.sources:
        source.account = ACCOUNT
    yield ws, cfg, store
    store.close()


def _taken(store, source_id):
    return [r for r in simple.requests_of(store, intake=source_id) if not r.data.get("dismissed")]


def test_a_source_read_after_the_answer_reads_nothing_older_whichever_sibling_was_answered(account):
    ws, cfg, store = account
    inbox, other = cfg.watch.sources
    source_intake.answer_full_read(ws, store, cfg, inbox.id, 0, NOW, by="the-person", from_now=True)
    refresh(ws, store, cfg, inbox.id, NOW)
    # The other source was never answered itself, and its first read comes after the inbox's.
    refresh(ws, store, cfg, other.id, NOW + timedelta(minutes=5))
    assert _taken(store, inbox.id) == [] and _taken(store, other.id) == []
    run = source_intake.intake_run(store.read(), other.id)
    assert source_intake.back_to_of(store.read(), other.id) == (NOW + timedelta(minutes=5)).date()
    assert run.data["from_now"] == (NOW + timedelta(minutes=5)).date().isoformat()
    assert source_intake.authorization_of(store.read(), other.id, "first_window")["days"] == 0


def test_the_choice_is_kept_for_the_account_before_either_source_is_read(account):
    ws, cfg, store = account
    inbox, other = cfg.watch.sources
    source_intake.answer_full_read(ws, store, cfg, inbox.id, 0, NOW, by="the-person", from_now=True)
    refresh(ws, store, cfg, other.id, NOW)  # the answered source has not been read at all
    assert _taken(store, other.id) == []
    assert source_intake.intake_run(store.read(), other.id).data["from_now"]


def test_a_folder_added_to_the_account_after_from_now_on_reads_no_older_mail_and_the_status_names_the_account(account):
    ws, cfg, store = account
    inbox, other = cfg.watch.sources
    source_intake.answer_full_read(ws, store, cfg, inbox.id, 0, NOW, by="the-person", from_now=True)
    refresh(ws, store, cfg, inbox.id, NOW)
    refresh(ws, store, cfg, other.id, NOW)
    # A folder the person adds a day later, on the same account: it has older mail and its own first window.
    added = other.model_copy(deep=True, update={"id": "m3", "label": "Added folder"})
    cfg.watch.sources.append(added)
    refresh(ws, store, cfg, added.id, NOW + timedelta(days=1))
    assert _taken(store, added.id) == []
    run = source_intake.intake_run(store.read(), added.id)
    assert run.data["from_now"] == (NOW + timedelta(days=1)).date().isoformat()
    assert run.data["from_now_covers"] and added.id in run.data["from_now_covers"]
    assert source_intake.authorization_of(store.read(), added.id, "first_window")["days"] == 0
    from engine import acquisition

    progress = {p.source: p for p in acquisition.snapshot(store, cfg, NOW + timedelta(days=1)).sources}[added.id]
    assert progress.reading == "from_now"


def test_a_folder_added_after_a_reach_was_chosen_takes_the_same_reach(account):
    ws, cfg, store = account
    inbox, other = cfg.watch.sources
    week = cfg.watch.full_read_choices[0]
    refresh(ws, store, cfg, inbox.id, NOW)
    source_intake.answer_full_read(ws, store, cfg, inbox.id, week, NOW, by="the-person")
    added = other.model_copy(deep=True, update={"id": "m3", "label": "Added folder"})
    cfg.watch.sources.append(added)
    refresh(ws, store, cfg, added.id, NOW + timedelta(days=1))
    source_intake.follow_account_answer(ws, store, cfg, added.id, NOW + timedelta(days=1))
    assert source_intake.intake_run(store.read(), added.id).data["full_read"] == week


def test_a_source_of_another_account_keeps_its_own_window(account):
    ws, cfg, store = account
    inbox, other = cfg.watch.sources
    other.account = "someone@example.com"
    source_intake.answer_full_read(ws, store, cfg, inbox.id, 0, NOW, by="the-person", from_now=True)
    refresh(ws, store, cfg, other.id, NOW)
    assert _taken(store, other.id)
    assert not source_intake.intake_run(store.read(), other.id).data.get("from_now")


def test_a_source_read_before_the_answer_has_what_is_unstarted_of_its_first_window_withdrawn(account):
    ws, cfg, store = account
    inbox, other = cfg.watch.sources
    refresh(ws, store, cfg, inbox.id, NOW)  # slow: the inbox's first window is taken in before the answer
    before = _taken(store, inbox.id)
    assert before and all(r.data["state"] in ("queued", "needs_you") for r in before)
    # What the screen does: the source already read is answered "Not now", the one not read yet is answered From now on.
    source_intake.answer_full_read(ws, store, cfg, inbox.id, 0, NOW, by="the-person")
    source_intake.answer_full_read(ws, store, cfg, other.id, 0, NOW, by="the-person", from_now=True)
    assert _taken(store, inbox.id) == []
    withdrawn = [store.read().get("request", r.id) for r in before]
    assert all(r.data["state"] == "done" and r.data["dismissed"] for r in withdrawn)
    refresh(ws, store, cfg, other.id, NOW + timedelta(minutes=5))
    assert _taken(store, other.id) == []
    # Nothing of the inbox was started, so its first window says what the choice left out.
    run = source_intake.intake_run(store.read(), inbox.id)
    assert run.data["from_now"] == NOW.date().isoformat()


def test_a_request_that_has_started_is_not_withdrawn_and_the_source_is_not_called_from_now(account):
    ws, cfg, store = account
    inbox, other = cfg.watch.sources
    refresh(ws, store, cfg, inbox.id, NOW)
    started = _taken(store, inbox.id)
    with store.transaction() as tx:
        cur = tx.get("request", started[0].id)
        tx.update("request", cur.id, {"state": "done"}, source_intake._ENGINE, read_version=cur.version)
    source_intake.answer_full_read(ws, store, cfg, other.id, 0, NOW, by="the-person", from_now=True)
    assert store.read().get("request", started[0].id).data["state"] == "done"
    assert not store.read().get("request", started[0].id).data.get("dismissed")
    assert not source_intake.intake_run(store.read(), inbox.id).data.get("from_now")


def test_the_watch_list_says_from_which_day_each_source_left_older_mail_out(account, tmp_path):
    from api.app import create_app
    from tests.test_first_sign_in import TOKEN

    ws, cfg, store = account
    inbox, other = cfg.watch.sources
    store.close()
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        for source in (inbox, other):
            # What the screen sends: every source of the account still waiting is answered From now on.
            assert (
                client.post(f"/api/watch/{source.id}/full-read", json={"days": 0, "from_now": True}).status_code == 200
            )
        for source in (inbox, other):
            assert client.post(f"/api/watch/{source.id}/read").status_code == 200
        listed = {row["id"]: row for row in client.get("/api/watch").json()}
        days = {listed[s.id]["from_now_on"] for s in (inbox, other)}
        assert len(days) == 1 and None not in days
        assert all(listed[s.id]["looked_back_to"] == listed[s.id]["from_now_on"] for s in (inbox, other))


# ---- older mail waits for the answer -------------------------------------------------------------------------------


def _states(store, source_id):
    return {store.read().get("request", r.id).data["state"] for r in _taken(store, source_id)}


def test_no_older_mail_of_the_account_is_taken_in_before_the_person_answers_and_the_answer_starts_exactly_its_window(
    account,
):
    from tests.test_first_sign_in import from_person

    ws, cfg, store = account
    inbox, other = cfg.watch.sources
    # A slowed read: the inbox's first read lands, and only later the other folder's, with nobody having answered.
    refresh(ws, store, cfg, inbox.id, NOW)
    refresh(ws, store, cfg, other.id, NOW + timedelta(minutes=30))
    for source in (inbox, other):
        held = _taken(store, source.id)
        assert held, "the window's mail is noted and held for the answer"
        assert {store.read().get("request", r.id).data["state"] for r in held} == {"needs_you"}
        assert all(store.read().get("request", r.id).data["awaits_reach"] for r in held)
        assert source_intake.authorization_of(store.read(), source.id, "first_window")["by"] is None
        assert source_intake.full_read_open(ws, store, cfg, source)  # the question stays open
    # New mail, dated after the first read, is read as it always was.
    inbox.settings["items"].append(from_person("fresh", 0, 0, now=NOW + timedelta(hours=1)))
    later = refresh(ws, store, cfg, inbox.id, NOW + timedelta(hours=1))
    assert later.new and len(simple.requests_of(store, intake=inbox.id)) == len(_taken(store, inbox.id))
    assert _states(store, inbox.id) == {"needs_you"}
    # Still unanswered a day on: nothing starts on a guess.
    refresh(ws, store, cfg, other.id, NOW + timedelta(days=1))
    assert _states(store, other.id) == {"needs_you"}
    # The answer starts exactly the chosen window, for every folder of the account.
    week, fortnight = cfg.watch.full_read_choices[0], cfg.watch.full_read_choices[-1]
    for source, reach in ((inbox, fortnight), (other, week)):
        source_intake.answer_full_read(ws, store, cfg, source.id, reach, NOW + timedelta(days=1), by="the-person")
        assert _states(store, source.id) == {"queued"}
        assert source_intake.intake_run(store.read(), source.id).data["full_read"] == reach
        assert source_intake.authorization_of(store.read(), source.id, "first_window")["by"] == "the-person"
    assert source_intake.intake_run(store.read(), inbox.id).data["older_read"]["reach"] == fortnight
    assert not source_intake.intake_run(store.read(), other.id).data.get("older_read")


def test_from_now_on_after_a_window_was_held_leaves_it_out_for_the_whole_account(account):
    ws, cfg, store = account
    inbox, other = cfg.watch.sources
    refresh(ws, store, cfg, inbox.id, NOW)
    source_intake.answer_full_read(ws, store, cfg, other.id, 0, NOW, by="the-person", from_now=True)
    assert _taken(store, inbox.id) == []
    refresh(ws, store, cfg, other.id, NOW + timedelta(minutes=5))
    assert _taken(store, other.id) == []


def test_the_watch_list_and_today_say_older_mail_waits_for_the_choice_and_ask_nothing_else(account, tmp_path):
    ws, cfg, store = account
    inbox, other = cfg.watch.sources
    refresh(ws, store, cfg, inbox.id, NOW)
    from engine.today_queue import queue

    assert not [x for x in queue(ws, store, cfg, NOW) if x.kind == "intake_go"]
    from engine import acquisition

    progress = {p.source: p for p in acquisition.snapshot(store, cfg, NOW).sources}[inbox.id]
    assert progress.first_hold == acquisition.CHOICE


def test_a_first_read_that_is_throttled_and_retried_after_from_now_on_was_answered_takes_no_older_mail_and_says_so(
    tmp_path, monkeypatch
):
    """The shared-account case with a real throttle: one folder's first read is refused with a wait, From now on is
    answered for the account during the wait, and the retry takes nothing older and reports that choice."""
    from tests import test_first_sign_in as sign_in

    marker = tmp_path / "throttle-on"
    marker.write_text("x", encoding="utf-8")
    throttling = (
        sign_in.KEPT_WHERE.replace(
            "from engine.plugin_api import MessageDetails, Poll, Settings, SourceItem",
            "import os\nfrom engine.plugin_api import ConnectorError, MessageDetails, Poll, Settings, SourceItem",
        )
        .replace(
            "def poll(settings, state, context):\n",
            "def poll(settings, state, context):\n"
            '    if settings.log.startswith("throttle:") and os.path.exists(settings.log[9:]):\n'
            '        raise ConnectorError("throttled", "slow down", retry_after=60)\n',
        )
        .replace("    if settings.log:\n", '    if settings.log and not settings.log.startswith("throttle:"):\n')
    )
    assert throttling != sign_in.KEPT_WHERE and "ConnectorError" in throttling
    monkeypatch.setattr(sign_in, "KEPT_WHERE", throttling)
    ws, cfg, store = two_accounts(tmp_path)
    try:
        for source in cfg.watch.sources:
            source.account = ACCOUNT
        inbox, other = cfg.watch.sources
        other.settings["log"] = f"throttle:{marker}"
        refresh(ws, store, cfg, inbox.id, NOW)
        first = refresh(ws, store, cfg, other.id, NOW + timedelta(minutes=1))
        assert first.outcome == "throttled"
        assert _taken(store, other.id) == []  # a refused read took in nothing
        # During the wait the person answers From now on, for the account.
        source_intake.answer_full_read(
            ws, store, cfg, other.id, 0, NOW + timedelta(minutes=2), by="the-person", from_now=True
        )
        marker.unlink()
        retried_at = NOW + timedelta(minutes=5)  # past the service's wait
        again = refresh(ws, store, cfg, other.id, retried_at)
        assert again.outcome != "throttled"
        assert _taken(store, other.id) == [] and _taken(store, inbox.id) == []
        run = source_intake.intake_run(store.read(), other.id)
        assert run.data["from_now"] == retried_at.date().isoformat()
        assert source_intake.authorization_of(store.read(), other.id, "first_window")["days"] == 0
        from engine import acquisition

        progress = {p.source: p for p in acquisition.snapshot(store, cfg, retried_at).sources}[other.id]
        assert progress.reading == "from_now"
    finally:
        store.close()


def _held_for_the_account(account):
    """Both folders read once and "not now" said to how far back, for each; then the inbox looked further back."""
    ws, cfg, store = account
    inbox, other = cfg.watch.sources
    for source in (inbox, other):
        refresh(ws, store, cfg, source.id, NOW)
        source_intake.answer_full_read(ws, store, cfg, source.id, 0, NOW, by="the-person")
        assert source_intake.reach_unanswered(cfg, store, source)
        assert _states(store, source.id) == {"needs_you"}
    return ws, cfg, store, inbox, other


def _lines(ws, cfg, store):
    from engine.today_queue import queue

    return [x for x in queue(ws, store, cfg, NOW) if x.kind == "intake_go"]


def test_one_start_sets_off_everything_held_for_the_account_and_its_line_counts_and_prices_all_of_it(account):
    ws, cfg, store, inbox, other = _held_for_the_account(account)
    cfg.ai.budgets.confirm_above_usd = 0.0  # however little it costs, only the line's own Start sets it off
    assert _lines(ws, cfg, store) == []  # not now: nothing is offered until something of the account is asked for
    with store.transaction() as tx:  # the inbox was looked further back, so its line stands on Today
        for r in _taken(store, inbox.id):
            tx.update("request", r.id, {"awaits_reach": False}, source_intake._GO, read_version=r.version)
    both = [source_intake.waiting_cost(ws, store, cfg, s.id) for s in (inbox, other)]
    (line,) = _lines(ws, cfg, store)
    assert line.sources == [inbox.id, other.id] and line.subject == ACCOUNT
    assert line.count == sum(c.count for c in both) and all(c.count for c in both)
    assert line.estimate_max_usd == pytest.approx(sum(c.at_most for c in both), abs=0.001)
    assert source_intake.start_account(ws, store, cfg, inbox.id, by="the-person") == line.count
    for source in (inbox, other):
        assert _states(store, source.id) == {"queued"}
        assert not source_intake.reach_unanswered(cfg, store, source)
        assert not source_intake.full_read_later(cfg, store, source)
    assert _lines(ws, cfg, store) == []


def test_start_for_one_account_starts_nothing_of_another_account(account):
    ws, cfg, store, inbox, other = _held_for_the_account(account)
    other.account = "another@example.com"
    source_intake.start_account(ws, store, cfg, inbox.id, by="the-person")
    assert _states(store, inbox.id) == {"queued"} and _states(store, other.id) == {"needs_you"}
    assert source_intake.reach_unanswered(cfg, store, other)


def test_a_folder_read_after_the_start_waits_for_its_own_start_however_little_it_costs(account):
    ws, cfg, store = account
    inbox, other = cfg.watch.sources
    cfg.ai.budgets.confirm_above_usd = 1000.0
    refresh(ws, store, cfg, inbox.id, NOW)
    source_intake.start_account(ws, store, cfg, inbox.id, by="the-person")
    refresh(ws, store, cfg, other.id, NOW)
    assert _states(store, other.id) == {"needs_you"}
    (line,) = _lines(ws, cfg, store)
    assert line.sources == [other.id] and line.count == len(_taken(store, other.id))


def test_start_leaves_out_a_folder_that_is_turned_off(account):
    ws, cfg, store, inbox, other = _held_for_the_account(account)
    other.enabled = False
    assert source_intake.account_sources(cfg, inbox.id) == [inbox.id]
    source_intake.start_account(ws, store, cfg, inbox.id, by="the-person")
    assert _states(store, inbox.id) == {"queued"} and _states(store, other.id) == {"needs_you"}


def test_a_folder_turned_off_has_no_line_of_its_own_beside_its_accounts(account):
    """S-3166: two folders hold mail and one is off: the line counts the one that is on, and there is one line."""
    ws, cfg, store, inbox, other = _held_for_the_account(account)
    with store.transaction() as tx:
        for source in (inbox, other):
            for r in _taken(store, source.id):
                tx.update("request", r.id, {"awaits_reach": False}, source_intake._GO, read_version=r.version)
    for off, on in ((inbox, other), (other, inbox)):
        off.enabled, on.enabled = False, True
        (line,) = _lines(ws, cfg, store)
        assert line.sources == [on.id] and line.count == len(_taken(store, on.id))


def test_a_late_message_never_starts_what_a_folder_holds_for_its_own_start(account):
    """S-3166: mail dated inside the folder's first two weeks that only a later read delivers joins what is held."""
    from tests.test_first_sign_in import from_person

    ws, cfg, store = account
    inbox, other = cfg.watch.sources
    cfg.ai.budgets.confirm_above_usd = 1000.0
    refresh(ws, store, cfg, inbox.id, NOW)
    source_intake.start_account(ws, store, cfg, inbox.id, by="the-person")
    refresh(ws, store, cfg, other.id, NOW)
    held = _taken(store, other.id)
    other.settings["items"].append(from_person("late", 2, 0, now=NOW))
    refresh(ws, store, cfg, other.id, NOW + timedelta(hours=1))
    assert _states(store, other.id) == {"needs_you"} and len(_taken(store, other.id)) == len(held) + 1


def test_one_start_covers_a_mailbox_connected_by_its_password_and_the_folders_read_beside_it(account):
    ws, cfg, store, inbox, sent = _held_for_the_account(account)
    inbox.account = sent.account = None
    sent.mailbox = inbox.id
    assert source_intake.account_sources(cfg, inbox.id) == source_intake.account_sources(cfg, sent.id)
    source_intake.start_account(ws, store, cfg, inbox.id, by="the-person")
    assert _states(store, inbox.id) == _states(store, sent.id) == {"queued"}


def test_what_a_folder_still_holds_once_its_account_was_started_has_its_own_start_on_today(account):
    """A folder that was off when Start was pressed, or whose hold an earlier version left behind, is never stuck."""
    ws, cfg, store, inbox, other = _held_for_the_account(account)
    other.enabled = False
    source_intake.start_account(ws, store, cfg, inbox.id, by="the-person")
    assert _lines(ws, cfg, store) == []  # a folder that is off asks for nothing
    other.enabled = True
    assert source_intake.reach_unanswered(cfg, store, other)
    (line,) = _lines(ws, cfg, store)
    assert line.source == other.id and line.count == len(_taken(store, other.id))
    source_intake.start_account(ws, store, cfg, line.source, by="the-person")
    assert _states(store, other.id) == {"queued"} and _lines(ws, cfg, store) == []
    assert not source_intake.reach_unanswered(cfg, store, other)


def _told(ws, store, cfg, now):
    """How today stands with the account's folders: what the brief lacks, and what the header says is behind."""
    from engine import acquisition, brief_coverage

    found = acquisition.snapshot(store, cfg, now)
    day = brief_coverage.of_snapshot(store, cfg, found, now)
    return {s.source: s.why for s in day.sources if s.source in day.gaps}, found.standing.behind


def test_older_mail_waiting_for_the_choice_is_the_briefs_one_gap_and_nothing_once_it_is_put_off(account):
    """S-3120"""
    ws, cfg, store = account
    inbox, other = cfg.watch.sources
    for source in (inbox, other):
        refresh(ws, store, cfg, source.id, NOW)
    gaps, behind = _told(ws, store, cfg, NOW)
    assert set(gaps.values()) == {"choice"} and len(behind) == len(gaps)
    for source in (inbox, other):
        source_intake.answer_full_read(ws, store, cfg, source.id, 0, NOW, by="the-person")
        assert source_intake.full_read_later(cfg, store, source)
    assert _told(ws, store, cfg, NOW) == ({}, [])
    assert _states(store, inbox.id) == {"needs_you"}, "the mail still waits, for when they choose"
