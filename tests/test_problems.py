"""Failures kept in detail so a person can send them with feedback (design 7, Help): what a report holds, what is never
in it, and how far back and how many. Names, addresses and keys come from the fixtures or are built here, never
written out."""

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from api.app import create_app
from engine import problems
from engine.ai.smoke import SmokeResult, record
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, add_example_account, fixture_records
from tests.platforms import WINDOWS

TOKEN = "test-token-value"
WRITE = WriteContext(actor="engine", trust="trusted", op="test")
NOW = datetime(2026, 10, 21, 12, 0, tzinfo=UTC)

# Built at run time so no key-shaped text sits in the repository.
KEY = "-".join(["tk", "fixture", "Zq81Lm4Xv92Rt70Bn3Pw"])
RESOLVED = "plainresolvedvalue"  # the workspace's own secret: no key shape, found only by being a resolved secret
SCHEME, HOST = "https", "api.example.com"  # a URL is written in two parts, as code holds no URL
PACKET_TEXT = "Packet text about the quarterly reorganization of the warehouse"


def person() -> dict:
    return next(p for p in fixture_records(DEMO_B, "person") if p.get("aliases") and p.get("how_to_reach"))


def project() -> dict:
    return fixture_records(DEMO_B, "project")[0]


def address() -> str:
    return next(iter(person()["how_to_reach"].values()))


def make_run(store, at, *, provider, task, detail, outcome="error", kind="provider_down", tier="routine"):
    data = {
        "task": task,
        "provider": provider,
        "model": "example-small-model",
        "tier": tier,
        "outcome": outcome,
        "started_at": at.isoformat(),
        "error_kind": kind,
        "error_detail": detail,
    }
    with store.transaction() as tx:
        tx.create("run", data, WRITE)


def make_read(store, at, *, source, error, kind="outage", outcome="failed"):
    data = {"source": source, "started_at": at.isoformat(), "outcome": outcome, "error_kind": kind, "error": error}
    with store.transaction() as tx:
        tx.create("watch_run", data, WRITE)


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("EXAMPLE_TEST_AI_KEY", RESOLVED)
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    ai = ws.config_dir / "ai.yaml"
    name, _, _ = add_example_account(ai)
    cfg = ws.config(env={}, flags={"storage.backups.automatic": False})
    return ws, cfg, name


@pytest.fixture
def api(home):
    ws, cfg, name = home
    app = create_app(ws, cfg, TOKEN, ui_dist=ws.root / "no-ui")

    def boom() -> dict:
        raise RuntimeError(f"it broke for {person()['full_name']} at {address()} with {KEY}")

    app.router.routes.insert(0, APIRoute("/api/boom", boom))  # ahead of the page route that answers every other path

    with TestClient(app, headers={"Authorization": f"Bearer {TOKEN}"}, raise_server_exceptions=False) as client:
        yield client, app.state.store, app.state.worker, ws, cfg, name


