"""Taking a request up and removing it can't both win (S-2876, design 6.12): what the person removes from the line is
never sent to an AI service, and once the assistant has started, Remove says so."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import dispatcher, read_image, transcribe
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.dispatcher import dismiss, process, undismiss, wait_for_network
from engine.intake import hand_in
from engine.storage import Store, StoreError
from tests.test_capture import PICTURE, SOUND, workspace
from tests.test_pipeline import NOW, answers
from tests.test_pipeline import env as env

NOTE = "Move the made-up launch to Friday"


def row(store, request):
    return store.read().get("request", request)


def remove(ws, cfg, store, request):
    """Remove, as the screen asks for it: through another connection, with the version it shows."""
    with TestClient(create_app(ws, cfg, "t", start_worker=False), headers={"Authorization": "Bearer t"}) as client:
        url = f"{cfg.server.base_path.rstrip('/')}/api/requests/{request}/dismiss"
        return client.post(url, json={"read_version": row(store, request).version})


def run(ws, cfg, store, request):
    return process(ws, store, cfg, Router(cfg, store, env={}), request, now=NOW)


def replaced_by(store, old, new):
    with store.transaction() as tx:
        cur = tx.get("request", old)
        gone = {"superseded_by": new, "state": "done"}
        tx.update("request", old, gone, dispatcher._ENGINE, read_version=cur.version)


@pytest.mark.parametrize("offline", [False, True])
@pytest.mark.parametrize("window", ["person_is_set", "build_packet", "request_range"])
def test_what_is_removed_before_its_call_is_never_sent_counted_or_made(env, monkeypatch, window, offline):
    """In each moment between reading the request and calling the service; the last two only while it waits for the
    network, since otherwise it is with the assistant by then, and Remove says so."""
    ws, cfg, store = env
    request = hand_in(ws, store, pasted=NOTE, now=NOW).request
    asked = answers({"summary": "Nothing", "ops": []})
    if offline:
        wait_for_network(store, cfg, request, NOW)
    attempts = row(store, request).data["attempts"]
    real, replies = getattr(dispatcher, window), []

    def then_removed(*args, **kwargs):
        found = real(*args, **kwargs)
        if not replies:
            replies.append(remove(ws, cfg, store, request))
        return found

    monkeypatch.setattr(dispatcher, window, then_removed)
    done = run(ws, cfg, store, request)
    (reply,), data = replies, row(store, request).data
    if window == "person_is_set" or offline:
        assert reply.status_code == 200 and done is None and asked == []
        assert data["state"] == "done" and data["dismissed"] and data["attempts"] == attempts
        assert not store.read().list("run") and not store.read().list("changeset")
    else:
        assert reply.status_code == 409 and "has started" in reply.json()["detail"]
        assert len(asked) == 1 and data["state"] in ("review", "done") and not data.get("dismissed")


@pytest.mark.parametrize("offline", [False, True])
def test_remove_while_the_call_is_made_says_the_assistant_has_started(env, offline):
    ws, cfg, store = env
    request = hand_in(ws, store, pasted=NOTE, now=NOW).request
    if offline:
        wait_for_network(store, cfg, request, NOW)
    called, go_on, calls = Event(), Event(), []

    def answer(task):
        calls.append(task)
        called.set()
        assert go_on.wait(20)
        return '{"summary": "Nothing", "ops": []}'

    set_responder(answer)
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(run, ws, cfg, store, request)
        try:
            assert called.wait(20)
            before = row(store, request)
            assert before.data["state"] == ("queued" if offline else "running")
            reply = remove(ws, cfg, store, request)
        finally:
            go_on.set()
        task.result(30)
    assert reply.status_code == 409 and "has started" in reply.json()["detail"]
    after = row(store, request).data
    assert len(calls) == 1 and after["state"] in ("review", "done") and not after.get("dismissed")
    assert not dispatcher._SENDING  # nothing is held once the call has ended


def test_undoing_the_hand_in_while_its_call_is_made_is_refused(env):
    from engine import reversal
    from engine.storage import WriteContext

    ws, cfg, store = env
    request = hand_in(ws, store, pasted=NOTE, now=NOW).request
    wait_for_network(store, cfg, request, NOW)
    entries = [e for e in store.read().ledger() if e["record_id"] == request]
    with dispatcher.sending(store, request) as ours:
        assert ours
        with pytest.raises(StoreError, match="has started"), store.transaction() as tx:
            reversal.put_back_in(tx, entries, WriteContext("pm", "trusted", "undo"))
    assert row(store, request).data["state"] == "queued"


def test_a_request_another_took_the_place_of_is_not_sent(env, monkeypatch):
    ws, cfg, store = env
    old = hand_in(ws, store, pasted=NOTE, now=NOW).request
    wait_for_network(store, cfg, old, NOW)
    asked = answers({"summary": "Nothing", "ops": []})
    real = dispatcher.build_packet

    def then_replaced(*args, **kwargs):
        found = real(*args, **kwargs)
        new = hand_in(ws, store, pasted=NOTE + " again", now=NOW).request
        replaced_by(store, old, new)
        return found

    monkeypatch.setattr(dispatcher, "build_packet", then_replaced)
    assert run(ws, cfg, store, old) is None
    assert asked == [] and row(store, old).data["state"] == "done"


def test_nothing_a_run_says_later_brings_back_what_was_removed(env):
    ws, cfg, store = env
    request = hand_in(ws, store, pasted=NOTE, now=NOW).request
    dismiss(store, request, row(store, request).version)
    held = row(store, request)
    dispatcher.needs_you(store, request, "Stopped")
    wait_for_network(store, cfg, request, NOW)
    dispatcher.wait_after_no_work(store, cfg, request, NOW, {})
    dispatcher.stop_or_retry(store, cfg, request, dispatcher._Outcome(retry="Failed", stop="Failed"), NOW)
    assert not dispatcher.take_up(store, request)
    after = row(store, request)
    assert after.version == held.version and after.data == held.data


def test_an_answer_whose_request_was_replaced_as_it_was_applied_leaves_nothing(env, monkeypatch):
    ws, cfg, store = env
    request = hand_in(ws, store, note="Note that the made-up launch moved", now=NOW).request
    new = hand_in(ws, store, pasted="Another", now=NOW).request
    answers({"summary": "Kept", "ops": [{"op": "note", "text": "The made-up launch moved"}]})
    real = dispatcher.apply_changeset

    def replaced_first(*args, **kwargs):
        replaced_by(store, request, new)
        return real(*args, **kwargs)

    monkeypatch.setattr(dispatcher, "apply_changeset", replaced_first)
    assert run(ws, cfg, store, request) is None
    data = row(store, request).data
    assert data["state"] == "done" and not data.get("changeset") and not data.get("held_answer")
    assert not store.read().list("changeset")


def test_two_connections_never_both_win(env):
    """Taking up and removing at the same moment, many times: exactly one of them does it."""
    ws, cfg, store = env
    other = Store(ws.db_path, cfg=cfg)
    taken = removed = 0
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            for n in range(40):
                request = hand_in(ws, store, pasted=f"{NOTE} {n}", now=NOW).request
                version = row(store, request).version

                def drop(request=request, version=version):
                    try:
                        dismiss(other, request, version)
                        return True
                    except (StoreError, ValueError):
                        return False

                up, gone = pool.submit(dispatcher.take_up, store, request), pool.submit(drop)
                assert up.result(20) != gone.result(20)
                assert row(store, request).data["state"] == ("running" if up.result() else "done")
                taken, removed = taken + up.result(), removed + gone.result()
    finally:
        other.close()
    assert taken + removed == 40


@pytest.mark.parametrize("offline", [False, True])
@pytest.mark.parametrize("kind", ["voice", "picture"])
def test_a_removed_voice_note_or_picture_is_never_sent(tmp_path, monkeypatch, kind, offline):
    ws, cfg, store = workspace(tmp_path, ai={"image_models": ["default"]})
    try:
        set_responder(lambda task: pytest.fail("it was sent"))
        if kind == "voice":
            module, request = transcribe, transcribe.hand_in(store, cfg, SOUND, name="memo.m4a", media_type="audio/mp4")
        else:
            router = Router(cfg, store, env={})
            module, handed = read_image, read_image.hand_in(ws, store, cfg, router, PICTURE, name="a.png")
            request = handed.request
        if offline:
            wait_for_network(store, cfg, request, NOW)
        real, gone = module.task_for, []

        def then_removed(*args, **kwargs):
            found = real(*args, **kwargs)
            gone.append(dismiss(store, request, row(store, request).version))
            return found

        monkeypatch.setattr(module, "task_for", then_removed)
        assert run(ws, cfg, store, request) is None
        assert gone and row(store, request).data["state"] == "done" and row(store, request).data["dismissed"]
        assert not store.read().list("run")
    finally:
        store.close()
        set_responder(None)


@pytest.fixture
def sorted_mail(tmp_path):
    """Four messages waiting for the first go, sorted two at a time; `asked` is what each call was sent."""
    from engine import watch
    from tests.test_mail_sorting import Account, make, read, requests_in, rows_of, unplaced

    account, during = Account(answers={}), []

    def answer(task):
        for act in during:
            act(len(account.tasks))
        return account(task)

    set_responder(answer)
    ws, cfg, store = make(
        tmp_path, [unplaced(i) for i in range(4)], ai=[("first_go: false", "first_go: true")], sorting_batch=2
    )
    read(ws, store)

    def titles():
        return {store.read().get("source", r.data["source"]).data["title"]: r.id for r in requests_in(store, "queued")}

    class Mail:
        remove = staticmethod(lambda title: remove(ws, cfg, store, titles_then[title]))
        sort = staticmethod(lambda: watch.sort_before_first_go(ws, store, cfg))
        asked = staticmethod(lambda: [[r["subject"] for r in rows_of(t)] for t in account.tasks])

    titles_then = titles()
    mail = Mail()
    mail.store, mail.during, mail.titles, mail.account = store, during, titles_then, account
    yield mail
    store.close()
    set_responder(None)


def test_mail_removed_while_an_earlier_batch_is_sorted_is_not_in_its_own(sorted_mail):
    """Each batch is looked at again just before it is sent (A09), and one with nothing left makes no call."""
    mail = sorted_mail
    first, (gone_title, stays), replies = list(mail.titles)[:2], list(mail.titles)[2:], []
    mail.during.append(lambda n: replies.append(mail.remove(gone_title).status_code) if n == 0 else None)
    mail.sort()
    assert replies == [200] and mail.asked() == [first, [stays]]
    gone = row(mail.store, mail.titles[gone_title]).data
    assert gone["dismissed"] and gone["state"] == "done"


def test_remove_says_the_assistant_has_started_while_the_messages_own_batch_is_sorted(sorted_mail):
    mail, replies = sorted_mail, []

    def now(_n):
        if not replies:
            mine = next(iter(mail.titles))
            replies.append(mail.remove(mine))

    mail.during.append(now)
    mail.sort()
    assert replies[0].status_code == 409 and "has started" in replies[0].json()["detail"]
    assert not dispatcher._SENDING


def test_a_batch_whose_messages_were_all_removed_makes_no_call(sorted_mail):
    mail = sorted_mail
    later = list(mail.titles)[2:]
    mail.during.append(lambda n: [mail.remove(t) for t in later] if n == 0 else None)
    mail.sort()
    assert len(mail.asked()) == 1 and not set(mail.asked()[0]) & set(later)


@pytest.mark.parametrize("answer", ["work", "sales"])
def test_undo_after_removing_a_message_works_when_its_sorting_ends_later(sorted_mail, answer):
    """The answer for a message removed meanwhile changes nothing of it, so the Undo offered still fits (A28)."""
    mail, replies = sorted_mail, []
    first = next(iter(mail.titles))
    mail.account.answers = {first: answer}
    mail.during.append(lambda n: replies.append(mail.remove(first)) if n == 1 else None)
    mail.sort()
    assert [r.status_code for r in replies] == [200]
    gone = row(mail.store, mail.titles[first])
    assert gone.version == replies[0].json()["version"] and not gone.data.get("set_aside")
    undismiss(mail.store, mail.titles[first], replies[0].json()["version"])
    assert row(mail.store, mail.titles[first]).data["state"] == "queued"
