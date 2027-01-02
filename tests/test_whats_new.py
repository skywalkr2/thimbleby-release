"""What's new after an upgrade (S-3233): the highlights are written once, in the changelog, and a workspace is told of
each version it has come to, once. The versions and highlights here are made up; the app's own are checked too."""

from __future__ import annotations

import json
import shutil

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.app import create_app
from api.whats_new_routes import build_whats_new_router
from engine import app_update, update_offer, whats_new
from engine.selfcheck.whats_new import check_whats_new
from engine.today_queue import _update_lines
from engine.workspace import init_workspace

PAGE = "https" + "://example.com/releases/v0.4.0"
CHANGES = """# Changelog

## 0.4.0 (unreleased)

### What's new

- **Lists are quicker.** They open at once,
  on any computer.
  ![A list that is open](web/public/whats-new/list.png)
- **A new view.** It shows a month.

### Good to know

- **Not a highlight.** It stays out of the page.

## 0.3.0 (2026-12-01)

Only small repairs.

## 0.2.0 (2026-11-01)

### What's new

- **The first one.** It does a thing.

## 0.1.0 (2026-10-01)

- **The start.** Nothing was new yet.
"""


@pytest.fixture
def at(monkeypatch):
    """Run the app as a version, with the made-up changelog's highlights."""
    found = tuple(json.loads(whats_new.build(CHANGES)))
    monkeypatch.setattr(whats_new, "releases", lambda: found)

    def run(version: str) -> None:
        monkeypatch.setattr(update_offer, "current_version", lambda: version)

    return run


def older(tmp_path, at, version="0.1.0"):
    """A workspace made by a version from before this page: it has no file that says what was seen."""
    at(version)
    ws = init_workspace(tmp_path / "ws", git=False)
    (ws.private_dir / whats_new.STATE_FILE).unlink()
    return ws


def shown(ws) -> list[str]:
    return [release["version"] for release in whats_new.unseen(ws)]


def opened(ws):
    cfg = ws.config(env={})
    client = TestClient(create_app(ws, cfg, "t", start_worker=False))
    client.headers["Authorization"] = "Bearer t"
    return client


def updated_rows(client) -> list[dict]:
    return [row for row in client.get("/api/today/queue").json() if row["kind"] == "updated"]


# ---- written once, in the changelog ------------------------------------------------------------------------------


def test_the_highlights_are_read_from_the_changelog_and_nothing_else_of_it_is():
    newest, older_one = json.loads(whats_new.build(CHANGES))
    assert (newest["version"], newest["date"]) == ("0.4.0", None)  # not out, so it has no day
    assert newest["highlights"] == [
        {
            "title": "Lists are quicker",
            "words": "They open at once, on any computer.",
            "picture": {"shows": "A list that is open", "file": "whats-new/list.png"},
        },
        {"title": "A new view", "words": "It shows a month.", "picture": None},
    ]
    assert (older_one["version"], older_one["date"]) == ("0.2.0", "2026-11-01")


def test_the_app_ships_what_the_changelog_says_and_the_check_refuses_a_stale_file(tmp_path):
    assert check_whats_new() == []
    assert whats_new.releases()
    (tmp_path / "engine" / "defaults").mkdir(parents=True)
    shutil.copy(whats_new.REPO / whats_new.CHANGELOG, tmp_path)
    shutil.copy(whats_new.SHIPPED, tmp_path / "engine" / "defaults")
    assert check_whats_new(tmp_path) == []
    changelog = tmp_path / whats_new.CHANGELOG
    title = whats_new.releases()[0]["highlights"][0]["title"]
    changelog.write_text(changelog.read_text("utf-8").replace(title, "Another title", 1), "utf-8")
    assert ["stale" in str(f) for f in check_whats_new(tmp_path)] == [True]


