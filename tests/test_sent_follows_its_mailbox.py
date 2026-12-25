"""A mailbox and the connection that reads its sent folder are one mailbox (design 6.33): the sent folder takes its
side, privacy, sign-in and being on from the mailbox, both take a new password in one save, and removing the mailbox
removes both with one Undo. Connections made before are joined to their mailbox when that is certain. Every server is
a stand-in."""

import pytest

from engine import watch
from engine.config import load_config
from engine.config.yaml_edit import set_key
from tests.test_calendar_mail import N
from tests.test_sent_folder import LISTING, connect, stand_in
from tests.test_setup import client, make
from tests.test_sign_in_sources import signing  # noqa: F401

SETTINGS = {"host": N["mail_host"], "user": N["mail_user"], "password": "env:MAIL_PASSWORD"}


class Box:
    """One workspace with its routes, and what the settings say now."""

    def __init__(self, tmp_path, monkeypatch, *, listing=LISTING):
        stand_in(monkeypatch, listing)
        self.ws, self.cfg, self.store = make(tmp_path)
        self.http, self.api = client(self.ws, self.cfg, self.store)
        self.me = self.cfg.workspace.user.person

    def config(self):
        return load_config(self.ws.config_dir, env={})

    def source(self, source_id):
        return next((s for s in self.config().watch.sources if s.id == source_id), None)

    def fingerprint(self):
        return self.http.get(f"{self.api}/settings").json()["fingerprint"]

    def view(self, source_id):
        return next((s for s in self.http.get(f"{self.api}/watch").json() if s["id"] == source_id), None)

    def change(self, source_id, **body):
        return self.http.post(f"{self.api}/watch/sources/{source_id}", json={**body, "fingerprint": self.fingerprint()})

    def remove(self, source_id, **body):
        return self.http.post(
            f"{self.api}/watch/sources/{source_id}/remove", json={**body, "fingerprint": self.fingerprint()}
        )

    def written(self, *sources):
        """The settings as an earlier version, or the person by hand, left them in the file."""
        path = self.ws.config_dir / "watch.yaml"
        path.write_text(set_key(path.read_text(encoding="utf-8"), ["sources"], list(sources)), encoding="utf-8")

    def level(self, source_id):
        cfg = self.config()
        return watch.data_level_of(cfg, next(s for s in cfg.watch.sources if s.id == source_id))


@pytest.fixture
def box(tmp_path, monkeypatch):
    return Box(tmp_path, monkeypatch)


@pytest.fixture
def both(box):
    """A mailbox connected the way the screen does it, with the sent folder the app started beside it."""
    connect(box.http, box.api)
    box.sent = next(s.id for s in box.config().watch.sources if s.settings.get("folder") == "Sent Items")
    return box


def a_side(box):
    return next(e.project for e in box.config().workspace.project.sides) if box.config().workspace.project.sides else ""


def mailbox(**more):
    return {"id": "post", "connector": "mailbox", "label": "Post", "settings": dict(SETTINGS), **more}


def sent(box, **more):
    return {
        "id": "post-sent",
        "connector": "mailbox",
        "label": "Post (Sent Items)",
        "author": box.me,
        "settings": {**SETTINGS, "folder": "Sent Items"},
        **more,
    }


def test_the_sent_folder_names_its_mailbox_and_is_as_private_as_it(both):
    assert both.view(both.sent)["mailbox"] == "work-mail"
    changed = both.change("work-mail", data_level="restricted")
    assert changed.status_code == 200, changed.text
    assert both.level("work-mail") == both.level(both.sent) == "restricted"
    lower = both.change("work-mail", data_level="open")
    assert lower.status_code == 200 and both.level(both.sent) == "open"


def test_the_side_given_to_the_mailbox_is_the_sent_folders_too(both):
    made = both.http.post(f"{both.api}/setup/work", json={"name": "Sideline", "kind": "business"})
    side = a_side(both) or both.config().workspace.project.personal
    assert side, made.text
    changed = both.change("work-mail", sides=[side])
    assert changed.status_code == 200, changed.text
    assert both.source(both.sent).sides == [side]
    # The person may untick it again, and that reaches the sent folder too.
    assert both.change("work-mail", sides=[]).status_code == 200
    assert both.source(both.sent).sides == []


def test_what_the_sent_folder_takes_from_its_mailbox_is_changed_there_and_the_refusal_says_so(both):
    refused = both.change(both.sent, data_level="open")
    assert refused.status_code == 400 and "Work mail" in refused.json()["detail"]
    assert both.level(both.sent) == both.level("work-mail")
    named = both.change(both.sent, label="What I sent")  # its name is its own
    assert named.status_code == 200 and both.source(both.sent).label == "What I sent"


