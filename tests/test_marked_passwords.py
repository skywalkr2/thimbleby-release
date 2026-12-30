"""The person says what is a password or a code, and it is one however a sentence words it (design 6.7, 7.9): named
at the yes, left out where nobody is asked, and shown only when they press Show. Every value is made up."""

# ruff: noqa: F811

from __future__ import annotations

import json
import logging
import re
import time
from datetime import date

import pytest

from engine import act_codes, secret_list, secret_marks, secrets_kept, secrets_readable
from engine.applier import Context, Inputs, apply_as_person, apply_changeset
from engine.names import People
from engine.ops import CHANGESET
from engine.secret_words import bare
from engine.storage import StoreError, WriteContext
from engine.storage.export import export_data
from tests import marked_password_texts as texts
from tests.test_done_tab import ME, PROJECT, api, make  # noqa: F401
from tests.test_knowledge_records import request
from tests.test_secrets_kept import COLLEAGUE, draft, run

W = WriteContext("pm", "trusted", "test.write")
VALUE = "blue river stone"
FIRST = COLLEAGUE["full_name"].split()[0]


def keep(client, name, value, **more):
    """What the dialog sends, and the change it made."""
    done = client.post("/api/passwords", json={"name": name, "value": value, **more})
    assert done.status_code == 200, done.text
    return done.json()["changeset"]


def put(store, kind, **data) -> str:
    with store.transaction() as tx:
        return tx.create(kind, data, W).id


def typed(store, text) -> str:
    return put(store, "fact", text=text, basis="person")


def rows(client) -> list[dict]:
    return client.get("/api/passwords").json()["rows"]


def row(client, name) -> dict:
    (found,) = [r for r in rows(client) if r["name"] == name and not r["earlier"]]
    return found


def of(found) -> dict:
    return {"id": found["id"], "version": found["version"]}


def shown(client, found) -> str:
    return client.post("/api/passwords/show", json=of(found)).json()["value"]


def message(body, subject="Hello") -> dict:
    return {"target": {"kind": "message", "recipients": []}, "parts": {"subject": subject, "body": body}}


def lines(store, cfg, body) -> list[str]:
    return [c.name for c in act_codes.codes(store, cfg, message(f"Hello {FIRST},\n\n{body}"))]


# ---- however a sentence words it


def test_every_message_that_gives_a_marked_password_away_has_its_line_at_the_yes(api):
    client, store, cfg = api
    keep(client, "Wifi password", "sunflower")
    assert [b for b in texts.WIFI if not lines(store, cfg, b)] == []
    named = [b for b in texts.WIFI if b not in texts.ANOTHER_WORD and "the Wifi password" not in lines(store, cfg, b)]
    assert named == []


@pytest.mark.parametrize(("said", "value", "bodies"), texts.OTHERS, ids=[v for _, v, _ in texts.OTHERS])
def test_so_does_one_that_is_a_name_a_short_number_or_a_year(api, said, value, bodies):
    client, store, cfg = api
    keep(client, "Netflix", value)
    assert [b for b in bodies if lines(store, cfg, b) != ["the password or code for Netflix"]] == []


@pytest.mark.parametrize(("said", "value"), texts.SAID, ids=[s for s, _ in texts.SAID])
def test_a_password_picked_out_of_any_sentence_is_one_in_every_other(api, said, value):
    client, store, cfg = api
    fact = typed(store, said)
    keep(client, "Front room", value, record={"kind": "fact", "id": fact})
    name = "the password or code for Front room"
    for body in (said, f"For you: {value}", f"It opens with {value.upper()}, as before."):
        assert name in lines(store, cfg, body), body
    assert value.casefold() not in secrets_kept.door(store, cfg)(said).casefold()
    assert value.casefold() not in secrets_readable.of(store, store.read()).text(said).casefold()


def test_a_longer_word_with_it_inside_is_another_word(api):
    client, store, cfg = api
    keep(client, "Wifi password", "sunflower")
    for body in ("The sunflowers arrived.", "Ask mysunflower about it.", "Order sunflower1 again."):
        assert lines(store, cfg, body) == [], body


