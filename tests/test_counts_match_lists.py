"""S-1059: every count on screen is the length of the list it opens. Each badge below is compared with the rows its
own screen's API lists, counted the way that screen counts them, for the whole and for each side, in a workspace
that holds every state a row can be in, and again once nothing waits.

The badges (each opens the screen named):
- the menu's To-dos badge (`/api/waiting` `open`) and Open items' counted tabs: every open to-do, paused and waiting
  on others included (S-1242), plus every open question put to the person; a question the person sent is under Asked
  by you, which has no count (S-1663);
- the menu's Follow-ups badge (`followups`): the questions and to-dos ready to send, in To send;
- the menu's What changed badge (`changed`): the changes that came since the list was last shown (the `new` view);
- the menu's Handled badge (`handled`): the rows of the Handled screen's two lists that came after the screen was last
  opened, compared below under all sides and each side, never opened, opened part way and opened last, and for a list
  longer than one page (the API lists every row; the screen pages them);
- Today's count and its empty card: one function in the web (`useTodayCount`), compared with the rows of Today's list,
  nonempty and empty, in `web/src/components/TodayStateMachine.test.tsx`.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from engine import sides
from engine import waiting as engine_waiting
from engine.config import load_config
from engine.storage import Store, WriteContext
from engine.workspace import init_workspace
from tests.conftest import DEMO_B, fixture_records
from tests.test_handled import SHOP_LIST, SHOP_LIST_TWO, code_mail, promo, subject_of
from tests.test_set_aside import mail

_TEST = WriteContext(actor="pm", trust="trusted", op="test.counts")
PEOPLE = fixture_records(DEMO_B, "person")
ME = next(p for p in PEOPLE if p["id"] == "PER-1")["id"]
OTHER = next(p for p in PEOPLE if p["id"] != ME)["id"]
TOKEN = "counts-token"


@pytest.fixture
def app(tmp_path):
    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    sides.set_business(ws, store, cfg, "Second Side Example", kind="business")
    sides.set_business(ws, store, cfg, "Third Side Example", kind="business")
    store.close()
    cfg = ws.config(env={})  # read again, with the sides just added
    created = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(created, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield ws, cfg, created.state.store, client


def waiting(client, screen: str):
    found = client.get("/api/waiting").json()[screen]
    return found["total"], {s["side"]: s["count"] for s in found["sides"]}


def under(rows, side: str) -> int:
    """How many rows show under a side's tab: that side's and those on no side."""
    return sum(1 for r in rows if r["side"] in (None, side))


def fill(store, cfg):
    """Every state a to-do, a question and a change can be in, on each side and on none."""
    view = store.read()
    projects = [p.id for p in view.list("project") if sides.side_of_project(view, cfg, p.id)]
    assert len({sides.side_of_project(view, cfg, p) for p in projects}) >= 2, "two sides each with a project"
    a = projects[0]
    b = next(p for p in projects if sides.side_of_project(view, cfg, p) != sides.side_of_project(view, cfg, a))
    held = {"waiting_for": "the holiday", "since": (datetime.now(UTC) - timedelta(days=1)).date().isoformat()}
    with store.transaction() as tx:
        mine = [{"person": ME}]
        for text, owners, project, more in [
            ("Mine on the first side", mine, a, {}),
            ("Mine on the second side", mine, b, {}),
            ("Mine on no project", mine, None, {}),
            ("Theirs on the first side", [{"person": OTHER}], a, {}),
            ("Mine and on hold", mine, a, {"on_hold": held}),
            ("Mine and overdue", mine, b, {"due": "2020-01-01"}),
            ("Mine and done", mine, a, {"status": "done"}),
            ("Mine and dropped", mine, b, {"status": "dropped"}),
        ]:
            tx.create("action", {"text": text, "owners": owners, "project": project, **more}, _TEST)
        tx.create("action", {"text": "Nobody yet", "owners": [], "project": a, "status": "held"}, _TEST)
        for title, to, projects_of, status in [
            ("Put to me on the first side", ME, [a], "open"),
            ("Put to me on the second side", ME, [b], "open"),
            ("Put to me, answered", ME, [a], "answered"),
            ("Put to someone else", OTHER, [b], "open"),
        ]:
            tx.create(
                "question",
                {"to": to, "title": title, "kind": "decision", "projects": projects_of, "status": status},
                _TEST,
            )


def test_the_to_dos_badge_is_the_length_of_the_list_it_opens_for_all_and_for_each_side(app):
    ws, cfg, store, client = app
    fill(store, cfg)
    shown = client.get("/api/open-items").json()
    rows = [{"side": a["side"]} for a in shown["actions"]] + [
        {"side": q["side"]} for q in shown["questions"] if q["yours"]
    ]
    total, by_side = waiting(client, "open")
    assert total == len(rows) > 0
    assert set(by_side) and all(count == under(rows, side) for side, count in by_side.items())
    # Paused and someone else's rows are in the number; finished and dropped ones are not.
    texts = {a["text"] for a in shown["actions"]}
    assert {"Mine and on hold", "Theirs on the first side"} <= texts
    assert texts.isdisjoint({"Mine and done", "Mine and dropped"})
    # A question put to someone else is listed (Asked by you) and not counted.
    asked = [q for q in shown["questions"] if not q["yours"]]
    assert "Put to someone else" in {q["title"] for q in asked}
    assert not {"Put to me on the first side", "Put to me on the second side"} & {q["title"] for q in asked}


def test_the_follow_ups_badge_is_the_length_of_the_to_send_list(app):
    ws, cfg, store, client = app
    fill(store, cfg)
    with store.transaction() as tx:
        for title in ("Ask about the proof", "Ask about the cover"):
            tx.create("question", {"to": OTHER, "title": title, "kind": "question", "status": "open"}, _TEST)
    sections = [s for s in client.get("/api/followups").json() if not s["is_pm"]]
    rows = [{"side": q["side"]} for s in sections for q in s["questions"] if q["status"] == "open"] + [
        {"side": a["side"]} for s in sections for a in s["actions"] if a["to_send"]
    ]
    total, by_side = waiting(client, "followups")
    assert total == len(rows)
    assert all(count == under(rows, side) for side, count in by_side.items())


def test_the_what_changed_badge_is_the_length_of_the_list_that_is_new(app):
    ws, cfg, store, client = app
    with store.transaction() as tx:
        for i, reviewed in enumerate((False, True, False)):
            req = tx.create(
                "request",
                {"task": "extract", "origin": "input", "state": "review", "created_at": datetime.now(UTC).isoformat()},
                _TEST,
            )
            cs = tx.create(
                "changeset",
                {
                    "request": req.id,
                    "summary": f"Change {i}",
                    "ops": [
                        {
                            "index": 0,
                            "op": {"op": "action.add", "text": f"Task {i}"},
                            "status": "applied",
                            "group": "g",
                            "records": [],
                        }
                    ],
                    "status": "applied",
                    "trust": "untrusted",
                    "reviewed": reviewed,
                    "created_at": datetime.now(UTC).isoformat(),
                },
                _TEST,
            )
            tx.update("request", req.id, {"changeset": cs.id}, _TEST, read_version=req.version)
    rows = [c for c in client.get("/api/changes").json() if "new" in c["views"]]
    total, _ = waiting(client, "changed")
    assert total == len(rows)


def test_every_badge_is_zero_when_its_list_is_empty_and_never_more_than_nothing(app):
    """Everything settled: the lists are empty, and so is each number the screens show beside them."""
    ws, cfg, store, client = app
    with store.transaction() as tx:
        for a in tx.list("action"):
            if a.data["status"] in ("open", "held"):
                tx.update("action", a.id, {"status": "dropped"}, _TEST, read_version=a.version)
        for q in tx.list("question"):
            if q.data["status"] == "open":
                tx.update("question", q.id, {"status": "answered", "answer": "Done."}, _TEST, read_version=q.version)
    shown = client.get("/api/open-items").json()
    assert not [a for a in shown["actions"] if a["needs_you"]] and not [
        q for q in shown["questions"] if q["state"] == "yours"
    ]
    sections = [s for s in client.get("/api/followups").json() if not s["is_pm"]]
    assert not [q for s in sections for q in s["questions"] if q["status"] == "open"]
    assert not [a for s in sections for a in s["actions"] if a["to_send"]]
    # Every badge the endpoint carries, not only the two lists above: what changed and Handled hold nothing either.
    every = client.get("/api/waiting").json()
    assert set(every) == {"changed", "followups", "open", "handled", "people"}
    for screen in every:
        total, by_side = waiting(client, screen)
        assert total == 0 and set(by_side.values()) <= {0}, screen


# ---- Handled for you ----------------------------------------------------------------------------------------------

_READ = ("Lunch is moved", "Your statement is ready")


@pytest.fixture
def handled_app(tmp_path):
    """A workspace of two sides and four watched sources, one serving each side, one serving both and one serving none,
    with mail set aside and mail read with nothing to do from each, and more than one page of one source's."""
    import yaml

    from engine.dispatcher import process
    from engine.watch import refresh
    from tests.test_pipeline import answers

    ws = init_workspace(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    store = Store(ws.db_path, cfg=cfg)
    first = sides.set_business(ws, store, cfg, "Second Side Example", kind="business").project
    second = sides.set_business(ws, store, cfg, "Third Side Example", kind="business").project
    store.close()
    served = {"one": [first], "two": [second], "both": [first, second], "none": []}
    sources = []
    for name, on in served.items():
        items = [
            mail(f"{name}-lunch", "colleague@work.example.com", subject=f"{name} Lunch is moved", hours=5),
            mail(f"{name}-bill", "power@bills.example.com", subject=f"{name} Your statement is ready", hours=6),
            code_mail(len(sources) + 1) | {"key": f"{name}-code", "title": f"{name} Your verification code"},
        ]
        items += [
            promo(f"{name}-sale-{n}", SHOP_LIST if n % 2 else SHOP_LIST_TWO, n + 2)
            for n in range(7 if name == "one" else 2)
        ]
        sources.append(
            {
                "id": name,
                "connector": "fake",
                "label": name,
                "first_run": "all",
                "sides": on,
                "settings": {"items": items},
            }
        )
    (ws.config_dir / "watch.yaml").write_text(
        yaml.safe_dump({"version": 1, "sources": sources, "sorting": "rules"}), encoding="utf-8"
    )
    ui = ws.config_dir / "ui.yaml"
    ui.write_text(
        ui.read_text(encoding="utf-8") + "\nhandled_rows_shown: 5   # the smallest page, so the longer list pages\n",
        encoding="utf-8",
    )
    cfg = load_config(ws.config_dir, env={})
    store = Store(ws.db_path, cfg=cfg)
    base = datetime.now(UTC).replace(microsecond=0)
    for step, source in enumerate(sources):
        # Each source is read a little later than the one before, so the rows were handled at different moments.
        now = base + timedelta(minutes=10 * step)
        result = refresh(ws, store, cfg, source["id"], now)
        answers({"summary": "Nothing needs recording.", "ops": []})
        from engine.ai.router import Router

        for request in result.new:
            if subject_of(store, request).endswith(_READ):
                process(ws, store, cfg, Router(cfg, store, env={}), request, now=now)
    store.close()
    created = create_app(ws, cfg, TOKEN, ui_dist=ws.root / "no-ui", start_worker=False)
    with TestClient(created, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        yield ws, cfg, created.state.store, client
    from engine.ai.adapters.stub import set_responder

    set_responder(None)


def handled_rows(client, side: str | None = None) -> list[dict]:
    """Every row of both Handled lists, as the screen's API gives them (all pages), under a side or under all."""
    rows = []
    for tab in ("set_aside", "read"):
        shown = client.get("/api/handled", params={"tab": tab, **({"side": side} if side else {})}).json()
        rows += [i for g in shown["groups"] for i in g["items"]]
    return rows


def handled_badge(client):
    found = client.get("/api/waiting").json()["handled"]
    return found["total"], {s["side"]: s["count"] for s in found["sides"]}


def moments(ws, cfg, store) -> dict[str, datetime]:
    """When each row was handled, by id, from the function the screen's list and the badge both read the rows with."""
    from engine import handled

    found = {}
    for tab in handled.TABS:
        for row in handled.rows(ws, store, cfg, tab, datetime.now(UTC)):
            found[row["id"]] = stamp(row["handled_at"])
    return found


def stamp(value):
    return datetime.fromisoformat(str(value).replace("Z", "+00:00")).astimezone(UTC)


def test_the_handled_badge_is_the_new_rows_of_the_lists_it_opens_for_all_and_for_each_side(handled_app):
    ws, cfg, store, client = handled_app
    everything = handled_rows(client)
    assert {r["tab"] for r in everything} >= {"set_aside", "read"} and len(everything) > 10
    view = store.read()
    held = sides.side_ids(view, cfg)
    at = moments(ws, cfg, store)
    assert {r["id"] for r in everything} <= set(at)
    stamps = sorted(set(at.values()))
    assert len(stamps) > 2, "rows handled at different moments, so a mark can fall between them"
    # Never opened, opened part way through them, and opened after the last one.
    for since in (None, stamps[len(stamps) // 2], stamps[-1] + timedelta(seconds=1)):
        if since is not None:
            engine_waiting.mark_looked(store, cfg, "handled", since)
        total, by_side = handled_badge(client)
        if since is None:
            assert set(by_side) >= set(held), "every side has its own count while all of it is new"
        for side in (None, *held, sides.UNASSIGNED):
            eligible = [r for r in handled_rows(client, side) if since is None or at[r["id"]] > since]
            if side is None:
                assert total == len(eligible), f"all sides, since {since}"
            elif side in by_side:
                assert by_side[side] == len(eligible), f"{side}, since {since}"
            else:
                # A side with nothing new has no entry, and no row under it.
                assert not eligible, f"{side}, since {since}"
        assert total > 0 or since == stamps[-1] + timedelta(seconds=1)
    assert handled_badge(client)[0] == 0


def test_the_handled_badge_counts_every_page_of_a_list_longer_than_a_page_and_never_a_page(handled_app):
    ws, cfg, store, client = handled_app
    page = client.get("/api/handled", params={"tab": "set_aside"}).json()["page_rows"]
    groups = client.get("/api/handled", params={"tab": "set_aside"}).json()["groups"]
    assert max(g["count"] for g in groups) > page, "one group runs past its first page"
    # The screen shows `page_rows` of a group and the rest behind Show more; the badge is the rows of all pages.
    listed = len(handled_rows(client))
    assert handled_badge(client)[0] == listed > page


def test_the_handled_badge_is_zero_when_nothing_was_handled_and_when_all_of_it_was_seen(tmp_path):
    from engine.workspace import init_workspace as init

    ws = init(tmp_path / "ws", template=DEMO_B, git=False)
    cfg = ws.config(env={})
    created = create_app(ws, cfg, TOKEN, ui_dist=tmp_path / "no-ui", start_worker=False)
    with TestClient(created, headers={"Authorization": f"Bearer {TOKEN}"}) as client:
        assert handled_rows(client) == []
        assert handled_badge(client) == (0, {})


def test_the_handled_badge_names_the_list_that_holds_its_rows_and_each_side_counts_its_own(handled_app):
    """Following the badge opens the first list with new rows (Set aside, then Read); with one side chosen the count and
    the list are that side's own, and two sides hold different totals."""
    ws, cfg, store, client = handled_app
    held = sides.side_ids(store.read(), cfg)
    at = moments(ws, cfg, store)
    stamps = sorted(set(at.values()))
    # Never opened, then opened after every Set aside row but before the last Read ones: the badge then points to Read.
    tab_of = {r["id"]: r["tab"] for r in handled_rows(client)}
    for since in (None, stamps[len(stamps) // 2]):
        if since is not None:
            engine_waiting.mark_looked(store, cfg, "handled", since)
        found = client.get("/api/waiting").json()["handled"]
        rows = [r for r in handled_rows(client) if since is None or at[r["id"]] > since]
        assert found["total"] == len(rows)
        first = next((t for t in ("set_aside", "read") if any(tab_of[r["id"]] == t for r in rows)), None)
        assert found["tab"] == first, f"all sides, since {since}"
        totals = {}
        for entry in found["sides"]:
            if entry["side"] not in held:
                continue
            own = [r for r in handled_rows(client, entry["side"]) if since is None or at[r["id"]] > since]
            assert entry["count"] == len(own), f"{entry['side']}, since {since}"
            assert entry["tab"] == next(
                (t for t in ("set_aside", "read") if any(tab_of[r["id"]] == t for r in own)), None
            )
            totals[entry["side"]] = entry["count"]
        if since is None:
            assert len(set(totals.values())) > 1, "the two sides hold different totals"
    assert client.get("/api/waiting").json()["changed"]["tab"] is None


def test_one_new_set_aside_row_and_one_new_read_row_are_two_on_the_badge_and_one_on_each_tab(handled_app):
    """The badge is the total of new rows across both lists; the count says how many of them each list holds, for all
    sides, for each side and for each view, and the numbers always add up to the total."""
    from api.waiting_routes import counted

    held = ["side-a", "side-b"]
    one_each = [
        engine_waiting.Thing("side-a", (), True, "set_aside"),
        engine_waiting.Thing("side-a", (), True, "read"),
    ]
    found = counted(one_each, held)
    assert found.total == 2 and found.tab == "set_aside"
    assert found.tabs == {"set_aside": 1, "read": 1}
    own = next(s for s in found.sides if s.side == "side-a")
    other = next(s for s in found.sides if s.side == "side-b")
    assert own.count == 2 and own.tabs == {"set_aside": 1, "read": 1}
    assert other.count == 0 and other.tabs == {}
    # Two on one list: that list alone says two.
    assert counted(one_each[1:] * 2, held).tabs == {"read": 2}
    ws, cfg, store, client = handled_app
    at = moments(ws, cfg, store)
    newest = sorted(at.values())
    # Every state of the fixture: the per-list numbers add up to the total, never more or less.
    for since in (None, newest[-1] + timedelta(seconds=1)):
        if since is not None:
            engine_waiting.mark_looked(store, cfg, "handled", since)
        found = client.get("/api/waiting").json()["handled"]
        assert sum(found["tabs"].values()) == found["total"]
        for entry in found["sides"] + found["views"]:
            assert sum(entry["tabs"].values()) == entry["count"]
