"""A part the person points at is read from what is saved, or named as not read (design 6.25). Links and file names come
from the person's own words only; a saved input outside what the request may read is treated exactly as one never saved.
The AI is the stub; names, sides and ids come from the fixtures, and every address is on `example.com`."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient

from engine import intake, pointed_parts, provenance, sides
from engine import packet as packets
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.config.schema import Price
from engine.connectors import ItemFile, MessageDetails, SourceItem
from engine.dispatcher import process
from engine.extract import fixtures
from engine.extract.attached import with_files_read
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_A, fixture_records, without_first_go
from tests.test_submission import sheet

NOW = datetime(2026, 10, 20, 12, 0, tzinfo=UTC)
TODAY = date(2026, 10, 20)
PEOPLE = fixture_records(DEMO_A, "person")
SENDER_ONE, SENDER_TWO = PEOPLE[0], PEOPLE[1]
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
_WRITER = WriteContext(actor="watcher", trust="untrusted", op="test.saved")
NAME = "report.docx"
SITE = "https://" + "example.com"
LINK = f"{SITE}/pages/plan"


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_A, git=False)
    without_first_go(ws.config_dir)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    view = store.read()
    here, there = sides.side_ids(view, cfg)[:2]
    yield ws, cfg, store, here, there
    store.close()
    set_responder(None)


@pytest.fixture
def app(tmp_path):
    from api.app import create_app

    ws = init_workspace(tmp_path / "ws", template=DEMO_A, git=False)
    without_first_go(ws.config_dir)
    cfg = ws.config(env={}, flags={"server.base_path": "/"})
    application = create_app(ws, cfg, "t", start_worker=False)
    store = application.state.store
    here, there = sides.side_ids(store.read(), cfg)[:2]
    yield TestClient(application, headers={"Authorization": "Bearer t"}), ws, cfg, store, here, there
    set_responder(None)


def saved_mail(
    env,
    *,
    sender: dict | None = SENDER_ONE,
    attachments: dict[str, str] | None = None,
    project: str | None = None,
    received: str = "2026-10-01T09:00:00+00:00",
    body: str = "A fictional message body.",
    url: str | None = None,
) -> str:
    """A mail the app saved, with the file kept as a file record, and the source it was handed in as. Each attachment
    is a file with its own words. Returns the source's id."""
    ws, cfg, store = env[0], env[1], env[2]
    files = tuple(ItemFile(name, DOCX, fixtures.document(body=words)) for name, words in (attachments or {}).items())
    item = SourceItem(
        f"mail-{received}-{sender['id'] if sender else 'none'}-{len(store.read().list('source'))}",
        "A fictional message",
        body,
        message=MessageDetails(sender=sender["full_name"] if sender else None, received=received),
        files=files,
    )
    item = with_files_read(ws, store, cfg, item, "mailbox", keep_at_level="internal")
    return save_source(env, item.text, kind="watched:mailbox", project=project, received=received, url=url)


def save_source(
    env, text: str, *, kind="watched:mailbox", project=None, received="2026-10-01T09:00:00+00:00", url=None
):
    import hashlib

    ws, store = env[0], env[2]
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    ws.sources_dir.mkdir(parents=True, exist_ok=True)
    (ws.sources_dir / f"{digest}.txt").write_text(text, encoding="utf-8")
    with store.transaction() as tx:
        return tx.create(
            "source",
            {
                "received_at": received,
                "kind": kind,
                "title": text.splitlines()[0][:60] if text else "Saved",
                "content_hash": digest,
                "trust": "untrusted",
                "projects": [project] if project else [],
                "sensitivity": "internal",
                **({"url": url} if url else {}),
            },
            _WRITER,
        ).id


def ask(env, question: str, *, side: str | None = None, **more) -> str:
    store = env[2]
    with store.transaction() as tx:
        return tx.create(
            "request",
            {
                "task": "ask",
                "note": question,
                "origin": "pm",
                "state": "queued",
                "waiting": "With the assistant, starting now",
                "created_at": NOW.isoformat(),
                **({"side": side} if side else {}),
                **more,
            },
            WriteContext("pm", "trusted", "ui"),
        ).id