@pytest.mark.parametrize(
    ("value", "bodies"),
    [
        (
            "sunflower",
            ["GUEST-sunflower", "The wifi is STUDIO-sunflower", "Room 5.Sunflower gets you on", "WPA2-sunflower"],
        ),
        ("731", ["SAFE-731", "The PIN-731 opens it", "ALARM-7-3-1"]),
        (VALUE, [f"VPN-{VALUE}", f"2026-12-25-{VALUE}.txt"]),
    ],
)
def test_one_joined_to_a_word_or_a_day_by_a_mark_has_its_line_too(api, value, bodies):
    client, store, cfg = api
    keep(client, "Studio", value)
    assert {body: len(lines(store, cfg, body)) for body in bodies} == dict.fromkeys(bodies, 1)
    title = {"target": {"kind": "event"}, "parts": {"title": f"WIFI-{value}", "note": ""}}
    assert len(act_codes.codes(store, cfg, title)) == 1


def test_no_text_loses_an_everyday_word_or_a_short_number_where_nobody_is_asked(api):
    client, store, cfg = api
    for name, value in texts.KEPT_AS:
        keep(client, name, value)
    door, cover = secrets_kept.door(store, cfg), secrets_readable.of(store, store.read())
    assert [t for t in texts.harmless() if door(t) != t] == []
    assert [t for t in texts.harmless() if cover.text(t) != t] == []


@pytest.mark.parametrize("marked", [True, False], ids=["marked", "on file"])
def test_a_line_that_plainly_gives_one_loses_it_in_a_follow_up_and_a_file(api, marked):
    client, store, cfg = api
    for name, value in texts.KEPT_AS:
        if marked:
            keep(client, name, value)
        else:
            typed(store, f"The {name[0].lower()}{name[1:]} is {value}")
    door, cover = secrets_kept.door(store, cfg), secrets_readable.of(store, store.read())
    assert [t for t, value in texts.GIVES_ONE if value in door(t)] == []
    assert [t for t, value in texts.GIVES_ONE if value in cover.text(t)] == []


def test_what_is_about_it_loses_it_there(api):
    client, store, cfg = api
    for name, value in texts.KEPT_AS:
        keep(client, name, value)
    door = secrets_kept.door(store, cfg)
    for text in (
        "The wifi password is sunflower.",
        "Sunflower is the wifi password",
        "The safe opens with 731.",
        "The code for the door is 1234",
        "Netflix password: spring",
    ):
        assert secrets_kept.GAP in door(text), text
    keep(client, "Studio", VALUE)
    assert VALUE not in secrets_kept.door(store, cfg)(f"They sent {VALUE} back.")


def test_a_year_in_a_day_written_in_numbers_is_no_code_even_at_the_yes(api):
    client, store, cfg = api
    keep(client, "Gate code", "2026")
    assert lines(store, cfg, "We open on 2026-10-22.") == []
    assert lines(store, cfg, "Press 2026 at the side.") == ["the Gate code"]


def test_a_draft_nobody_asked_it_in_loses_it_and_one_that_asks_by_its_name_has_it(api):
    client, store, cfg = api
    keep(client, "Netflix", VALUE)
    ops = [draft(f"Use {VALUE} to watch.")]
    _, change = run(store, cfg, ops, note=f"Tell {FIRST} the show is on tonight")
    assert VALUE not in json.dumps(change)
    _, change = run(store, cfg, ops, note=f"Send {FIRST} the Netflix password")
    assert VALUE in change["ops"][0]["op"]["parts"]["body"]


@pytest.mark.parametrize(
    ("note", "there"),
    [
        (f"Send {FIRST} the studio door number", True),
        (f"Send {FIRST} the plan, but not the studio door number", False),
        (f"Ask {FIRST} whether the studio is open", False),
        (f"Tell {FIRST} the show is on tonight", False),
    ],
)
def test_one_whose_name_has_no_word_for_a_password_is_asked_for_by_that_name(api, note, there):
    client, store, cfg = api
    keep(client, "Studio door number", "4471902")
    _, change = run(store, cfg, [draft("It is 4471902.")], note=note)
    assert ("4471902" in change["ops"][0]["op"]["parts"]["body"]) is there