def test_a_failed_calls_report_holds_the_parameters_and_the_errors_kind_and_no_packet_text_secret_or_address(api):
    client, store, worker, ws, cfg, account = api
    who, where = person(), project()
    task = next(iter(cfg.ai.tasks))
    # A hand-in puts text in a request record; it is never part of a report.
    assert client.post("/api/handin", json={"note": PACKET_TEXT, "pasted": ""}).status_code == 200
    echoed = (
        f'HTTP 400: {{"error": {{"message": "bad key {KEY} for {who["full_name"]} <{address()}> in {where["name"]}; '
        f'token={RESOLVED} see {SCHEME}://user:pw@{HOST}:8443/v1/secret/path?q={KEY}"}}}}'
    )
    now = datetime.now(UTC)
    make_run(store, now - timedelta(hours=1), provider=account, task=task, detail=echoed, kind="other")
    folder = ws.root / "inbox" / f"{who['full_name']} notes.txt"
    make_read(store, now - timedelta(hours=2), source="inbox", error=f"couldn't read {folder} for {who['aliases'][0]}")
    assert client.get("/api/boom").status_code == 500

    got = client.get("/api/feedback/problems")
    assert got.status_code == 200
    lines = got.json()["problems"]
    # Every field but the time, whose digits could hold any short number by chance.
    blob = json.dumps([{k: v for k, v in line.items() if k != "at"} for line in lines])
    for hidden in (
        KEY,
        RESOLVED,
        address(),
        who["full_name"],
        *who["full_name"].split(),
        *who["aliases"],
        where["name"],
        PACKET_TEXT,
        folder.name,
        str(ws.root),
        "/v1/secret/path",
        "user:pw",
        "8443",
    ):
        assert hidden not in blob, hidden

    by_doing = {}
    for line in lines:
        by_doing.setdefault(line["doing"], line)
    call = by_doing["task"]
    assert call["what"] == task
    assert call["status"] == 400 and call["error_kind"] == "other"
    assert call["adapter"] == cfg.ai.providers[account].adapter
    assert call["params"]["tier"] == "routine" and call["params"]["model"] == "example-small-model"
    settings = cfg.ai.tasks[task]
    assert call["params"]["temperature"] == str(settings.temperature)
    assert call["params"]["max_output"] == str(settings.max_output)
    for setting in ("send_temperature", "json_mode", "max_tokens_param"):
        assert setting in call["params"]
    # Only the error's kind and status: an error's own words stay on its run (the #68 re-check, N-1).
    assert call["text"] == ""
    read = by_doing["source_read"]
    assert read["what"] == "folder" and read["error_kind"] == "outage" and read["text"] == ""
    app_error = by_doing["app"]
    assert app_error["what"] == "GET /api/boom" and app_error["error_kind"] == "RuntimeError"
    assert app_error["text"] == ""
    assert "Traceback" not in blob


def test_a_failed_account_check_is_reported_with_its_parameters_and_its_kind_never_the_services_text(home):
    ws, cfg, account = home
    store = Store(ws.db_path, cfg=cfg)
    detail = f'HTTP 401: {{"error": {{"message": "incorrect key {KEY}"}}}}'
    failed = SmokeResult(
        "routine",
        f"{account}/small (notes)",
        True,
        False,
        "It refused the key. Check the key.",
        provider=account,
        ref=f"{account}/small",
        params=["notes", 0.2, 800, "high"],
        error_kind="auth",
        error_detail=detail,
    )
    record(ws, [failed, failed])
    found = problems.recent(ws, store, cfg, datetime.now(UTC), program_version=lambda _name: None)
    store.close()
    assert len(found) == 1  # the same failure for the same parameters is one line
    line = found[0]
    assert (line.doing, line.what, line.status, line.error_kind) == ("account_check", "call", 401, "auth")
    assert (
        line.params["temperature"] == "0.2" and line.params["max_output"] == "800" and line.params["effort"] == "high"
    )
    assert line.params["model"] == "example-small-model" and line.params["tier"] == "routine"
    assert line.text == "" and "incorrect key" not in repr(line)


def test_the_days_and_the_most_bound_the_list(home):
    ws, cfg, account = home
    store = Store(ws.db_path, cfg=cfg)
    task = next(iter(cfg.ai.tasks))
    # Five different failures, since alike ones are one line (S-1843).
    for hours, status in zip((1, 2, 3, 30, 80), (500, 502, 503, 504, 520), strict=True):
        make_run(store, NOW - timedelta(hours=hours), provider=account, task=task, detail=f"HTTP {status}: down")
    base = {"storage.backups.automatic": False}

    def seen(**flags):
        cfg_now = ws.config(env={}, flags={**base, **flags})
        return problems.recent(ws, store, cfg_now, NOW, program_version=lambda _name: None)

    everything = seen(**{"ui.feedback_problem_days": 7, "ui.feedback_problem_max": 20})

    def at(*hours):
        return [NOW - timedelta(hours=h) for h in hours]

    assert [p.at for p in everything] == at(1, 2, 3, 30, 80)  # newest first
    assert [p.at for p in seen(**{"ui.feedback_problem_days": 2})] == at(1, 2, 3, 30)
    assert len(seen(**{"ui.feedback_problem_days": 1})) == 3
    assert [p.at for p in seen(**{"ui.feedback_problem_max": 2})] == at(1, 2)
    store.close()