def packet_of(env, request: str):
    ws, cfg, store = env[0], env[1], env[2]
    return packets.build(ws, store, cfg, request, TODAY)


def files_named(store, name: str) -> list:
    return [f for f in store.read().list("file") if f.data["name"] == name]


def project_on(env, side: str) -> str:
    """A project on the side (the side's own top project)."""
    return side


# ---- reading what is saved ----


def test_a_pointed_at_saved_attachment_is_read_and_enters_the_packet_as_outside_evidence_with_its_source(env):
    _, _, store, here, _ = env
    source = saved_mail(env, attachments={NAME: "Words only the attachment holds."}, project=here)
    request = ask(env, f"What does {NAME} say?", side=here)
    packet = packet_of(env, request)
    text = packet.task.request
    assert "Words only the attachment holds." in text
    block = text[text.index("<untrusted source=") :]
    assert f'source="{source}"' in block and 'kind="watched:mailbox"' in block and "received=" in block
    assert f'file="{NAME}"' in block
    # after the stable part, before the question
    assert "Words only the attachment holds." not in packet.task.stable
    assert text.index("Words only the attachment holds.") < text.index("<question>")
    found = pointed_parts.resolve(
        env[0], store, env[1], store.read().get("request", request).data, f"What does {NAME} say?"
    )
    assert [(r.source, r.name) for r in found.read] == [(source, NAME)] and not found.unread
    assert packet.pointed is not None and packet.pointed.texts()[0][0] == source


def test_a_saved_link_is_read_from_the_newest_copy_of_the_same_address(env):
    _, _, _, here, _ = env
    save_source(
        env,
        "Old words of the page.",
        kind="watched:folder",
        project=here,
        url=LINK,
        received="2026-09-01T00:00:00+00:00",
    )
    newest = save_source(
        env,
        "New words of the page.",
        kind="watched:folder",
        project=here,
        url=LINK.replace(SITE, "HTTPS://" + "EXAMPLE.com") + "/",
        received="2026-10-02T00:00:00+00:00",
    )
    request = ask(env, f"Summarize {LINK.replace('example.com', 'EXAMPLE.com')}#top please", side=here)
    text = packet_of(env, request).task.request
    assert "New words of the page." in text and "Old words of the page." not in text
    assert f'source="{newest}"' in text


def test_the_number_of_parts_read_stays_within_the_setting(env):
    _, cfg, store, here, _ = env
    cfg.steward.conversation.pointed_parts = 2
    for n in range(4):
        save_source(env, f"Words of page {n}.", kind="watched:folder", project=here, url=f"{SITE}/p/{n}")
    words = "Read " + " and ".join(f"{SITE}/p/{n}" for n in range(4))
    request = ask(env, words, side=here)
    found = pointed_parts.resolve(env[0], store, cfg, store.read().get("request", request).data, words)
    assert len(found.read) == 2
    assert [(u.words, u.reason, u.limit) for u in found.unread] == [
        (f"{SITE}/p/2", "limit", 2),
        (f"{SITE}/p/3", "limit", 2),
    ]
    text = packet_of(env, request).task.request
    assert "Words of page 0." in text and "Words of page 1." in text and "Words of page 2." not in text
    assert "more than the limit of 2 parts" in text


def test_a_part_on_another_side_is_not_read_for_a_request_bound_to_this_side(env):
    _, _, store, here, there = env
    save_source(env, "Words that belong to the other side.", kind="watched:folder", project=there, url=LINK)
    request = ask(env, f"What does {LINK} say?", side=here)
    packet = packet_of(env, request)
    assert "Words that belong to the other side." not in packet.task.request + packet.task.stable
    found = pointed_parts.resolve(env[0], store, env[1], store.read().get("request", request).data, f"{LINK}")
    assert not found.read and [u.reason for u in found.unread] == ["unreadable"]
    # the same words, asked on the side the page belongs to, are read
    other = ask(env, f"What does {LINK} say?", side=there)
    assert "Words that belong to the other side." in packet_of(env, other).task.request