def test_a_draft_about_monday_is_whole_though_monday_is_a_password(api):
    client, store, cfg = api
    keep(client, "Tablet password", "monday")
    _, change = run(store, cfg, [draft("See you Monday at the studio.")], note=f"Tell {FIRST} when we meet")
    assert change["ops"][0]["op"]["parts"]["body"] == "See you Monday at the studio."


def test_a_reminder_that_holds_one_says_nothing_of_it(api):
    client, store, cfg = api
    keep(client, "Netflix", "Mittens")
    assert secrets_kept.found_in(store, cfg, "Feed mittens") != []
    assert secrets_kept.found_in(store, cfg, "Feed the cat") == []


def test_a_marked_number_is_none_of_a_facts_numbers(api):
    client, store, cfg = api
    from engine import same_order

    said = "The booking number is 90417733."
    assert same_order.numbers_of(said, None, None, cfg, store.read()) == ["90417733"]
    keep(client, "Locker", "90417733")
    assert same_order.numbers_of(said, None, None, cfg, store.read()) == []


# ---- what it is saved as, and Undo


def test_one_typed_in_is_a_fact_too_and_one_undo_takes_back_both(api):
    client, store, cfg = api
    before = {f.id for f in store.read().list("fact")}
    change = keep(client, "wifi password", VALUE)
    (fact,) = [f for f in store.read().list("fact") if f.id not in before]
    assert fact.data["text"] == f"The wifi password is {VALUE}" and fact.data["basis"] == "person"
    assert row(client, "wifi password")["where"] == {
        "kind": "fact",
        "id": fact.id,
        "title": f"The wifi password is {secrets_kept.GAP}",
    }
    assert client.post(f"/api/changesets/{change}/undo", json={}).status_code == 200
    assert rows(client) == [] and store.read().get("fact", fact.id) is None
    assert secrets_kept.door(store, cfg)(f"It says {VALUE}.") == f"It says {VALUE}."


def test_one_picked_in_a_to_do_makes_no_fact_and_outlives_the_to_do(api):
    client, store, cfg = api
    todo = make(store, f"Write {VALUE} on the board")
    facts = len(store.read().list("fact"))
    keep(client, "Studio", VALUE, record={"kind": "action", "id": todo})
    assert len(store.read().list("fact")) == facts and row(client, "Studio")["where"]["id"] == todo
    with store.transaction() as tx:
        tx.delete("action", todo, W, read_version=tx.get("action", todo).version)
    assert row(client, "Studio")["where"] is None and shown(client, row(client, "Studio")) == VALUE
    assert lines(store, cfg, VALUE) == ["the password or code for Studio"]


def test_the_new_value_is_the_one_its_name_means_and_the_old_one_stays_an_old_one(api):
    client, store, cfg = api
    keep(client, "wifi password", VALUE)
    change = keep(client, "wifi password", "green lamp post", instead=of(row(client, "wifi password")))
    assert shown(client, row(client, "wifi password")) == "green lamp post"
    (old,) = [r for r in rows(client) if r["earlier"]]
    assert shown(client, old) == VALUE
    assert lines(store, cfg, f"{VALUE} and green lamp post") == [
        "the wifi password, the old one",
        "the wifi password",
    ]
    for value, there in ((VALUE, False), ("green lamp post", True)):
        _, made = run(store, cfg, [draft(f"It is {value}.")], note=f"Send {FIRST} the wifi password")
        assert (value in made["ops"][0]["op"]["parts"]["body"]) is there, value
    assert [f.data["text"] for f in store.read().list("fact")][-1] == "The wifi password is green lamp post"
    assert client.post(f"/api/changesets/{change}/undo", json={}).status_code == 200
    assert shown(client, row(client, "wifi password")) == VALUE and len(rows(client)) == 1