def test_nothing_is_reported_when_there_were_no_problems(api):
    client, store, worker, ws, cfg, account = api
    nothing = {"problems": [], "days": cfg.ui.feedback_problem_days, "answers": []}
    assert client.get("/api/feedback/problems").json() == nothing
    make_run(
        store, datetime.now(UTC), provider=account, task=next(iter(cfg.ai.tasks)), detail="", outcome="ok", kind=None
    )
    make_run(store, datetime.now(UTC), provider=account, task=next(iter(cfg.ai.tasks)), detail="", kind="offline")
    make_read(store, datetime.now(UTC), source="inbox", error="", outcome="offline", kind=None)
    assert client.get("/api/feedback/problems").json() == nothing  # ok, no network and offline are no failure


def test_an_agents_error_carrying_the_assistants_answer_leaves_only_its_kind_in_the_report(api):
    """An agent's error can carry what the model printed: a line names its kind and status, never its words, however
    they are masked (the #68 re-check, N-1)."""
    client, store, worker, ws, cfg, account = api
    task = next(iter(cfg.ai.tasks))
    said = "Added the dinner with the board to the schedule for Thursday evening at the usual place."
    make_run(store, datetime.now(UTC), provider=account, task=task, detail=f"exit 1: {said}", kind="other")
    lines = client.get("/api/feedback/problems").json()["problems"]
    assert [line["error_kind"] for line in lines] == ["other"]
    blob = json.dumps(lines)
    assert "dinner" not in blob and "schedule" not in blob


def test_an_error_in_the_worker_is_kept_without_a_traceback_and_the_file_keeps_only_the_newest(api, monkeypatch):
    client, store, worker, ws, cfg, account = api

    def broken(*_args, **_kwargs):
        raise ValueError(f"cannot handle {address()} {KEY}")

    assert client.post("/api/handin", json={"note": "hello", "pasted": ""}).status_code == 200
    monkeypatch.setattr("engine.worker.process", broken)
    worker.run_pending()
    kept = (ws.private_dir / problems.FILE).read_text(encoding="utf-8").splitlines()
    assert len(kept) == 1
    row = json.loads(kept[0])
    assert row["type"] == "ValueError" and row["where"] == "processing a request"
    assert KEY not in kept[0] and address() not in kept[0] and "<address>" in row["message"]
    assert "Traceback" not in kept[0] and 'File "' not in kept[0]

    tiny = ws.config(env={}, flags={"ui.feedback_problem_max": 1})
    for n in range(8):
        problems.note(ws, store, tiny, f"place {n}", RuntimeError(f"error {n}"), now=NOW + timedelta(minutes=n))
    lines = [json.loads(x) for x in (ws.private_dir / problems.FILE).read_text(encoding="utf-8").splitlines()]
    assert [x["where"] for x in lines] == [f"place {n}" for n in range(3, 8)]  # five times the most


@pytest.mark.parametrize(
    ("text", "gone", "kept"),
    [
        (f"Authorization: Bearer {KEY}", KEY, "Bearer <secret>"),
        ("Incorrect API key provided: abc123def", "abc123def", "key provided"),
        ('{"api_key": "hunter2"}', "hunter2", "api_key"),
        ("password=correct-horse-staple", "correct-horse-staple", "password="),
        ("token: xk29a", "xk29a", "token:"),
        (f"see {SCHEME}://user:pw@{HOST}:8443/a/b?c=d#e", "/a/b", f"{SCHEME}://{HOST}"),
        ("mail someone.name+tag@sub.example.com now", "someone.name", "<address>"),
        ("couldn't open /home/someone/notes/plan.txt or C:\\Users\\Someone\\plan.txt", "plan.txt", "<path>"),
        ("a token like eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcDEF123", "eyJhbGci", "<secret>"),
    ],
)
def test_text_that_looks_like_a_key_an_address_a_path_or_a_url_is_masked(text, gone, kept):
    masked = problems.mask(text)
    assert gone not in masked
    assert kept in masked