def test_a_link_inside_pasted_text_is_not_followed(env):
    ws, cfg, store, here, _ = env
    save_source(env, "Words of a saved page.", kind="watched:folder", project=here, url=LINK)
    handed = intake.hand_in(
        ws, store, note="Please file this.", pasted=f"A pasted message that points at {LINK} and {NAME}.", cfg=cfg
    )
    request = store.read().get("request", handed.request)
    assert not handed.pointed and request.data.get("pointed") is None
    packet = packet_of(env, handed.request)
    assert "Words of a saved page." not in packet.task.request


def test_a_note_that_points_at_a_link_reads_it_in_a_hand_in_and_records_it(env):
    ws, cfg, store, here, _ = env
    source = save_source(env, "Words of a saved page.", kind="watched:folder", project=here, url=LINK)
    handed = intake.hand_in(
        ws, store, note=f"Please look at {LINK}", pasted="Some pasted words.", cfg=cfg, project=here
    )
    assert handed.pointed == {"read": [{"source": source}], "unread": []}
    assert store.read().get("request", handed.request).data["pointed"] == handed.pointed
    assert "Words of a saved page." in packet_of(env, handed.request).task.request


def test_a_note_that_points_at_an_outside_input_marks_its_run_untrusted(env):
    ws, cfg, store, here, _ = env
    save_source(env, "Words of a saved page.", kind="watched:folder", project=here, url=LINK)
    handed = intake.hand_in(ws, store, note=f"Please look at {LINK}", cfg=cfg, project=here)
    packet = packet_of(env, handed.request)
    assert "Words of a saved page." in packet.task.request
    assert packet.untrusted_material
    plain = intake.hand_in(ws, store, note="Please look at nothing in particular", cfg=cfg, project=here)
    assert not packet_of(env, plain.request).untrusted_material


# ---- what could not be read ----


def test_an_unreadable_part_is_named_in_the_receipt_and_the_gap_stays_explicit(app):
    client, ws, cfg, store, here, _ = app
    gone = f"{SITE}/pages/never-saved"
    receipt = client.post("/api/handin", json={"note": f"Read {gone} and judge it", "pasted": "Some words."}).json()
    assert receipt["pointed"]["read"] == []
    assert receipt["pointed"]["unread"] == [{"words": gone, "reason": "unreadable", "limit": None, "choices": []}]
    kept = store.read().get("request", receipt["request"]).data["pointed"]
    assert kept["unread"][0]["words"] == gone
    # the packet says plainly what it could not read, so no judgment rests on it
    text = packet_of((ws, cfg, store, here, None), receipt["request"]).task.request
    assert gone in text and "could not be read" in text and "couldn't be read here" in text
    # and an ask names it the same way
    asked = client.post("/api/ask", json={"question": f"What is in {gone}?"}).json()["id"]
    shown = next(a for a in client.get("/api/asks").json() if a["id"] == asked)
    assert shown["pointed"]["unread"][0]["words"] == gone and shown["pointed"]["unread"][0]["reason"] == "unreadable"


def test_a_reference_to_a_protected_source_gets_the_same_reason_as_one_never_saved(env):
    ws, cfg, store, here, there = env
    elsewhere = f"{SITE}/pages/other-side"
    forgotten = f"{SITE}/pages/forgotten"
    never = f"{SITE}/pages/never"
    save_source(env, "Words of another side.", kind="watched:folder", project=there, url=elsewhere)
    removed = save_source(env, "Words that were forgotten.", kind="watched:folder", project=here, url=forgotten)
    (ws.sources_dir / f"{store.read().get('source', removed).data['content_hash']}.txt").unlink()
    words = f"Read {elsewhere} and {forgotten} and {never}"
    request = ask(env, words, side=here)
    found = pointed_parts.resolve(ws, store, cfg, store.read().get("request", request).data, words)
    assert [(u.reason, u.limit, u.choices) for u in found.unread] == [("unreadable", None, ())] * 3
    kept = found.as_record()["unread"]
    assert [sorted(k) for k in kept] == [["reason", "words"]] * 3 and {k["reason"] for k in kept} == {"unreadable"}
    text = packet_of(env, request).task.request
    assert "Words of another side." not in text and "Words that were forgotten." not in text