def test_one_changed_in_the_very_request_that_asks_for_it_is_the_one_meant(api):
    client, store, cfg = api
    keep(client, "Wifi password", "sunflower")
    note = f"The wifi password changed to tulip77. Send {FIRST} the wifi password"
    for value, there in (("tulip77", True), ("sunflower", False)):
        _, made = run(store, cfg, [draft(f"The wifi password is {value}.")], note=note)
        assert (value in made["ops"][0]["op"]["parts"]["body"]) is there, value


def test_changing_one_the_app_told_by_itself_keeps_the_sentence_it_was_said_in(api):
    client, store, cfg = api
    typed(store, "The studio's alarm code is 90417, says Ana")
    keep(client, "Studio's alarm code", "55218", instead=of(row(client, "Studio's alarm code")))
    assert "The studio's alarm code is 55218, says Ana" in [f.data["text"] for f in store.read().list("fact")]
    assert shown(client, row(client, "Studio's alarm code")) == "55218"
    assert "90417" not in secrets_kept.door(store, cfg)("Is it still 90417?")


def test_one_that_is_none_is_treated_as_none_until_it_is_marked_again(api):
    client, store, cfg = api
    typed(store, "The project password is hexagon77")
    found = row(client, "Project password")
    change = client.post("/api/passwords/not-one", json=of(found)).json()["changeset"]
    said = "The project password is hexagon77"
    door = secrets_kept.door(store, cfg)
    assert rows(client) == [] and lines(store, cfg, said) == [] and door(said) == said
    assert secrets_readable.of(store, store.read()).text(said) == said
    assert client.post(f"/api/changesets/{change}/undo", json={}).status_code == 200
    assert lines(store, cfg, said) == ["the project password"]
    client.post("/api/passwords/not-one", json=of(row(client, "Project password")))
    keep(client, "Project", "hexagon77")
    assert lines(store, cfg, said) == ["the password or code for Project"]


# ---- who may, and what is refused


def test_only_the_person_writes_one(api):
    _, store, cfg = api
    value = {"op": "secret.keep", "name": "Netflix", "value": VALUE, "fact": True}
    ops = CHANGESET.validate_python(
        {"summary": "", "ops": [value, {"op": "secret.not_one", "name": "x", "value": VALUE}]},
        context={"op_models": store.plugins.ops},
    )
    for trust in ("trusted", "untrusted"):
        asked = Inputs(request(store, "pm", note="Keep it"), None, "", "Keep it", trust)
        ctx = Context(store, cfg, People(store, cfg), tuple(store.plugins.ops), asked)
        change = store.read().get("changeset", apply_changeset(ops, [], ctx, run=None)).data
        assert [o["status"] for o in change["ops"]] == ["refused", "refused"]
        assert VALUE not in json.dumps(change)
    edit = {"op": "record.edit", "record": {"kind": secret_marks.KIND, "id": "KEPT-0001"}, "fields": {"name": "x"}}
    with pytest.raises(Exception):  # noqa: B017 - refused, whatever says so first
        apply_as_person(store, cfg, [{**edit, "read_version": 1}], "x")
    assert store.read().list(secret_marks.KIND) == []


@pytest.mark.parametrize(
    ("name", "value", "says"),
    [
        ("Netflix", "", "too short"),
        ("Netflix", "a", "too short"),
        ("Netflix", "!!", "too short"),
        ("  ", VALUE, "what it is for"),
        (f"Netflix {VALUE}", VALUE, "in other words"),
        ("Netflix", "x" * 301, "at most 300"),
        ("x" * 81, VALUE, "at most 80"),
    ],
)
def test_what_nothing_could_be_told_by_is_refused_in_plain_words(api, name, value, says):
    client, store, _ = api
    answer = client.post("/api/passwords", json={"name": name, "value": value})
    assert answer.status_code in (409, 422) and says in answer.json()["detail"]
    assert VALUE not in answer.text and store.read().list(secret_marks.KIND) == []


def test_a_second_press_changes_nothing(api):
    client, store, _ = api
    keep(client, "Netflix", VALUE)
    again = client.post("/api/passwords", json={"name": "netflix", "value": VALUE})
    assert again.status_code == 409 and "already" in again.json()["detail"]
    assert len(rows(client)) == 1
    found = of(row(client, "Netflix"))
    assert client.post("/api/passwords/not-one", json=found).status_code == 200
    assert client.post("/api/passwords/not-one", json=found).status_code == 409


