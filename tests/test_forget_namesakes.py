"""Forgetting one person reaches only them (S-1597): other people who share a first name, the workspace's own person and
ordinary words that match an alias are left as they were; mail counts as theirs only from one of their addresses; and
a change made after the forget can still be undone."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from engine.applier import apply_as_person
from engine.applier import undo as undo_changeset
from engine.forget_reach import FORGOTTEN_NAME, plan_of
from engine.people_forget import forget_person
from engine.storage import Store
from engine.storage.store import WriteContext

FIRST = "Orrin"
NAME = f"{FIRST} Velde"
ALIAS = "Bill"
EMAIL = "orrin.velde@example.com"
NAMESAKE = f"{FIRST} Lusk"
YOU = f"{FIRST} Tabb"
BILL = "Pays the electricity bill on Fridays"
_NOW = datetime(2026, 11, 10, 9, 0, tzinfo=UTC).isoformat()
_W = WriteContext(actor="pm", trust="trusted", op="seed")


@pytest.fixture
def env(workspace):
    probe = workspace.config(env={})
    store = Store(workspace.db_path, cfg=probe)
    with store.transaction() as tx:
        you = tx.create("person", {"full_name": YOU, "first_name": FIRST}, _W)
    cfg = workspace.config(env={"THIMBLEBY__WORKSPACE__USER__PERSON": you.id})
    store.close()
    store = Store(workspace.db_path, cfg=cfg)
    yield workspace, cfg, store, you.id
    store.close()


def _mail(tx, key: str, sender: str) -> str:
    return tx.create(
        "snapshot",
        {
            "source": "inbox",
            "key": key,
            "title": "A note",
            "content_hash": "",
            "author": sender,
            "seen_at": _NOW,
            "message": {"sender": sender, "received": _NOW, "participants": []},
        },
        _W,
    ).id


def _seed(store) -> dict[str, str]:
    ids: dict[str, str] = {}
    with store.transaction() as tx:
        person = tx.create(
            "person",
            {"full_name": NAME, "first_name": FIRST, "aliases": [ALIAS], "how_to_reach": {"email": [EMAIL]}},
            _W,
        )
        ids["person"] = person.id
        ids["namesake"] = tx.create(
            "person", {"full_name": NAMESAKE, "first_name": FIRST, "why_they_matter": f"Met {NAME} at the fair"}, _W
        ).id
        ids["bill"] = tx.create("note", {"text": BILL}, _W).id
        ids["other_first"] = tx.create("note", {"text": f"{FIRST} from the shop rang"}, _W).id
        ids["full"] = tx.create("note", {"text": f"Call {NAME} back"}, _W).id
        ids["about"] = tx.create(
            "question", {"to": person.id, "title": f"Ask {FIRST} about the shelf", "text": "Where?"}, _W
        ).id
        ids["theirs"] = _mail(tx, "m1", f"{NAME} <{EMAIL}>")
        ids["name_only"] = _mail(tx, "m2", f"{NAME} <other.velde@example.com>")
        ids["alias_sender"] = _mail(tx, "m3", f"{ALIAS} Marsh <bill.marsh@example.com>")
    return ids


def _forget(ws, cfg, store, ids, **kw):
    version = store.read().get("person", ids["person"]).version
    return forget_person(ws, store, cfg, ids["person"], read_version=version, summary="Forgot a person", **kw)


def test_a_namesake_your_own_record_and_an_ordinary_word_are_left_alone(env):
    ws, cfg, store, you = env
    ids = _seed(store)
    _forget(ws, cfg, store, ids)
    view = store.read()
    namesake = view.get("person", ids["namesake"]).data
    assert namesake["full_name"] == NAMESAKE and namesake["first_name"] == FIRST
    assert namesake["why_they_matter"] == f"Met {FORGOTTEN_NAME} at the fair", "their full name goes wherever it is"
    mine = view.get("person", you).data
    assert mine["full_name"] == YOU and mine["first_name"] == FIRST
    assert view.get("note", ids["bill"]).data["text"] == BILL
    assert view.get("note", ids["other_first"]).data["text"] == f"{FIRST} from the shop rang"
    assert view.get("note", ids["full"]).data["text"] == f"Call {FORGOTTEN_NAME} back"
    assert view.get("question", ids["about"]).data["title"] == f"Ask {FORGOTTEN_NAME} about the shelf", (
        "a record about them by id loses their first name too"
    )


def test_mail_is_theirs_only_from_their_address_and_a_name_only_match_is_kept_unless_asked(env):
    ws, cfg, store, _ = env
    ids = _seed(store)
    plan = plan_of(store.read(), ids["person"], ws.root)
    assert plan.snapshots == [ids["theirs"]]
    assert plan.named_only == [ids["name_only"]], "a sender showing only their name is set apart for the person"
    _forget(ws, cfg, store, ids)
    view = store.read()
    assert view.get("snapshot", ids["theirs"]).data["message"]["sender"] is None
    assert (
        view.get("snapshot", ids["alias_sender"]).data["message"]["sender"] == f"{ALIAS} Marsh <bill.marsh@example.com>"
    )
    assert "other.velde@example.com" in view.get("snapshot", ids["name_only"]).data["message"]["sender"]


def test_mail_showing_only_their_name_is_forgotten_when_the_person_says_so(env):
    ws, cfg, store, _ = env
    ids = _seed(store)
    _forget(ws, cfg, store, ids, with_named_mail=True)
    assert store.read().get("snapshot", ids["name_only"]).data["message"]["sender"] is None


def test_a_change_made_after_the_forget_can_be_undone(env):
    ws, cfg, store, _ = env
    ids = _seed(store)
    _forget(ws, cfg, store, ids)
    for kind, record_id in (("note", ids["full"]), ("person", ids["namesake"])):
        held = store.read().get(kind, record_id)
        field = "text" if kind == "note" else "why_they_matter"
        cs = apply_as_person(
            store,
            cfg,
            [
                {
                    "op": "record.edit",
                    "record": {"kind": kind, "id": record_id},
                    "fields": {field: "Rewritten later"},
                    "read_version": held.version,
                }
            ],
            "Edited later",
        )
        report = undo_changeset(store, cs)
        assert report.skipped == [] and report.restored, f"{kind} {record_id}: {report.skipped}"
        assert store.read().get(kind, record_id).data[field] == held.data[field]


def test_the_preview_counts_what_the_forget_reaches_and_names_the_other_people_it_changes(env):
    from engine.forget_reach import preview

    ws, cfg, store, you = env
    ids = _seed(store)
    found = preview(store.read(), ids["person"], ws.root, you=you)
    assert (found.mail, found.named_only) == (1, 1)
    assert found.people == [ids["namesake"]], "the namesake's note changes; your own record and theirs never do"
    assert found.records >= 3
    assert store.read().get("note", ids["full"]).data["text"] == f"Call {NAME} back", "the preview writes nothing"


def _client(workspace):
    from fastapi.testclient import TestClient

    from api.app import create_app

    cfg = workspace.config(env={})
    client = TestClient(create_app(workspace, cfg, "test-token", start_worker=False))
    client.headers["Authorization"] = "Bearer test-token"
    return client, cfg.server.base_path.rstrip("/") + "/api", cfg


@pytest.mark.parametrize("word", ["Bill", "John"])
def test_a_contact_saved_under_one_word_is_replaced_only_where_it_names_them(workspace, word):
    """S-1678 item 1: a one-word full name is a first name. Ordinary words, another person's name and a shop's name
    that use it stay, in any letter case; a record about them loses it."""
    client, api, cfg = _client(workspace)
    email = f"{word.lower()}.pell@example.com"
    made = client.post(f"{api}/people", json={"full_name": word, "how_to_reach": {"email": [email]}})
    assert made.status_code == 200, made.text
    pid = made.json()["id"]
    lower = word.lower()
    kept = [
        ("person", "why_they_matter", f"Sends the water {lower} every quarter"),
        ("action", "text", f"Pay the electricity {lower}"),
        ("fact", "text", f"The phone {lower} is paid by direct debit"),
        ("note", "text", f"Call {word} Doe about the print run"),
        ("organization", "name", f"{word} Lewis"),
        ("note", "text", f"Ask about the {lower} deere mower"),
    ]
    store = Store(workspace.db_path, cfg=cfg)
    ids: list[str] = []
    try:
        with store.transaction() as tx:
            for kind, key, text in kept:
                data = {key: text, "full_name": "Wren Lusk"} if kind == "person" else {key: text}
                if kind == "action":
                    data["owners"] = [{"person": ids[0]}]
                ids.append(tx.create(kind, data, _W).id)
            about = tx.create("note", {"text": f"{word} <{email}> said yes"}, _W).id
            asked = tx.create("question", {"to": pid, "title": f"Ask {word} about the shelf", "text": "Where?"}, _W).id
    finally:
        store.close()
    preview = client.get(f"{api}/records/person/{pid}/forget").json()
    assert (preview["records"], preview["named_records"]) == (2, 2), preview
    assert preview["people"] == [], "another person's note that only uses the word as a word does not change"
    version = client.get(f"{api}/record-pages/{pid}", params={"kind": "person"}).json()["version"]
    done = client.post(f"{api}/records/person/{pid}/forget", json={"read_version": version})
    assert done.status_code == 200 and done.json()["changeset"], done.text
    store = Store(workspace.db_path, cfg=cfg)
    try:
        view = store.read()
        for (kind, key, text), record_id in zip(kept, ids, strict=True):
            assert view.get(kind, record_id).data[key] == text
        assert view.get("note", about).data["text"] == f"{FORGOTTEN_NAME} <forgotten address> said yes"
        assert view.get("question", asked).data["title"] == f"Ask {FORGOTTEN_NAME} about the shelf"
    finally:
        store.close()


APRIL = "April"
ALIASES = ["Bill", "Will", "Mark"]
ORDINARY = [
    "Send the invoice by April 30",
    "The lease ends in April 2027",
    "Bill for the roof repair is due Friday",
    "Will the plumber come on Monday?",
    "Mark the boxes for the attic",
]


def _seed_capitals(store) -> dict[str, str]:
    with store.transaction() as tx:
        person = tx.create(
            "person",
            {"full_name": f"{APRIL} Ostrander", "first_name": APRIL, "aliases": ALIASES},
            _W,
        )
        ids = {"person": person.id}
        for n, text in enumerate(ORDINARY):
            ids[f"ordinary{n}"] = tx.create("note", {"text": text}, _W).id
        ids["about"] = tx.create(
            "question", {"to": person.id, "title": f"Ask {APRIL} whether {ALIASES[1]} can come", "text": "?"}, _W
        ).id
    return ids


def test_a_first_name_or_alias_written_only_with_a_capital_stays_where_it_is_not_about_them(env):
    """S-1678 item 3: "April", "Bill", "Will" and "Mark", written only with a capital, are replaced in what is about
    them; elsewhere they stay unless the person ticks the counted box, and the preview's counts say so."""
    from engine.forget_reach import preview

    ws, cfg, store, you = env
    ids = _seed_capitals(store)
    found = preview(store.read(), ids["person"], ws.root, you=you)
    assert found.records == 1, "only the question about them changes without the tick"
    assert found.named_records == len(ORDINARY), "the rest is counted for the tick box"
    _forget(ws, cfg, store, ids)
    view = store.read()
    for n, text in enumerate(ORDINARY):
        assert view.get("note", ids[f"ordinary{n}"]).data["text"] == text
    assert view.get("question", ids["about"]).data["title"] == f"Ask {FORGOTTEN_NAME} whether {FORGOTTEN_NAME} can come"


def test_what_shows_only_a_first_name_or_alias_is_replaced_too_when_the_person_ticks_it(env):
    ws, cfg, store, _ = env
    ids = _seed_capitals(store)
    _forget(ws, cfg, store, ids, with_named_mail=True)
    view = store.read()
    assert [view.get("note", ids[f"ordinary{n}"]).data["text"] for n in range(len(ORDINARY))] == [
        f"Send the invoice by {FORGOTTEN_NAME} 30",
        f"The lease ends in {FORGOTTEN_NAME} 2027",
        f"{FORGOTTEN_NAME} for the roof repair is due Friday",
        f"{FORGOTTEN_NAME} the plumber come on Monday?",
        f"{FORGOTTEN_NAME} the boxes for the attic",
    ]