@pytest.mark.parametrize(
    ("line", "said"),
    [
        ("- A line with no title.", "starts with its title in bold"),
        ("- **Only a title.**", "says nothing under its title"),
        (f"- **Long.** {'word ' * 60}", "240 is the most"),
        ("- **Marked.** It has `marks` in it.", "holds marks"),
        ("- **A picture.** It has one.\n  ![Shown](web/public/whats-new/gone.png)", "isn't at"),
        ("- **A picture.** It has one.\n  ![](web/public/whats-new/there.png)", "doesn't say what it shows"),
        ("- **A picture.** It has one.\n  ![Shown](docs/there.png)", "isn't at"),
        ("A paragraph.", "only highlights stand under"),
        ("", "no highlight"),
    ],
)
def test_a_highlight_that_breaks_the_form_is_refused(tmp_path, line, said):
    (tmp_path / "web" / "public" / "whats-new").mkdir(parents=True)
    (tmp_path / "web" / "public" / "whats-new" / "there.png").write_bytes(b"x")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "there.png").write_bytes(b"x")
    (tmp_path / whats_new.CHANGELOG).write_text(f"## 0.2.0 (2026-11-01)\n\n### What's new\n\n{line}\n", "utf-8")
    assert any(said in message for _, message in whats_new.problems(tmp_path))


def test_the_list_comes_first_in_its_section(tmp_path):
    text = "## 0.2.0 (2026-11-01)\n\nWords.\n\n### What's new\n\n- **One.** It is new.\n"
    (tmp_path / whats_new.CHANGELOG).write_text(text, "utf-8")
    assert [message for _, message in whats_new.problems(tmp_path)] == [
        '"### What\'s new" comes first in the section of 0.2.0'
    ]


# ---- who is shown what -------------------------------------------------------------------------------------------


def test_a_new_workspace_has_nothing_new(tmp_path, at):
    at("0.4.0")
    ws = init_workspace(tmp_path / "ws", git=False)
    client = opened(ws)
    assert client.get("/api/whats-new").json()["show"] == []
    assert updated_rows(client) == []


def test_an_upgrade_shows_each_version_skipped_once_newest_first(tmp_path, at):
    at("0.1.0")
    ws = init_workspace(tmp_path / "ws", git=False)
    at("0.4.0")
    client = opened(ws)
    look = client.get("/api/whats-new").json()
    assert [r["version"] for r in look["show"]] == ["0.4.0", "0.2.0"]
    # A new installer run by hand leaves no result of an update, and Today still says it, with the highlights' titles.
    [row] = updated_rows(client)
    assert (row["subject"], row["state"]) == ("0.4.0", "highlights")
    assert row["names"] == ["Lists are quicker", "A new view", "The first one"]
    assert client.post("/api/whats-new/seen").json() == {"ok": "seen"}
    after = opened(ws).get("/api/whats-new").json()  # the next start too
    assert after["show"] == [] and [r["version"] for r in after["all"]] == ["0.4.0", "0.2.0"]
    assert updated_rows(client) == []


def test_an_older_workspace_is_shown_the_running_version_alone(tmp_path, at):
    ws = older(tmp_path, at)
    at("0.4.0")
    whats_new.settle(ws)
    assert shown(ws) == ["0.4.0"]
    whats_new.mark_seen(ws)
    assert shown(ws) == []


@pytest.mark.parametrize("still_waiting", [True, False])
def test_an_older_workspace_the_app_updated_is_shown_all_since_the_version_it_came_from(tmp_path, at, still_waiting):
    """The app opens the workspace before it says that the update worked: until then the plan says where from."""
    ws = older(tmp_path, at)
    at("0.4.0")
    body = {"version": "0.4.0", "from": "0.1.0", "page": PAGE, "notes": []}
    name = app_update.PLAN_FILE if still_waiting else app_update.RESULT_FILE
    body = body if still_waiting else {**body, "status": "ok"}
    (ws.private_dir / name).write_text(json.dumps(body), "utf-8")
    whats_new.settle(ws)
    (ws.private_dir / name).unlink()
    assert shown(ws) == ["0.4.0", "0.2.0"]


def test_news_not_looked_at_yet_is_kept_when_the_next_version_comes(tmp_path, at):
    ws = older(tmp_path, at)
    at("0.2.0")
    whats_new.settle(ws)
    at("0.4.0")
    whats_new.settle(ws)
    assert shown(ws) == ["0.4.0", "0.2.0"]


def test_a_version_with_no_highlights_shows_nothing_and_counts_as_seen(tmp_path, at):
    ws = older(tmp_path, at)
    at("0.3.0")
    whats_new.settle(ws)
    assert shown(ws) == []
    assert json.loads((ws.private_dir / whats_new.STATE_FILE).read_text("utf-8")) == {"version": "0.3.0"}