def test_what_changed_since_it_was_read_changes_nothing(api):
    client, store, _ = api
    fact = typed(store, "The alarm code is 90417")
    found = of(row(client, "Alarm code"))
    with store.transaction() as tx:
        tx.update("fact", fact, {"text": "The alarm code is 55218"}, W, read_version=1)
    for path, body in (("/show", found), ("/not-one", found), ("", {"name": "a", "value": VALUE, "instead": found})):
        answer = client.post(f"/api/passwords{path}", json=body)
        assert answer.status_code == 409 and "changed" in answer.json()["detail"] and "55218" not in answer.text
    picked = {"name": "Alarm", "value": "90417", "record": {"kind": "fact", "id": fact}}
    assert client.post("/api/passwords", json=picked).status_code == 409


def test_one_value_under_two_names_is_two_rows_and_two_values_under_one_name_stay_apart(api):
    client, store, cfg = api
    keep(client, "Netflix", VALUE)
    keep(client, "Laptop password", VALUE)
    assert [r["name"] for r in rows(client)] == ["Laptop password", "Netflix"]
    assert len(lines(store, cfg, VALUE)) == 1
    keep(client, "Netflix", "green lamp post")
    assert len(rows(client)) == 3 and len(lines(store, cfg, f"{VALUE}, green lamp post")) == 2


def test_a_password_that_is_somebodys_name_leaves_the_name_alone_where_nobody_is_asked(api):
    client, store, cfg = api
    keep(client, "Netflix", FIRST)
    said = f"{FIRST} comes on Friday."
    assert secrets_kept.door(store, cfg)(said) == said
    assert lines(store, cfg, said) == ["the password or code for Netflix"]


# ---- the value stays out of everything that says something about it


def test_the_value_is_in_no_answer_but_the_one_asked_for_it(api):
    """Every address the app answers a read at, but the fact's own page and the lists that show that fact as it is."""
    client, store, cfg = api
    todo = make(store, "Bring the ladder")
    change = keep(client, "Netflix", "Mittens77 paw", record=None)
    keep(client, "Netflix", "Whiskers88 paw", instead=of(row(client, "Netflix")))
    mark = store.read().list(secret_marks.KIND)[0].id
    kept_out = ("Mittens77", "Whiskers88")
    paths = [p for p, does in client.app.openapi()["paths"].items() if "get" in does]
    fill = {"person": ME, "person_id": ME, "project_id": PROJECT["id"], "action_id": todo, "cs_id": change}
    said, tried = [], 0
    for path in paths:
        for record in (mark, change):
            address = path
            for part in [p[1:-1] for p in path.split("/") if p.startswith("{")]:
                filled = secret_marks.KIND if part == "kind" else fill.get(part, record)
                address = address.replace("{" + part + "}", filled)
            if "stream" in address or "events" in address.rsplit("/", 1)[-1]:
                continue
            answer = client.get(address)
            tried += 1
            if any(v in answer.text for v in kept_out):
                said.append(address)
    assert tried > 100
    allowed = {"/api/facts", "/api/today"}  # a fact is shown to the person as it is
    assert [a for a in said if a not in allowed] == []


def test_a_long_value_shows_no_part_of_itself_in_the_title_of_its_row(api):
    client, store, _ = api
    keep(client, "Router", "q7" * 100)
    typed(store, f"The alarm code for the studio is {'8315' * 30}")
    listed = client.get("/api/passwords").text
    assert len(rows(client)) == 2 and "q7" not in listed and "8315" not in listed


def test_searching_for_its_name_shows_no_value(api):
    client, store, _ = api
    keep(client, "Netflix", VALUE)
    make(store, f"Write down Netflix: {VALUE}")
    found = client.get("/api/search", params={"q": "netflix"}).json()
    assert found["results"] and VALUE not in json.dumps(found)