def test_a_file_name_that_matches_nothing_is_not_a_reference(env):
    ws, cfg, store, here, _ = env
    request = ask(env, "What did notes.txt and example.com say?", side=here)
    found = pointed_parts.resolve(ws, store, cfg, store.read().get("request", request).data, "What did notes.txt say?")
    assert not found.any


# ---- names as people write them ----


def read_for(env, words: str, side: str | None = None, **more):
    ws, cfg, store = env[0], env[1], env[2]
    return pointed_parts.resolve(
        ws, store, cfg, store.read().get("request", ask(env, words, side=side, **more)).data, words
    )


@pytest.mark.parametrize(
    ("name", "words"),
    [
        ("Room plan final.docx", "What does Room plan final.docx say about the doors?"),
        ("Room plan final.docx", "what does room  plan FINAL.docx say?"),
        ("Room plan final.docx", "Compare (Room plan final.docx), please."),
        ("Room plan (2).docx", "Read \u201cRoom plan (2).docx\u201d."),
        ("Wren\u2019s list, v2.docx", "Is it in Wren's list, v2.docx?"),
        ("Etage\u0301 plan.docx", "Read Etag\u00e9 plan.docx"),
        ("5. plan.docx", "What is in 5. plan.docx"),
        ("Stra\u00dfenplan.docx", "What does Stra\u00dfenplan.docx say?"),
        ("Stra\u00dfenplan.docx", "What does STRASSENPLAN.docx say?"),
        ("Strassenplan.docx", "Read (Stra\u00dfenplan.docx), gro\u00df or not."),
        ("\u0130stanbul plan.docx", "Is it in \u0130stanbul  plan.docx?"),
        ("O\ufb03ce plan.docx", "Is it in O\ufb03ce plan.docx?"),
    ],
)
def test_a_file_name_is_found_as_the_person_writes_it(env, name, words):
    here = env[3]
    mine = saved_mail(env, attachments={name: "The doors open at nine."}, project=here)
    found = read_for(env, words, here)
    assert [r.source for r in found.read] == [mine] and not found.unread
    assert "The doors open at nine." in found.read[0].text


def test_two_names_with_letters_that_fold_to_two_are_each_read_and_shown_as_they_were_typed(env):
    here = env[3]
    street = saved_mail(env, attachments={"Stra\u00dfenplan.docx": "The street is closed."}, project=here)
    size = saved_mail(env, attachments={"Gr\u00f6\u00dfe.docx": "Two by three."}, project=here)
    words = "Is die Gro\u00dfe Gasse in Stra\u00dfenplan.docx or in Gr\u00f6\u00dfe.docx, not Ma\u00dfe.docx?"
    assert [r.source for r in read_for(env, words, here).read] == [street, size]
    found = pointed_parts._names_in(words, ["Stra\u00dfenplan.docx", "Gr\u00f6\u00dfe.docx"])
    assert sorted(found) == [(words.index(n), n) for n in ("Stra\u00dfenplan.docx", "Gr\u00f6\u00dfe.docx")]


def test_the_longest_name_is_the_one_meant_and_the_shorter_inside_it_is_not_read_too(env):
    here = env[3]
    saved_mail(env, attachments={"plan.docx": "The short one."}, project=here)
    saved_mail(env, attachments={"Room plan.docx": "The long one."}, project=here, received="2026-10-02T09:00:00+00:00")
    (long,) = read_for(env, "What does Room plan.docx say?", here).read
    assert "The long one." in long.text
    first, second = read_for(env, "Compare plan.docx with Room plan.docx", here).read
    assert "The short one." in first.text and "The long one." in second.text
    for apart in ("See old-plan.docx", "See plan.docx.bak", "See notes/plan.docx", "See plan.docxx"):
        assert not read_for(env, apart, here).any


def test_a_document_handed_in_is_read_by_its_name(app):
    """It has no file record of its own: its words are in the saved item the hand-in made."""
    client, ws, cfg, store, here, there = app
    env = (ws, cfg, store, here, there)
    name = "Room plan final.docx"
    given = sheet([(name, DOCX, fixtures.document(body="The doors open at nine."))], project=here)
    source = client.post("/api/handin/sheet", content=given).json()["source"]
    assert files_named(store, name) == []
    found = read_for(env, f"When do the doors open in {name}?", here)
    assert [(r.source, r.name) for r in found.read] == [(source, name)] and "open at nine" in found.read[0].text
    # From the other side it is as if it had never been handed in.
    assert not read_for(env, f"When do the doors open in {name}?", there).any