def test_plain_error_words_and_a_models_id_stay_readable():
    model = "vendor-model-2026-01-15-preview"
    text = f"key: missing. The model {model} does not exist; max_tokens: 4096 is too large; status 404."
    assert problems.mask(text, keep=[model]) == text
    assert problems.mask("unsupported value for max_tokens_param") == "unsupported value for max_tokens_param"


def test_the_workspaces_own_secret_values_are_masked_wherever_they_appear():
    assert (
        problems.mask(f"failed ({RESOLVED}) twice: {RESOLVED}", secrets=[RESOLVED])
        == "failed (<secret>) twice: <secret>"
    )
    assert problems.mask("short ab", secrets=["ab"]) == "short ab"  # too short to be taken for a secret by value
    assert problems.mask("for Ada Quinn only", names=["Quinn"]) == "for Ada <name> only"


def _names_one_by_one(text: str, names: list[str]) -> str:
    """The reference: each name, longest first, as a whole word in any letter case."""
    import re

    for name in sorted({n.strip() for n in names if len(n.strip()) >= 3}, key=len, reverse=True):
        text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", problems.NAME, text, flags=re.IGNORECASE)
    return text


def test_hiding_names_one_pass_matches_one_name_at_a_time():
    names = ["Quinn", "Ada Quinn", "ada quinn lee", "Fern Hollow Co.", "(odd) name", "Straße Büro", "ab", "x" * 5]
    text = (
        "Ada Quinn and QUINN, ada quinn lee; Quinnard stays. Fern Hollow Co. wrote "
        "(odd) name, Straße Büro xxxxx xxxxxx ab"
    )
    assert problems.mask(text, names=frozenset(names)) == _names_one_by_one(problems.mask(text, names=()), names)
    assert "Quinnard" in problems.mask(text, names=names)


def test_hiding_many_names_does_not_cost_a_pass_per_name():
    """A workspace holding thousands of records (a long reading adds many) must not make a report's details slow: the
    text is scanned once, so the time doesn't grow with the names."""
    import time

    names = frozenset(f"person{i:05d} surname{i:05d}" for i in range(10000))
    text = "\n".join(f"line {i} read item person{i:05d} surname{i:05d} ok" for i in range(250))
    started = time.perf_counter()
    done = problems.mask(text, names=names)
    assert time.perf_counter() - started < 2.0  # one name at a time took about 7 seconds here
    assert "person00001" not in done and done.count(problems.NAME) == 250


def test_the_reasons_a_round_was_sent_back_for_name_records_by_their_words_and_never_by_a_number(api):
    client, store, worker, ws, cfg, account = api
    assert client.post("/api/handin", json={"note": PACKET_TEXT, "pasted": ""}).status_code == 200
    [request] = store.read().find("request", {})
    with store.transaction() as tx:
        said = "The harbor proofs went out on December 1."
        fact = tx.create("fact", {"text": said}, WRITE).id
        reasons = [
            f"{fact} looks like the answer: {said} Draft the reply from it.",
            f"it repeats {fact}.",
            "there is no fact FACT-900, and the shop calls it REQ-912.",
        ]
        rounds = [{"attempt": 1, "round": 1, "reasons": reasons, "checks": ["already-known"]}]
        cur = tx.get("request", request.id)
        changes = {"state": "needs_you", "waiting": "Stopped.", "stopped_rounds": rounds}
        tx.update("request", request.id, changes, WRITE, read_version=cur.version)
    [shown] = [c for c in client.get("/api/changes").json() if c["id"] == request.id]
    (one,) = shown["stopped_rounds"]
    assert one["reasons"] == [
        f"The fact looks like the answer: {said} Draft the reply from it.",
        f"it repeats '{said}'.",
        "there is no fact by that number, and the shop calls it REQ-912.",
    ]