def test_a_new_password_reaches_both_in_one_save_whichever_it_is_given_on(both):
    for source_id, secret in (("work-mail", "first-made-up"), (both.sent, "second-made-up")):
        before = both.source("work-mail").settings["password"]
        saved = both.change(source_id, secrets={"password": secret})
        assert saved.status_code == 200, saved.text
        now = both.source("work-mail").settings["password"]
        assert now != before and both.source(both.sent).settings["password"] == now
        assert secret not in saved.text
        # One Undo takes both back.
        assert [c["key"] for c in saved.json()["changes"]] == ["watch.sources"]


def test_both_are_read_at_once_after_a_new_password(both, monkeypatch):
    asked = []
    from engine.worker import Worker

    monkeypatch.setattr(Worker, "read_sources_now", lambda self, changed=(): asked.append(sorted(changed)))
    assert both.change("work-mail", secrets={"password": "made-up"}).status_code == 200
    assert asked == [sorted(["work-mail", both.sent])]


def test_a_changed_source_is_read_at_the_next_pass_though_its_turn_is_later(tmp_path, monkeypatch):
    from engine import worker as workers

    ws, cfg, store = make(tmp_path)
    one = next(s.id for s in cfg.watch.sources if s.enabled)
    w = workers.Worker(ws, store, cfg, workers.Events())
    read = []
    monkeypatch.setattr(workers.Worker, "_read_source", lambda self, source, now: read.append(source))
    monkeypatch.setattr(watch, "due", lambda *a: [])
    w.run_due_watches()
    assert read == []
    w.read_sources_now([one, "removed-since"])
    w.run_due_watches()
    w.run_due_watches()
    assert read == [one]  # once


def test_turning_the_mailbox_off_and_on_does_the_same_to_its_sent_folder(both):
    assert both.change("work-mail", enabled=False).status_code == 200
    assert not both.source(both.sent).enabled
    alone = both.change(both.sent, enabled=True)
    assert alone.status_code == 400 and "Work mail" in alone.json()["detail"]
    assert both.change("work-mail", enabled=True).status_code == 200
    assert both.source(both.sent).enabled
    # The sent folder can still be turned off alone.
    assert both.change(both.sent, enabled=False).status_code == 200
    assert both.source("work-mail").enabled and not both.source(both.sent).enabled


def test_removing_the_mailbox_removes_its_sent_folder_and_one_undo_brings_both_back(both):
    done = both.remove("work-mail")
    assert done.status_code == 200, done.text
    assert both.source("work-mail") is None and both.source(both.sent) is None
    change = done.json()["changes"][0]
    undone = both.http.post(
        f"{both.api}/settings",
        json={"changes": {change["key"]: change["before"]}, "reset": [], "fingerprint": done.json()["fingerprint"]},
    )
    assert undone.status_code == 200, undone.text
    assert both.source("work-mail") is not None and both.source(both.sent).mailbox == "work-mail"


def test_only_the_sent_folder_can_be_removed_and_its_mailbox_keeps_its_password(both):
    assert both.change("work-mail", secrets={"password": "made-up"}).status_code == 200
    kept = both.source("work-mail").settings["password"]
    done = both.remove(both.sent)
    assert done.status_code == 200, done.text
    assert both.source(both.sent) is None and both.source("work-mail").settings["password"] == kept
    assert not both.view("work-mail")["problem"]


def test_the_app_asks_before_removing_both_deletes_the_password_they_share(both):
    path = both.ws.config_dir / "storage.yaml"
    held = path.read_text(encoding="utf-8") if path.exists() else ""
    path.write_text(set_key(held, ["kept_secrets", "undo_grace_minutes"], 0), encoding="utf-8")
    both.http, both.api = client(both.ws, both.config(), both.store)
    assert both.change("work-mail", secrets={"password": "made-up"}).status_code == 200
    assert both.view("work-mail")["removal_deletes_sign_in"] is True
    assert both.view(both.sent)["removal_deletes_sign_in"] is False
    assert both.remove("work-mail").status_code == 428
    assert both.source(both.sent) is not None  # nothing went without the yes
    assert both.remove("work-mail", delete_sign_in=True).status_code == 200