def test_the_same_document_twice_is_one_and_two_that_differ_are_asked_about_and_picked(app):
    client, ws, cfg, store, here, there = app
    env = (ws, cfg, store, here, there)

    def handed(words: str, day: str) -> str:
        text = f"Attached file: {NAME}\n{words}\nEnd of attached file: {NAME}"
        return save_source(env, text, kind="pasted", project=here, received=f"2026-10-{day}T09:00:00+00:00")

    handed("Nine doors.", "01")
    newest = handed("Nine doors.", "02")
    assert [r.source for r in read_for(env, f"Read {NAME}", here).read] == [newest]
    other = handed("Ten doors.", "03")
    asked = client.post("/api/ask", json={"question": f"Read {NAME}", "side": here}).json()["id"]
    (gap,) = next(a for a in client.get("/api/asks").json() if a["id"] == asked)["pointed"]["unread"]
    assert gap["reason"] == "ambiguous" and [c["file"] for c in gap["choices"]] == [other, newest]
    assert [c["received"] for c in gap["choices"]] == ["2026-10-03", "2026-10-02"]
    pick = {"question": f"Read {NAME}", "again": asked, "picked": [{"words": gap["words"], "file": newest}]}
    again = client.post("/api/ask", json=pick).json()["id"]
    text = packet_of(env, again).task.request
    assert "Nine doors." in text and "Ten doors." not in text


def test_a_named_file_that_could_not_be_read_is_said_so(env):
    here, there = env[3], env[4]
    line = "Attached file: Room plan.docx (not read: it is protected by a password)"
    save_source(env, f"See the plan.\n\n{line}", project=here)
    found = read_for(env, "What is in Room plan.docx?", here)
    assert not found.read and [(u.words, u.reason) for u in found.unread] == [("Room plan.docx", "unreadable")]
    # Work on another side is told nothing: that would confirm the file is there.
    assert not read_for(env, "What is in Room plan.docx?", there).any


def test_a_name_means_the_file_handed_in_with_the_words_not_an_earlier_one(app):
    client, ws, cfg, store, here, there = app
    name = "Room plan.docx"
    for words in ("The first plan.", "The second plan."):
        given = sheet([(name, DOCX, fixtures.document(body=words))], project=here, note=f"Read {name}")
        done = client.post("/api/handin/sheet", content=given).json()
        assert done["pointed"] is None
        text = packet_of((ws, cfg, store, here, there), done["request"]).task.request
        assert words in text and ("The first plan." in text) == (words == "The first plan.")


def test_a_document_handed_in_for_a_project_is_on_its_side_also_one_from_before(env):
    """An earlier version kept the project on the request alone, so the document counted as on no side."""
    ws, cfg, store, here, _ = env
    source = intake.hand_in(ws, store, pasted="Nine doors.", project=here, cfg=cfg).source
    assert provenance.sides_of_source(store.read(), cfg, source) == {here}
    with store.transaction() as tx:
        tx.update("source", source, {"projects": []}, _WRITER, read_version=tx.get("source", source).version)
    assert provenance.sides_of_source(store.read(), cfg, source) is None
    assert intake.place_stored(store) == 1 and intake.place_stored(store) == 0
    assert provenance.sides_of_source(store.read(), cfg, source) == {here}


# ---- the same name twice ----


def two_mails(env, here):
    first = saved_mail(env, sender=SENDER_ONE, attachments={NAME: "Contents of the first file."}, project=here)
    second = saved_mail(
        env,
        sender=SENDER_TWO,
        attachments={NAME: "Contents of the second file."},
        project=here,
        received="2026-10-05T09:00:00+00:00",
    )
    return first, second