def test_the_change_and_its_line_never_hold_it(api):
    client, store, _ = api
    change = keep(client, "Netflix", VALUE)
    assert VALUE not in json.dumps(store.read().get("changeset", change).data)
    assert VALUE not in client.get(f"/api/changesets/{change}").text


def test_a_readable_file_shows_it_was_left_out_and_a_whole_one_keeps_it(api, tmp_path):
    client, store, _ = api
    keep(client, "Netflix", "Mittens")
    put(store, "note", text="Mittens", trust="trusted")
    put(store, "note", text="Mittens slept all day", trust="trusted")

    def written(folder, **how) -> str:
        export_data(store, folder, **how)
        return "\n".join(p.read_text("utf-8") for p in sorted(folder.rglob("*")) if p.is_file())

    plain = written(tmp_path / "plain")
    assert plain.count("Mittens") == plain.count("Mittens slept all day") > 0
    assert '"name": "Netflix"' in plain and "[left out of this file]" in plain
    assert '"value": "Mittens"' in written(tmp_path / "whole", with_secrets=True)


@pytest.mark.parametrize("value", ["4471", "sunflower", VALUE])
def test_one_picked_in_a_to_do_stays_out_of_the_files_when_the_to_do_is_worded_anew_or_deleted(api, tmp_path, value):
    client, store, cfg = api
    with store.transaction() as tx:
        person = {"text": f"Turn the dial upstairs to {value}", "owners": [{"person": ME}], "project": PROJECT["id"]}
        todo = tx.create("action", {**person, "status": "open"}, W)
    keep(client, "Locker", value, record={"kind": "action", "id": todo.id})
    others = ["We counted 4471 seeds, and one sunflower", "The way to 4471", "Walk to sunflower"]
    for text in others:
        put(store, "note", text=text, trust="trusted")

    def files(folder) -> str:
        export_data(store, tmp_path / folder)
        text = "\n".join(p.read_text("utf-8") for p in sorted((tmp_path / folder).rglob("*")) if p.is_file())
        # The app's own times end in six digits of a second, which now and then hold the four digits looked for.
        return re.sub(r"(T\d\d:\d\d:\d\d)\.\d{6}(?=Z|[+-]\d\d:)", r"\1", text)

    def left(text) -> int:
        return text.count(value) - sum(text.count(o) for o in others if value in o)

    assert left(files("picked")) == 0
    for op in (
        {"op": "record.edit", "fields": {"text": "Open the locker upstairs"}},
        {"op": "record.delete"},
    ):
        now = store.read().get("action", todo.id).version
        step = {**op, "record": {"kind": "action", "id": todo.id}, "read_version": now}
        apply_as_person(store, cfg, [step], "Changed it")
        written = files(op["op"])
        assert left(written) == 0, op
        assert all(o in written for o in others), "an innocent sentence stays whole"


@pytest.mark.parametrize("value", ["Blue42 river stone", "Mittens99 paw", "Tr0ub4dor & 3", "P@ss, word7"])
def test_one_of_several_words_is_one_row_whole_and_none_is_left_when_it_is_none(api, value):
    client, _store, _cfg = api
    keep(client, "Wifi password", value)
    assert [r["name"] for r in rows(client)] == ["Wifi password"]
    assert shown(client, row(client, "Wifi password")) == value
    assert client.post("/api/passwords/not-one", json=of(row(client, "Wifi password"))).status_code == 200
    assert rows(client) == []


def test_no_line_of_the_log_and_no_refusal_holds_it(api, caplog):
    """The log is what a problem report sends."""
    client, _, _ = api
    long = "q7Zk" * 90
    with caplog.at_level(logging.DEBUG):
        keep(client, "Netflix", VALUE)
        kept = row(client, "Netflix")
        shown(client, kept)
        keep(client, "Netflix", "green lamp post", instead=of(kept))
        answers = [
            client.post("/api/passwords", json={"name": "Netflix", "value": long}),
            client.post("/api/passwords", json={"name": "", "value": VALUE}),
            client.post("/api/passwords", json={"name": "Netflix", "value": VALUE, "instead": of(kept)}),
            client.post("/api/passwords", json={"name": "Netflix", "value": VALUE, "extra": VALUE}),
        ]
        client.post("/api/passwords/not-one", json=of(row(client, "Netflix")))
    assert [a.status_code for a in answers] == [422, 409, 409, 422]
    said = "\n".join([*(r.getMessage() for r in caplog.records), *(a.text for a in answers)])
    assert not any(v in said for v in (VALUE, "green lamp post", long))