def test_a_sent_folder_added_later_is_the_same_part_as_one_added_on_connecting(tmp_path, monkeypatch):
    first = Box(tmp_path / "first", monkeypatch)
    connect(first.http, first.api)
    later = Box(tmp_path / "later", monkeypatch, listing=[LISTING[0]])
    connect(later.http, later.api)
    assert later.change("work-mail", data_level="restricted").status_code == 200
    stand_in(monkeypatch)
    added = later.http.post(
        f"{later.api}/watch/work-mail/sent-folder", json={"folder": "Sent Items", "fingerprint": later.fingerprint()}
    )
    assert added.status_code == 200, added.text
    one, two = (
        next(s for s in b.config().watch.sources if s.settings.get("folder") == "Sent Items").model_dump()
        for b in (first, later)
    )
    assert two.pop("data_level") == "restricted" and one.pop("data_level") is None
    assert one == two and one["mailbox"] == "work-mail" and one["role"] == "sent"


def test_a_sign_in_starts_the_sent_mail_as_a_part_of_the_accounts_mailbox(signing):  # noqa: F811
    from tests.test_sign_in_sources import READING_SENT, _app, _sent, _with_sources, sign_in
    from tests.test_sign_in_sources import sources as listed

    ws, cfg, store, _ = signing
    store.close()
    _with_sources(ws, READING_SENT)
    c, api = _app(ws, cfg)
    sign_in(c, api)
    (inbox,) = [s for s in listed(ws) if s["label"] == "Your inbox"]
    (own,) = _sent(ws)
    assert own["mailbox"] == inbox["id"] and own["role"] == "sent" and own["author"] == cfg.workspace.user.person
    body = {"data_level": "restricted", "fingerprint": c.get(f"{api}/settings").json()["fingerprint"]}
    changed = c.post(f"{api}/watch/sources/{inbox['id']}", json=body)
    assert changed.status_code == 200, changed.text
    assert _sent(ws)[0]["data_level"] == "restricted"
    # The mailbox goes with its sent mail.
    gone = c.post(f"{api}/watch/sources/{inbox['id']}/remove", json={"fingerprint": changed.json()["fingerprint"]})
    assert gone.status_code == 200, gone.text
    assert not [s for s in listed(ws) if s["connector"] == "p18/inbox"]


# ---- connections made before they could name their mailbox ----------------------------------------------------------


def test_a_sent_folder_connected_before_is_joined_to_its_mailbox(box):
    box.written(mailbox(data_level="restricted"), sent(box))
    joined = box.source("post-sent")
    assert joined.mailbox == "post" and box.level("post-sent") == "restricted"
    done = box.remove("post")
    assert done.status_code == 200, done.text
    assert box.source("post-sent") is None


def test_one_renamed_since_is_joined_by_the_sign_in_it_shares_and_the_next_save_keeps_it(box):
    box.written(mailbox(), sent(box, label="What I sent"))
    assert box.source("post-sent").mailbox == "post"
    assert box.change("post", label="Letters").status_code == 200
    assert "mailbox: post" in (box.ws.config_dir / "watch.yaml").read_text(encoding="utf-8").replace('"', "")


def test_one_that_may_belong_to_another_mailbox_is_left_alone_but_never_less_private(box):
    other = {**SETTINGS, "password": "env:OTHER_PASSWORD"}
    box.written(
        mailbox(data_level="restricted"),
        sent(box, label="What I sent", data_level="open", settings={**other, "folder": "Sent Items"}),
    )
    loose = box.source("post-sent")
    assert loose.mailbox is None and loose.settings["password"] == "env:OTHER_PASSWORD"
    assert box.level("post-sent") == "restricted"
    refused = box.change("post-sent", data_level="open")
    assert refused.status_code == 400 and box.level("post-sent") == "restricted"
    assert box.remove("post").status_code == 200 and box.source("post-sent") is not None


def test_another_persons_or_another_accounts_mailbox_and_a_folder_of_the_persons_own_choice_are_not_joined(box):
    elsewhere = {**SETTINGS, "user": "someone.else@example.com"}
    box.written(
        mailbox(data_level="restricted"),
        sent(box, id="elsewhere", label="Elsewhere", data_level="open", settings={**elsewhere, "folder": "Sent Items"}),
        sent(box, id="notes", label="Notes to me", settings={**SETTINGS, "folder": "Notes"}),
        sent(
            box,
            id="projects",
            label="Projects",
            author=None,
            data_level="open",
            settings={**SETTINGS, "folder": "Projects"},
        ),
    )
    assert [s.mailbox for s in box.config().watch.sources] == [None] * 4
    assert box.level("elsewhere") == box.level("projects") == "open"


def test_a_part_whose_mailbox_was_taken_out_by_hand_stands_as_it_was(box):
    box.written(sent(box, mailbox="gone", role="sent", data_level="restricted"))
    left = box.source("post-sent")
    assert left.mailbox is None and box.level("post-sent") == "restricted"