def test_two_permitted_attachments_with_the_same_name_ask_which_one_and_read_neither(env):
    ws, cfg, store, here, _ = env
    first, second = two_mails(env, here)
    ids = {f.data["from_person"]: f.id for f in files_named(store, NAME)}
    assert len(ids) == 2
    words = f"What does {NAME} say?"
    request = ask(env, words, side=here)
    found = pointed_parts.resolve(ws, store, cfg, store.read().get("request", request).data, words)
    assert not found.read
    (gap,) = found.unread
    assert gap.reason == "ambiguous" and {f for f, _ in gap.choices} == set(ids.values())
    assert {s for _, s in gap.choices} == {first, second}
    packet = packet_of(env, request)
    shown = packet.task.request + packet.task.stable
    assert "Contents of the first file." not in shown and "Contents of the second file." not in shown
    assert "more than one file has this name" in shown
    # the screen's description offers both by sender and received date
    view = pointed_parts.describe(store, cfg, {"pointed": found.as_record(), "side": here})
    offered = {(c["file"], c["sender"], c["received"]) for c in view["unread"][0]["choices"]}
    assert offered == {
        (ids[SENDER_ONE["id"]], SENDER_ONE["full_name"], "2026-10-01"),
        (ids[SENDER_TWO["id"]], SENDER_TWO["full_name"], "2026-10-05"),
    }
    # when the request is about one of the two mails, only that one is read and cited
    about = ask(env, words, side=here, about={"kind": "source", "id": second})
    chosen = packet_of(env, about)
    read_words = " ".join(words for _, words in chosen.pointed.texts())
    assert "Contents of the second file." in read_words and "Contents of the first file." not in read_words
    assert [r.source for r in chosen.pointed.read] == [second]
    # or when the words name its sender
    by_sender = f"What does {NAME} from {SENDER_ONE['full_name']} say?"
    named = pointed_parts.resolve(
        ws, store, cfg, store.read().get("request", ask(env, by_sender, side=here)).data, by_sender
    )
    assert [r.source for r in named.read] == [first] and not named.unread


def test_a_same_named_file_outside_the_permitted_context_is_never_counted_or_named(env):
    ws, cfg, store, here, there = env
    mine = saved_mail(env, sender=SENDER_ONE, attachments={NAME: "Contents of the permitted file."}, project=here)
    saved_mail(
        env,
        sender=SENDER_TWO,
        attachments={NAME: "Contents of the protected file."},
        project=there,
        received="2026-10-05T09:00:00+00:00",
    )
    words = f"What does {NAME} say?"
    request = ask(env, words, side=here)
    found = pointed_parts.resolve(ws, store, cfg, store.read().get("request", request).data, words)
    assert [r.source for r in found.read] == [mine] and not found.unread
    packet = packet_of(env, request)
    assert "Contents of the protected file." not in packet.task.request + packet.task.stable
    assert SENDER_TWO["full_name"] not in json.dumps(found.as_record())
    assert "Contents of the protected file." not in json.dumps(
        pointed_parts.describe(store, cfg, {"pointed": found.as_record()})
    )


def pick_for(store, first_words: str, sender: dict) -> str:
    return next(f.id for f in files_named(store, NAME) if f.data["from_person"] == sender["id"])


def test_picking_one_of_two_same_named_files_reads_and_cites_only_the_picked_one_by_its_id(app):
    client, ws, cfg, store, here, _ = app
    env = (ws, cfg, store, here, None)
    first, second = two_mails(env, here)
    words = f"What does {NAME} say?"
    original = client.post("/api/ask", json={"question": words, "side": here}).json()["id"]
    gap = next(a for a in client.get("/api/asks").json() if a["id"] == original)["pointed"]["unread"][0]
    assert gap["reason"] == "ambiguous" and len(gap["choices"]) == 2
    picked = next(c for c in gap["choices"] if c["sender"] == SENDER_TWO["full_name"])
    retry = client.post(
        "/api/ask",
        json={"question": words, "side": here, "again": original, "picked": [{"words": NAME, "file": picked["file"]}]},
    ).json()["id"]
    data = store.read().get("request", retry).data
    assert data["previous"] == original and data["picked"] == [{"words": NAME, "file": picked["file"]}]
    assert data["pointed"]["read"] == [{"source": second, "file": picked["file"], "name": NAME}]
    seen = []

    def respond(task):
        seen.append(task.request + task.stable)
        return json.dumps(
            {
                "summary": "Answered.",
                "ops": [{"op": "answer", "text": "It says so.", "cites": [{"quote": "Contents of the second file."}]}],
            }
        )

    set_responder(respond)
    process(ws, store, cfg, Router(cfg, store, env={}), retry, now=NOW)
    assert len(seen) == 1
    assert "Contents of the second file." in seen[0] and "Contents of the first file." not in seen[0]
    record = store.read().get("request", retry).data
    assert record["pointed"]["read"] == [{"source": second, "file": picked["file"], "name": NAME}]
    (answer,) = store.read().find("answer", {"request": retry})
    cites = [{k: v for k, v in c.items() if v is not None} for c in answer.data["cites"]]
    assert cites == [{"quote": "Contents of the second file.", "source": second}]
    assert first not in json.dumps(record["pointed"]) + json.dumps(answer.data)