def test_a_stopped_request_shows_its_rounds_reasons_and_the_report_names_only_the_checks(api):
    """The person's path: a request stopped after its return rounds. What changed lists each round's reasons and the
    last answer; the problem lines a report carries name only the checks that sent each round back. The reasons' words
    can quote the answer (an event title went out with the answer's choice off, the #67 re-check N-5), so none of them
    leaves, and neither does the answer."""
    client, store, worker, ws, cfg, account = api
    who = person()
    assert client.post("/api/handin", json={"note": PACKET_TEXT, "pasted": ""}).status_code == 200
    [item] = [{"id": r.id} for r in store.read().find("request", {})]
    reason = f"calendar entry 'Harbour lantern supper': the quote isn't in the input; ask {who['full_name']} again."
    answer = "The answer exactly as the assistant gave it."
    rounds = [
        {"attempt": 1, "round": 1, "reasons": [reason], "checks": ["evidence", "targets"]},
        {"attempt": 1, "round": 2, "reasons": ["Nothing cut off."], "checks": ["cut-off"]},
    ]
    with store.transaction() as tx:
        cur = tx.get("request", item["id"])
        changes = {"state": "needs_you", "waiting": "Stopped.", "stopped_rounds": rounds, "stopped_answer": answer}
        tx.update("request", item["id"], changes, WRITE, read_version=cur.version)
    [shown] = [c for c in client.get("/api/changes").json() if c["id"] == item["id"]]
    assert [(r["round"], r["reasons"]) for r in shown["stopped_rounds"]] == [(1, [reason]), (2, ["Nothing cut off."])]
    assert shown["stopped_answer"] == answer
    lines = client.get("/api/feedback/problems").json()["problems"]
    [line] = [p for p in lines if p["error_kind"] == "stopped"]
    assert "round 1: sent back by evidence, targets" in line["text"] and "round 2: sent back by cut-off" in line["text"]
    sent = json.dumps(lines)
    assert "Harbour lantern supper" not in sent and "Nothing cut off" not in sent and answer not in sent


# --- a path with a space, and the known folders (S-1838) ------------------------------------------------------------

WIN_WORK = "C:\\Users\\someone\\OneDrive - Employer Ltd\\Clients\\Client merger\\term sheet.docx"
MAC_DOCS = "/Users/someone/Documents/Private papers/letter to counsel.pdf"
MAC_SUPPORT = "/Users/someone/Library/Application Support/Thimbleby/Private plans/notes on it.md"
UNC = "\\\\fileserver\\Client Share\\Private folder\\minutes of the board.docx"
_PRIVATE_WORDS = ("Employer", "Client merger", "term sheet", "Private", "counsel", "notes on it", "board", "Share")


@pytest.mark.parametrize("path", [WIN_WORK, MAC_DOCS, MAC_SUPPORT, UNC])
@pytest.mark.parametrize("quoted", [True, False])
def test_a_path_holding_a_space_is_masked_whole_quoted_or_not(path, quoted):
    # Quoted as an OSError writes it: the path as Python shows a string, backslashes doubled.
    text = str(PermissionError(13, "Permission denied", path)) if quoted else f"Couldn't write {path} just now"
    masked = problems.mask(text)
    for word in _PRIVATE_WORDS:
        assert word not in masked, (word, masked)
    assert problems.PATH in masked
    assert masked.endswith("just now") if not quoted else masked.startswith("[Errno 13] Permission denied")


def test_a_home_folder_whose_name_holds_a_space_is_swapped_before_the_path_rule_runs():
    home = "C:\\Users\\Some Person"
    error = FileNotFoundError(2, "No such file or directory", home + "\\Documents\\Private letters\\a referral.pdf")
    masked = problems.Masker(folders=((home, problems.HOME),))(str(error))
    for word in ("Some", "Person", "Private", "referral"):
        assert word not in masked, (word, masked)
    assert masked.startswith("[Errno 2] No such file or directory")