def test_going_back_to_an_older_version_shows_nothing_then_or_when_the_newer_one_returns(tmp_path, at):
    at("0.4.0")
    ws = init_workspace(tmp_path / "ws", git=False)
    for version in ("0.2.0", "0.4.0"):
        at(version)
        whats_new.settle(ws)
        assert shown(ws) == []
        whats_new.mark_seen(ws)


def test_a_copy_that_cannot_tell_its_version_shows_nothing_and_keeps_what_was_seen(tmp_path, at):
    at("0.1.0")
    ws = init_workspace(tmp_path / "ws", git=False)
    at("0+unknown")
    whats_new.settle(ws)
    assert shown(ws) == []
    whats_new.mark_seen(ws)
    at("0.4.0")
    assert shown(ws) == ["0.4.0", "0.2.0"]


def test_a_damaged_file_is_read_as_none(tmp_path, at):
    at("0.4.0")
    ws = init_workspace(tmp_path / "ws", git=False)
    (ws.private_dir / whats_new.STATE_FILE).write_text('["0.4', "utf-8")
    assert shown(ws) == ["0.4.0"]


def test_a_hosted_install_shows_none_of_it(tmp_path, at):
    at("0.1.0")
    ws = init_workspace(tmp_path / "ws", git=False)
    at("0.4.0")
    client = opened(ws)
    cfg = ws.config(env={})
    cfg.server.mode = "hosted"
    hosted = FastAPI()
    hosted.include_router(build_whats_new_router(ws, None, cfg))
    assert TestClient(hosted).get("/api/whats-new").json() == {"show": [], "all": [], "page": None}
    assert _update_lines(ws, cfg) == []
    assert client.get("/api/whats-new").json()["show"]  # the same workspace, on a person's own computer


# ---- Today's line and the page of the release --------------------------------------------------------------------


def test_got_it_on_todays_line_marks_the_highlights_seen_too(tmp_path, at):
    at("0.1.0")
    ws = init_workspace(tmp_path / "ws", git=False)
    at("0.4.0")
    result = {"status": "ok", "version": "0.4.0", "from": "0.1.0", "page": PAGE, "notes": ["From the release"]}
    (ws.private_dir / app_update.RESULT_FILE).write_text(json.dumps(result), "utf-8")
    client = opened(ws)
    [row] = updated_rows(client)  # one line, not one for the update and one for its highlights
    assert row["names"][0] == "Lists are quicker"
    assert client.get("/api/whats-new").json()["page"] == PAGE
    assert client.post("/api/update/updated/seen").json() == {"ok": "updated"}
    assert updated_rows(client) == [] and client.get("/api/whats-new").json()["show"] == []


def test_the_release_page_is_the_running_versions_or_none(tmp_path, at):
    at("0.4.0")
    ws = init_workspace(tmp_path / "ws", git=False)
    assert whats_new.page(ws) is None
    kept = {"found": {"version": "0.4.0", "page": PAGE}}
    (ws.private_dir / update_offer.STATE_FILE).write_text(json.dumps(kept), "utf-8")
    assert whats_new.page(ws) == PAGE  # the last look found this version before it was installed by hand
    at("0.3.0")
    assert whats_new.page(ws) is None


@pytest.mark.parametrize("secret", [None, "a-key-made-up-for-this-test"])
def test_a_restored_workspace_shows_only_what_is_newer_than_what_its_person_had_seen(tmp_path, at, secret):
    from engine import backup

    def copy_of(ws, name):
        (tmp_path / name).mkdir()
        backup._write_copy(ws, tmp_path / name, "2026-12-01", secret, 3)
        [made] = (tmp_path / name).iterdir()
        return backup.restore_backup(made, tmp_path / f"{name}-restored", secret).workspace

    at("0.4.0")
    ws = init_workspace(tmp_path / "ws", git=False)
    assert shown(copy_of(ws, "same")) == [], "read before the backup, so it isn't news after it"
    at("0.2.0")
    earlier = init_workspace(tmp_path / "earlier", git=False)
    held = copy_of(earlier, "held")
    at("0.4.0")
    assert shown(held) == ["0.4.0"], "a version that came after the backup is news"
    # A copy that names a version after this one, or none, says nothing.
    whats_new.carry_over(held, "9.0.0")
    whats_new.carry_over(held, None)
    whats_new.carry_over(held, "9" * 5000)  # too long a number to read never stops the restore
    assert shown(held) == ["0.4.0"]