@pytest.mark.parametrize("how", ["moved", "forgotten"])
def test_a_picked_file_no_longer_permitted_when_the_retry_runs_is_not_read(app, how):
    client, ws, cfg, store, here, there = app
    env = (ws, cfg, store, here, there)
    first, second = two_mails(env, here)
    words = f"What does {NAME} say?"
    picked = next(f.id for f in files_named(store, NAME) if f.data["from_person"] == SENDER_TWO["id"])
    retry = client.post(
        "/api/ask",
        json={
            "question": words,
            "side": here,
            "again": ask(env, words, side=here),
            "picked": [{"words": NAME, "file": picked}],
        },
    ).json()["id"]
    assert store.read().get("request", retry).data["pointed"]["read"][0]["file"] == picked
    # between the pick and the run the picked file's item leaves the side, or its words are removed
    if how == "moved":
        with store.transaction() as tx:
            cur = tx.get("source", second)
            tx.update("source", second, {"projects": [there]}, _WRITER, read_version=cur.version)
    else:
        (ws.sources_dir / f"{store.read().get('source', second).data['content_hash']}.txt").unlink()
    seen = []
    set_responder(
        lambda task: seen.append(task.request + task.stable) or json.dumps({"summary": "Answered.", "ops": []})
    )
    process(ws, store, cfg, Router(cfg, store, env={}), retry, now=NOW)
    assert "Contents of the second file." not in seen[0] and "Contents of the first file." not in seen[0]
    kept = store.read().get("request", retry).data["pointed"]
    assert kept["read"] == [] and kept["unread"] == [{"words": NAME, "reason": "unreadable"}]
    assert "couldn't be read here" in seen[0]


def test_the_retry_of_a_picked_file_is_estimated_and_waits_for_the_go_above_the_amount(app):
    client, ws, cfg, store, here, _ = app
    env = (ws, cfg, store, here, None)
    two_mails(env, here)
    use = cfg.ai.tiers["routine"].use
    cfg.ai.prices[use] = Price(input_per_million=500_000.0, output_per_million=500_000.0)
    cfg.ai.budgets.per_run_usd = 1_000_000.0
    cfg.ai.budgets.confirm_above_usd = 0.0
    picked = next(f.id for f in files_named(store, NAME) if f.data["from_person"] == SENDER_ONE["id"])
    words = f"What does {NAME} say?"
    retry = client.post(
        "/api/ask",
        json={
            "question": words,
            "side": here,
            "again": ask(env, words, side=here),
            "picked": [{"words": NAME, "file": picked}],
        },
    ).json()["id"]
    seen = []
    set_responder(lambda task: seen.append(task) or json.dumps({"summary": "Fine.", "ops": []}))
    process(ws, store, cfg, Router(cfg, store, env={}), retry, now=NOW)
    held = store.read().get("request", retry).data
    assert (held["state"], held["approval"]) == ("needs_you", "required") and held["estimate_usd"] > 0
    assert seen == [], "nothing was sent before the go"


def test_an_ask_again_needs_an_ask_to_ask_again(app):
    client, *_ = app
    refused = client.post(
        "/api/ask", json={"question": "Again?", "again": "REQ-9999", "picked": [{"words": NAME, "file": "FILE-1"}]}
    )
    assert refused.status_code == 404