def test_the_known_folders_are_named_and_what_is_under_them_masked(home):
    ws, _cfg, _name = home
    # Whole paths of this computer: with its drive on Windows, and its own separator.
    top = "C:" if WINDOWS else ""
    source, backup, synced = (
        str(Path(top + place))
        for place in ("/srv/shared/Team folder", "/Volumes/Backup Disk/Copies", "/srv/sync/Synced Work")
    )
    found = dict(problems.known_folders(ws, _with_folders(ws, source, backup, synced)))
    assert found[source] == problems.SOURCE and found[backup] == problems.BACKUP and found[synced] == problems.SYNC
    assert found[str(ws.root)] == problems.WORKSPACE
    hide = problems.Masker(folders=tuple(found.items()))
    for folder, label in ((source, "<source>"), (backup, "<backup>"), (synced, "<sync>")):
        masked = hide(f"Couldn't read {folder}{os.sep}Private plan for it.docx today")
        assert masked == f"Couldn't read {label}{os.sep}{problems.PATH} today", masked
    assert hide(f"wrote {ws.root}") == "wrote <workspace>"


def test_a_known_folder_under_a_name_that_looks_like_an_address_is_still_named():
    folder = "/Users/sam@example.com/Library/Thimbleby"
    hide = problems.Masker(folders=((folder, problems.WORKSPACE),))
    assert hide(f"wrote {folder}") == "wrote <workspace>"
    assert (
        hide(f"wrote {folder}/data, sent to sam@example.com") == f"wrote <workspace>/{problems.PATH}, sent to <address>"
    )


def _with_folders(ws, source: str, backup: str, synced: str):
    import yaml

    (ws.config_dir / "watch.yaml").write_text(
        yaml.safe_dump({"sources": [{"id": "team", "connector": "folder", "settings": {"path": source}}]}),
        encoding="utf-8",
    )
    storage = ws.config_dir / "storage.yaml"
    data = yaml.safe_load(storage.read_text(encoding="utf-8")) if storage.exists() else {}
    data = data or {}
    data.setdefault("backups", {})["targets"] = [{"path": backup}]
    data.setdefault("sync", {})["folder"] = synced
    storage.write_text(yaml.safe_dump(data), encoding="utf-8")
    return ws.config(env={})


def test_the_reports_details_hold_no_part_of_a_path_with_a_space():
    from engine import report_send

    try:
        raise PermissionError(13, "Permission denied", WIN_WORK)
    except PermissionError as err:
        out = report_send.details_text(f"2026-01-01 ERROR engine.x: write failed for {MAC_DOCS}", error=err)
    for word in _PRIVATE_WORDS:
        assert word not in out, (word, out)


# --- an error's type and a KeyError's key (S-1840) ------------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "sqlite3.OperationalError: database is locked",
        "engine.storage.store.StoreError: the store is closed",
        "json.decoder.JSONDecodeError: Expecting value: line 1 column 1 (char 0)",
        "httpx.ConnectTimeout: timed out",
        "KeyError: 'threadId'",
    ],
)
def test_an_errors_type_and_a_missing_key_stay_readable(line):
    assert problems.mask(line) == line


def test_the_reports_hints_say_what_it_carries_and_never_promise_the_services_own_words():
    """A problem line holds the error's kind and status, never the service's words (S-1842): the texts that describe
    it say so, where the person decides whether to include it and in the setting that bounds it."""
    from pathlib import Path

    from engine.config.schema import UiFile

    words = json.loads((Path(__file__).parent.parent / "web/src/wording/en.json").read_text(encoding="utf-8"))
    for text in (
        words["report.include_hint"],
        words["feedback.problems_hint"],
        UiFile.model_fields["feedback_problem_days"].description or "",
    ):
        assert "the error the service gave" not in text and "service's error text" not in text, text
        assert "never the service's own words" in text, text
