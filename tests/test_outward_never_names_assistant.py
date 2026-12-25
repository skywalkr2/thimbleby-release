"""Outward material never names the assistant (design 6.7, 6.12; roadmap B-7).

What others read (a history line, a reporter, an author, the text of a shared item) never holds one of the names the
assistant has gone by, whoever wrote it, and a history row's source is the evidence: the input and its date, or the
person for their own note. Guarded four times: the op check (an invariant), the render for readers, the send step, and
the sweep of what was already written. Names, ids and words come from the fixtures and the settings.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import outward
from engine.applier import Context, Inputs, apply_changeset, release, undo
from engine.config.schema import WorkspaceFile
from engine.history import changes_for_readers
from engine.names import People
from engine.ops import CHANGESET
from engine.plugin_api import ReadView
from engine.settings import fingerprint, save
from engine.storage import Store, StoreError, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records
from tests.test_knowledge_records import apply, request, source

TOKEN = "outward-token"
_TEST = WriteContext(actor="pm", trust="trusted", op="test.outward")
NOW = datetime(2026, 10, 20, 9, 0, tzinfo=UTC)
RECEIVED = datetime(2026, 10, 14, 9, 0, tzinfo=UTC)
DEFAULT_NAME = WorkspaceFile.model_fields["assistant_name"].default
PROJECT = fixture_records(DEMO_B, "project")[0]["id"]
OPEN = [
    a
    for a in fixture_records(DEMO_B, "action")
    if a.get("status", "open") == "open" and a.get("owners") and a["owners"][0]["person"] != "PER-1"
]
DELIVERED = "She sent it yesterday"


@pytest.fixture
def env(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    yield ws, cfg, store
    store.close()


@pytest.fixture
def api(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"server.base_path": "/", "storage.backups.automatic": False})
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield client, "/api", app.state.store, cfg, ws


def name_of(cfg) -> str:
    return cfg.workspace.assistant_name


def rename(ws, cfg, store, new: str):
    saved = save(
        ws,
        cfg,
        store,
        changes={"workspace.assistant_name": new},
        reset=[],
        read_fingerprint=fingerprint(ws.config_dir),
    )
    return ws.config(env={}), saved


def log_op(text: str) -> dict:
    return {"op": "record.log", "project": PROJECT, "text": text}


def from_input(store, cfg, ops, **fields):
    src = source(store, received_at=RECEIVED, title="Sync notes", **fields)
    return src, apply(store, cfg, ops, origin="input", trust="untrusted", source_id=src, raw=DELIVERED)


def status_row(store, action_id):
    rows = changes_for_readers(store.read(), "action", action_id)
    return [r for r in rows if r["field"] == "status"][-1]


# ---- three tests ----------------------------------------------------------------------------------------


def test_closing_someones_action_from_an_unattributed_input_writes_a_row_sourced_by_the_input(env):
    _, cfg, store = env
    target = OPEN[0]
    src, (cs_id, result) = from_input(
        store, cfg, [{"op": "action.close", "id": target["id"], "evidence": {"quote": DELIVERED}}]
    )
    assert result == ["held"]
    release(store, cfg, cs_id, 0)
    closed = store.read().get("action", target["id"]).data
    assert closed["status"] == "done" and closed["reported_by"] is None  # the input names no one known person
    row = status_row(store, target["id"])
    expected = cfg.language.messages.source_input.format(date="Oct 14", what="Sync notes")
    assert row["source"] == expected
    assert outward.name_in(row["source"], outward.assistant_names(store.read(), name_of(cfg))) is None
    assert row["actor"] != "assistant"


def test_an_op_for_what_others_read_naming_the_assistant_is_refused_with_the_reason(env):
    _, cfg, store = env
    name = name_of(cfg)
    for text in (f"Reported by {name}, Oct 20", f"{name.upper()} PM judgment, Oct 6"):
        cs_id, result = apply(store, cfg, [log_op(text)], origin="input", trust="untrusted", source_id=source(store))
        assert result == ["refused"]
        reason = store.read().get("changeset", cs_id).data["ops"][0]["reason"]
        assert name in reason and "others read" in reason
    assert store.read().get("project", PROJECT).data.get("log", []) == []
    # Another word that only contains the name, and the same text with the name taken out, go through.
    for text in (f"{name}ton shipped the proofs", "Reported by the Oct 14 sync notes"):
        assert apply(store, cfg, [log_op(text)], origin="input", trust="untrusted", source_id=source(store))[1] == [
            "applied"
        ]
    # A reporter or an author is checked on every op, and so is the text of a question to someone else.
    fact = {"op": "fact", "text": "A date was agreed.", "said_by": name, "evidence": {"quote": DELIVERED}}
    assert apply(store, cfg, [fact], origin="input", trust="untrusted", source_id=source(store), raw=DELIVERED)[1] == [
        "refused"
    ]


def test_a_name_that_is_also_someone_in_people_is_theirs_in_what_others_read(env):
    # A colleague who shares the assistant's name is that colleague in a record others read; a name that is no one's in
    # People is still refused.
    _, cfg, store = env
    name = name_of(cfg)
    text = f"Reported by {name}, Oct 20"
    assert apply(store, cfg, [log_op(text)], origin="input", trust="untrusted", source_id=source(store))[1] == [
        "refused"
    ]
    with store.transaction() as tx:
        tx.create("person", {"full_name": f"{name} Colleague"}, WriteContext(actor="pm", trust="trusted", op="test"))
    for line in (f"Send {name} the signed proofs", text):
        _, result = apply(store, cfg, [log_op(line)], origin="input", trust="untrusted", source_id=source(store))
        assert result == ["applied"], line


def test_renaming_the_assistant_blocks_the_new_name_and_the_old_one_on_what_others_read(env):
    ws, cfg, store = env
    old = name_of(cfg)
    new_cfg, _ = rename(ws, cfg, store, "Pip")
    names = outward.assistant_names(store.read(), name_of(new_cfg))
    assert {n.lower() for n in names} >= {old.lower(), "pip", DEFAULT_NAME.lower()}
    for blocked in (old, "Pip", "pip", DEFAULT_NAME):
        _, result = apply(
            store, new_cfg, [log_op(f"Noted by {blocked}")], origin="input", trust="untrusted", source_id=source(store)
        )
        assert result == ["refused"], blocked


# ---- one test per guard ---------------------------------------------------------------------------------------------


def test_the_render_for_readers_leaves_an_assistant_source_out_and_shows_the_evidence(env):
    _, cfg, store = env
    target = OPEN[0]
    src, (cs_id, _) = from_input(
        store, cfg, [{"op": "action.close", "id": target["id"], "evidence": {"quote": DELIVERED}}]
    )
    release(store, cfg, cs_id, 0)
    # An assistant's own change from the same input reads as the input too, never as the assistant.
    rec = store.read().get("action", target["id"])
    own = request(store, "input", source=src)
    with store.transaction() as tx:
        tx.update(
            "action",
            target["id"],
            {"notes": "Checked"},
            WriteContext("assistant", "untrusted", "record.set#0", cs_id, own),
            read_version=rec.version,
        )
    rows = changes_for_readers(store.read(), "action", target["id"])
    assert rows and all(r["actor"] in ("pm", "input") for r in rows)
    assert all(r["source"] for r in rows)
    assert not any("assistant" in str(r["actor"]).lower() for r in rows)
    changes = ReadView(store.read(), "demo").changes("action", target["id"])
    assert [c.actor for c in changes] == [r["actor"] for r in rows]
    assert [c.source for c in changes] == [r["source"] for r in rows]
    # What the person's own screens show is untouched: the ledger still says who did it.
    assert any(e["actor"] == "assistant" for e in store.read().ledger(kind="action", record_id=target["id"]))


def test_the_send_step_refuses_what_still_names_the_assistant_and_says_where(api):
    client, base, store, cfg, _ = api
    name = name_of(cfg)
    target = OPEN[0]
    owner = target["owners"][0]["person"]
    sections = {s["person"]: s for s in client.get(f"{base}/followups").json()}
    assert sections[owner]["message"] and sections[owner].get("withheld") is None
    rec = store.read().get("action", target["id"])
    with store.transaction() as tx:  # written before the guard existed, or before a rename
        tx.update("action", target["id"], {"text": f"{target['text']} (per {name})"}, _TEST, read_version=rec.version)
    shown = {s["person"]: s for s in client.get(f"{base}/followups").json()}[owner]
    assert shown["message"] == "" and name in shown["withheld"]
    refused = client.post(f"{base}/followups/{owner}/mark-sent", json={"text": f"Hello, from {name}"})
    assert refused.status_code == 409 and name in refused.json()["detail"]
    with pytest.raises(StoreError) as caught:
        outward.check_outgoing(store.read(), cfg, {"the message to Ana": f"From {name}"})
    assert "the message to Ana" in str(caught.value) and name in str(caught.value)
    outward.check_outgoing(store.read(), cfg, {"the message": "Nothing here"})


def test_the_sweep_resources_an_old_row_from_the_ledger_and_keeps_its_date(env):
    _, cfg, store = env
    name = name_of(cfg)
    src = source(store, received_at=RECEIVED, title="Sync notes")
    req = request(store, "input", source=src)
    rec = store.read().get("project", PROJECT)
    line = {"on": "2026-10-08", "text": f"Reported by {name}, 10/8"}
    with store.transaction() as tx:  # a line written before the guard, with the ledger's evidence behind it
        tx.update(
            "project",
            PROJECT,
            {"log": [line]},
            WriteContext("assistant", "untrusted", "record.log#0", "CS-OLD", req, {"source": src, "quote": "x"}),
            read_version=rec.version,
        )
    cs_id = outward.sweep(store, cfg)
    assert cs_id is not None
    kept = store.read().get("project", PROJECT).data["log"]
    assert [e["on"] for e in kept] == ["2026-10-08"]
    assert name not in kept[0]["text"] and "Sync notes" in kept[0]["text"]
    assert outward.sweep(store, cfg) is None  # nothing left to do
    assert any(e["changeset"] == cs_id for e in store.read().ledger(kind="project", record_id=PROJECT))
    assert undo(store, cs_id).restored == [0]  # the core's own change, with Undo
    assert store.read().get("project", PROJECT).data["log"] == [line]


def test_a_rename_sweeps_and_the_sweep_runs_when_the_app_starts(api):
    client, base, store, cfg, ws = api
    old = name_of(cfg)
    rec = store.read().get("project", PROJECT)
    with store.transaction() as tx:
        tx.update(
            "project",
            PROJECT,
            {"log": [{"on": "2026-10-06", "text": f"{old} PM judgment, 10/6"}]},
            _TEST,
            read_version=rec.version,
        )
    new_cfg, _ = rename(ws, cfg, store, "Pip")
    log = store.read().get("project", PROJECT).data["log"]
    assert old not in log[0]["text"] and log[0]["on"] == "2026-10-06"
    assert outward.sweep(store, new_cfg) is None


def test_the_sweeps_change_is_listed_in_what_changed_and_undone_from_there(api):
    client, base, store, cfg, _ = api
    rec = store.read().get("project", PROJECT)
    line = {"on": "2026-10-06", "text": f"{name_of(cfg)} PM judgment, 10/6"}
    with store.transaction() as tx:
        tx.update("project", PROJECT, {"log": [line]}, _TEST, read_version=rec.version)
    cs_id = outward.sweep(store, cfg)
    listed = client.get(f"{base}/changes")
    assert listed.status_code == 200
    assert cs_id in {(item["changeset"] or {}).get("id") for item in listed.json()}
    undone = client.post(f"{base}/changesets/{cs_id}/undo", json={})
    assert undone.status_code == 200
    assert store.read().get("project", PROJECT).data["log"] == [line]


def test_the_sweep_runs_when_the_app_starts(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={}, flags={"server.base_path": "/", "storage.backups.automatic": False})
    store = Store(ws.db_path, cfg=cfg)
    rec = store.read().get("project", PROJECT)
    line = {"on": "2026-10-06", "text": f"{name_of(cfg)} PM judgment, 10/6"}
    with store.transaction() as tx:
        tx.update("project", PROJECT, {"log": [line]}, _TEST, read_version=rec.version)
    store.close()
    app = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}):
        kept = app.state.store.read().get("project", PROJECT).data["log"]
    assert [e["on"] for e in kept] == ["2026-10-06"] and name_of(cfg) not in kept[0]["text"]


def test_the_names_are_whole_words_ignoring_case(env):
    _, cfg, store = env
    name = name_of(cfg)
    assert outward.name_in(f"Asked {name} to check", [name]) == name
    assert outward.name_in(f"{name.upper()} said", [name]) == name
    assert outward.name_in(f"a {name.lower()}ed pen", [name]) is None
    assert outward.name_in(f"{name}'s note", [name]) == name
    assert outward.names_in({"a": ["fine", {"b": f"ask {name.lower()}"}]}, [name]) == name
    people = People(store, cfg)  # the fixture's people are never taken for the assistant
    assert all(outward.name_in(people.name(p), [name_of(cfg)]) is None for p in people.records)
    own = Inputs(request(store, "pm"), None, "", "x", "trusted")
    cs = CHANGESET.validate_python(
        {"ops": [log_op(f"Kept by {name_of(cfg)}")]}, context={"op_models": store.plugins.ops}
    )
    ctx = Context(store, cfg, people, tuple(store.plugins.ops), own, actor="pm")
    # The person's own screen is the person's own words: not checked.
    cs_id = apply_changeset(cs, [], ctx, run=None)
    assert store.read().get("changeset", cs_id).data["ops"][0]["status"] == "applied"


def test_an_ordinary_word_that_is_also_the_default_name_counts_only_where_it_attributes():
    from engine.outward import DEFAULT_NAME, GENERIC_DEFAULT, assistant_names, name_in

    names = [GENERIC_DEFAULT]
    for sentence in (f"Hire an executive {GENERIC_DEFAULT.lower()}", f"{GENERIC_DEFAULT} professor joins the review"):
        assert name_in(sentence, names) is None
    for attributed in (
        f"Reported by {GENERIC_DEFAULT}, 10/20",
        f"{GENERIC_DEFAULT}, 10/8",
        f"{GENERIC_DEFAULT} PM judgment, 10/6",
    ):
        assert name_in(attributed, names) == GENERIC_DEFAULT

    # The product's own default name is specific, so it counts wherever it appears; the plain word is still watched.
    class _View:
        def list(self, kind):
            return []

    assert assistant_names(_View(), "Ada") == ["Ada", DEFAULT_NAME, GENERIC_DEFAULT]
    assert name_in(f"{DEFAULT_NAME} found the date", [DEFAULT_NAME]) == DEFAULT_NAME


def test_the_sweep_replaces_a_whole_attribution_with_the_source_not_only_the_name():
    from engine.outward import DEFAULT_NAME, _resourced

    fixed = _resourced(f"Status set at risk ({DEFAULT_NAME} PM judgment, 10/6)", [DEFAULT_NAME], "the Oct 6 sync notes")
    assert fixed == "Status set at risk (the Oct 6 sync notes)"


def _earlier_name(store, name):
    """A name the assistant went by before, kept in the settings history."""
    with store.transaction() as tx:
        tx.create(
            "setting_change",
            {
                "key": outward.NAME_KEY,
                "before": name,
                "after": DEFAULT_NAME,
                "was_default": False,
                "is_default": False,
                "at": NOW.isoformat(),
            },
            _TEST,
        )


def test_outgoing_content_is_refused_only_where_it_attributes_something_to_the_assistant(env):
    """H5-19: a name after per, from, by or reported by, and "<name>'s judgment", is refused; a bare mention (a
    colleague who shares the name) is a warning on the draft, never a refusal, for the current name and an earlier
    one alike."""
    _, cfg, store = env
    _earlier_name(store, "Wilbur")
    view = store.read()
    where = "the message to Ana"
    for name in (name_of(cfg), "Wilbur"):
        for attributed in (
            f"Per {name}, the date moved",
            f"Heard from {name}",
            f"Drafted by {name}",
            f"Reported by {name}",
            f"{name}'s judgment is that it slips",
            f"{name}, 10/6",
        ):
            with pytest.raises(StoreError) as refused:
                outward.check_outgoing(view, cfg, {where: attributed})
            assert where in str(refused.value) and name in str(refused.value), attributed
        for bare in (
            f"Can we meet on Monday, {name}?",
            f"I spoke with {name} about the meeting",
            f"{name}'s desk is free",
        ):
            outward.check_outgoing(view, cfg, {where: bare})
            assert outward.outgoing_problem(view, cfg, {where: bare}) is None
            warning = outward.outgoing_mention(view, cfg, {where: bare})
            assert warning == cfg.language.messages.mentioned_name.format(where=where, name=name), bare
    # Nothing to say when the name isn't there, and an ordinary word ("assistant") never warns.
    assert outward.outgoing_mention(view, cfg, {where: f"Hire an executive {outward.GENERIC_DEFAULT.lower()}"}) is None
    assert outward.outgoing_mention(view, cfg, {where: "Nothing here"}) is None


def test_more_crediting_phrases_are_refused_and_a_recipient_with_the_name_is_exempt(env):
    """S-0719: "As <name> noted", "<name> suggested", "pointed out", "reports", "estimated", "Thanks to <name>",
    "Courtesy of <name>" and "As <name> put it" credit the assistant like the first list; the same exemption holds
    for a recipient who shares the name."""
    _, cfg, store = env
    view = store.read()
    where = "the message to Ana"
    name = name_of(cfg)
    for credited in (
        f"As {name} noted, the date moved",
        f"{name} suggested we wait",
        f"{name} recommended the later date",
        f"{name} pointed out the clash",
        f"{name} reports a delay",
        f"{name} estimated two days",
        f"Thanks to {name} we caught it",
        f"Courtesy of {name}",
        f"As {name} put it, soon",
    ):
        assert outward.outgoing_problem(view, cfg, {where: credited}) is not None, credited
        assert outward.outgoing_problem(view, cfg, {where: credited}, recipients=[name]) is None, credited


def test_a_name_that_stands_as_the_subject_of_a_clause_or_after_an_attributing_word_credits_the_assistant(env):
    """S-0719: crediting is found by where the name stands, not by a list of phrases: the subject of a clause, a
    possessive of work, or after "kudos to" and the like waits; the object of a verb goes."""
    _, cfg, store = env
    view = store.read()
    where = "the message to Ana"
    name = name_of(cfg)
    for credited in (
        f"{name} drafted this note",
        f"{name} mentioned the date moved",
        f"{name} told me the date moved",
        f"Kudos to {name}",
        f"Credit to {name} for spotting it",
        f"{name}'s draft is below",
        f"{name} helped write this",
        f"{name} warned us it slips",
        f"{name} prepared this summary",
        f"{name} figured out the clash",
        f"{name} and I worked out the plan",
        f"The date moved. {name} has confirmed it",
        f"Ana said that {name} found the clash",
    ):
        assert outward.outgoing_problem(view, cfg, {where: credited}) is not None, credited
        assert outward.outgoing_problem(view, cfg, {where: credited}, recipients=[name]) is None, credited
    for plain in (
        f"I'll copy {name} from accounts",
        f"I spoke with {name} about the meeting",
        f"Can we meet on Monday, {name}?",
        f"Ask {name} to send the invoice",
        f"Hi {name}, thanks for the call",
        f"{name}'s desk is free",
        f"Send it to {name}",
    ):
        assert outward.outgoing_problem(view, cfg, {where: plain}) is None, plain


def test_a_draft_to_a_colleague_with_the_assistants_name_can_be_approved_and_shows_the_warning(api):
    """H5-19, through the person's path: the follow-up message to someone who shares the name is offered with a
    warning (not withheld), and marking it sent works; an attribution in it is still held back."""
    client, base, store, cfg, _ = api
    name = name_of(cfg)
    owner = OPEN[0]["owners"][0]["person"]
    rec = store.read().get("action", OPEN[0]["id"])
    with store.transaction() as tx:
        tx.update("action", rec.id, {"text": f"Ask {name} about the meeting"}, _TEST, read_version=rec.version)
    shown = {s["person"]: s for s in client.get(f"{base}/followups").json()}[owner]
    assert shown["message"] and shown.get("withheld") is None
    assert shown["mention"] == cfg.language.messages.mentioned_name.format(
        where=cfg.language.messages.withheld_where.format(name=shown["name"]), name=name
    )
    sent = client.post(
        f"{base}/followups/{owner}/mark-sent",
        json={"text": f"Hello, can we meet on Monday, {name}?", "reconciled": True},
    )
    assert sent.status_code == 200
    rec = store.read().get("action", OPEN[0]["id"])
    with store.transaction() as tx:
        tx.update("action", rec.id, {"text": f"Ask the team (per {name})"}, _TEST, read_version=rec.version)
    held = {s["person"]: s for s in client.get(f"{base}/followups").json()}[owner]
    assert held["message"] == "" and name in held["withheld"] and held.get("mention") is None


PERSONS_ASSISTANT = (
    "My assistant said she would call you",
    "As assistant manager, I can approve this.",
    "The dental assistant confirmed the appointment.",
    "Per Assistant Dean Lopez, the deadline moved.",
    "Prepared by assistant manager Lee",
    "My assistant drafted this for you",
    "Your assistant confirmed Tuesday",
    "The assistant said the doctor is away until Monday",
    "Sam's assistant, 10/6",
    "I heard that her assistant's notes are ready",
)
THE_APP = (
    "Drafted by Assistant",
    "Assistant drafted this note",
    "Source: assistant, 10/6",
    "The assistant recommends the later date",
    "According to Assistant, the date moved",
    "The assistant's analysis is below",
    "The date moved. Assistant has confirmed it",
    "As assistant noted, the date moved",
    "Kept as is (Assistant PM judgment, 10/6)",
)


def test_a_sentence_about_somebodys_own_assistant_goes_out_and_one_that_credits_the_app_waits(env):
    """S-1463: "assistant" is also a job. Whose it is, or the rest of a title, says it is a person."""
    _, cfg, store = env
    view = store.read()
    for sentence in PERSONS_ASSISTANT:
        outward.check_outgoing(view, cfg, {"the message to Ana": sentence})
    for credited in THE_APP:
        assert outward.outgoing_problem(view, cfg, {"the message to Ana": credited}) is not None, credited


def test_a_record_others_read_may_say_what_a_persons_assistant_did(env):
    _, cfg, store = env
    for text, result in (("The dental assistant confirmed the appointment", "applied"),) + (
        ("Reported by Assistant, Oct 20", "refused"),
        ("The assistant said the date moved", "refused"),
    ):
        said = apply(store, cfg, [log_op(text)], origin="input", trust="untrusted", source_id=source(store))[1]
        assert said == [result], text


def test_the_sweep_leaves_a_persons_assistant_in_an_old_history_line():
    from engine.outward import GENERIC_DEFAULT, _resourced

    line = "The dental assistant confirmed the appointment"
    assert _resourced(line, [GENERIC_DEFAULT], "the Oct 6 notes") == line