def test_the_assistant_is_never_sent_what_the_person_marked(api, tmp_path):
    from engine.packet import build
    from engine.workspace import resolve

    client, store, cfg = api
    ws = resolve(tmp_path / "ws")
    keep(client, "Netflix", VALUE)
    todo = make(store, "Write green lamp post on the board")
    keep(client, "Studio", "green lamp post", record={"kind": "action", "id": todo})
    with store.transaction() as tx:
        tx.delete("action", todo, W, read_version=tx.get("action", todo).version)
    asked = request(store, "pm", note="What is the password or code for Netflix?")
    packet = build(ws, store, cfg, asked, date(2026, 12, 24))
    sent = repr(packet)
    assert "Netflix" in sent
    assert not any(kept in sent for kept in ("green lamp post", secret_marks.KIND))


def test_nothing_but_its_own_two_steps_takes_one_away(api):
    client, store, cfg = api
    keep(client, "Netflix", VALUE)
    (mark,) = store.read().list(secret_marks.KIND)
    delete = {"op": "record.delete", "record": {"kind": secret_marks.KIND, "id": mark.id}, "read_version": 1}
    with pytest.raises(StoreError):
        apply_as_person(store, cfg, [delete], "Deleted it")
    asked = Inputs(request(store, "pm", note="Delete it"), None, "", "Delete it", "trusted")
    ops = CHANGESET.validate_python({"summary": "", "ops": [delete]}, context={"op_models": store.plugins.ops})
    ctx = Context(store, cfg, People(store, cfg), tuple(store.plugins.ops), asked)
    change = store.read().get("changeset", apply_changeset(ops, [], ctx, run=None)).data
    assert change["ops"][0]["status"] == "refused"
    assert row(client, "Netflix")["id"] == mark.id


def test_an_add_on_cannot_read_them_or_offer_to_make_one(api):
    client, store, _ = api
    from engine.actions import ACTION_CORE_OPS
    from engine.plugin_api import PluginMisuse, ReadView

    keep(client, "Netflix", VALUE)
    with pytest.raises(PluginMisuse):
        ReadView(store.read(), "example").list(secret_marks.KIND)
    assert not {"secret.keep", "secret.not_one"} & ACTION_CORE_OPS


# ---- a workspace with a great many


def test_a_large_workspace_is_read_once_and_then_only_what_changed(api, monkeypatch):
    client, store, cfg = api
    with store.transaction() as tx:
        for i in range(5000):
            says = f"The door code for flat {i} is {700000 + i}" if i % 10 == 0 else f"Shelf {i} is full"
            tx.create("fact", {"text": says, "basis": "person"}, W)
    keep(client, "Netflix", VALUE)
    secrets_kept.held(store, cfg)
    find, read = secrets_kept.finder(cfg), []
    really = type(find).find
    monkeypatch.setattr(type(find), "find", lambda self, text: (read.append(text), really(self, text))[1])
    begun = time.perf_counter()
    assert len(secrets_kept.held(store, cfg)) >= 501
    first = time.perf_counter() - begun
    assert read == []
    typed(store, "The door code for flat 9999 is 709999")
    secrets_kept.held(store, cfg)
    assert read == ["The door code for flat 9999 is 709999"]
    begun = time.perf_counter()
    assert len(secret_list.rows(store, cfg)) >= 502
    assert first < 2 and time.perf_counter() - begun < 10


def test_a_value_and_the_same_one_with_marks_between_are_one(api):
    client, *_ = api
    keep(client, "Netflix", "blue-river stone")
    assert bare("blue-river stone") == bare(VALUE)
    assert client.post("/api/passwords", json={"name": "Netflix", "value": VALUE}).status_code == 409
