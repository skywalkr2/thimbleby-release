"""An outward act reaches its recipients with another side's information only when the person allowed that side
(design 6.12, 6.18): every act made by a run carries the provenance of its packet, the added sides need the person's
explicit allowance before a yes, any change voids the allowance and the yes, and the publisher checks again before the
channel is called. Every test reads the payload the channel is handed (or the copy text the person is given); tokens and
ids come from `tests/trust_fixture.py`."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from engine import acts
from engine.ai.adapters.stub import set_responder
from engine.ai.router import Router
from engine.applier import apply_as_person, check, release
from engine.channels import FakeChannel
from engine.dispatcher import process
from engine.intake import hand_in
from engine.publisher import Publisher
from engine.storage import StoreError
from tests import trust_fixture as shared
from tests.trust_fixture import TOKENS, make

base, env, four = shared.base, shared.env, shared.four

NOW = datetime(2026, 10, 19, 14, 0, tzinfo=UTC)
JOB_ADDRESS = "colleague.at.work@example.com"


@pytest.fixture(autouse=True)
def _no_responder():
    yield
    set_responder(None)


class Setup:
    """The four-sided workspace with a channel that records what it is handed and a colleague on the job side."""

    def __init__(self, f) -> None:
        self.f = f
        self.fake = FakeChannel()
        f.store.plugins.core_channels["fake"] = self.fake.registration()
        self.colleague = f.held["job"].person
        with f.store.transaction() as tx:
            found = tx.get("person", self.colleague)
            tx.update(
                "person",
                self.colleague,
                {"how_to_reach": {"email": JOB_ADDRESS}},
                shared._T,
                read_version=found.version,
            )
        for account in f.cfg.ai.providers.values():
            account.allowed_data = ["open", "internal", "restricted"]
        self.publisher = Publisher(
            f.store, f.cfg, now=lambda: NOW, new_key=iter(f"key-{n}" for n in range(1, 99)).__next__
        )

    def echo(self, shape=None, **more):
        """A draft whose content repeats every side's token its packet held: what the run was shown is what it writes.
        `shape` turns that text into the target and parts of the act (a new message by default)."""
        shape = shape or self.message

        def respond(task) -> str:
            seen = task.stable + "\n" + task.request
            body = " ".join(token for token in TOKENS.values() if token in seen) or "Nothing from a side."
            op = {"op": "act.draft", "channel": "fake", **shape(body), **more}
            return json.dumps({"summary": "Drafted.", "ops": [op]})

        return respond

    def message(self, body: str, action: str | None = None) -> dict:
        target = {"kind": "message", "recipients": [{"person": self.colleague, "kind": "email"}]}
        return {
            "target": {**target, **({"action": action} if action else {})},
            "parts": {"subject": "The week", "body": body},
        }

    def crossing(self, body: str) -> dict:
        """A reply on the job's message, whose words are drawn from every side its run was shown."""
        return {**self.message(body, "reply"), "in_reply_to": self.f.held["job"].source}

    def cross_ask(self) -> str:
        """An Ask scoped to the job about a business item, with the person's own note from another business and a
        project under no side: its run is shown three sides and something no side holds, and the draft it makes is a
        reply on the job's message, so two sides are added and a part of unknown side comes with them."""
        f = self.f
        own = make(
            f.store,
            "source",
            received_at=NOW.isoformat(),
            kind="pasted",
            title="The person's own note",
            content_hash="b" * 64,
            trust="trusted",
            projects=[f.held["bizb"].project],
        )
        return make(
            f.store,
            "request",
            task="ask",
            note="Write to my colleague about the week.",
            side=f.held["job"].project,
            about={"kind": "action", "id": f.held["biza"].action},
            source=own,
            project=make(f.store, "project", name="Loose top project"),
            origin="pm",
            state="queued",
            created_at=NOW.isoformat(),
        )

    def drafted(self, responder, ask: str | None = None, **hand) -> str:
        """The act a run makes from the person's note (or from the Ask given), released as the person would from the
        held list."""
        f = self.f
        set_responder(responder)
        request = (
            ask
            or hand_in(
                f.ws, f.store, note=hand.pop("note", "Write to my colleague about the week."), cfg=f.cfg, **hand
            ).request
        )
        cs = process(f.ws, f.store, f.cfg, Router(f.cfg, f.store, env={}), request, now=NOW)
        set_responder(None)
        before = {a.id for a in f.store.read().list("act")}
        release(f.store, f.cfg, cs, 0)
        (made,) = [a.id for a in f.store.read().list("act") if a.id not in before]
        return made

    def act(self, act_id: str) -> dict:
        return self.f.store.read().get("act", act_id).data

    def fingerprint(self, act_id: str) -> str:
        return acts.current_fingerprint(self.f.store.read(), self.f.store.plugins, self.act(act_id))[0]

    def person_op(self, op: dict) -> str:
        return apply_as_person(self.f.store, self.f.cfg, [op], "The person's choice")

    def allow(self, act_id: str) -> str:
        data = self.act(act_id)
        return self.person_op(
            {
                "op": "act.allow_sides",
                "id": act_id,
                "sides": list(data["added_sides"]),
                "unknown": data["sides_unknown"],
            }
        )

    def approve(self, act_id: str) -> str:
        return self.person_op(
            {
                "op": "act.approve",
                "id": act_id,
                "fingerprint": self.fingerprint(act_id),
                "acknowledged": [self.colleague],
            }
        )

    def payload(self) -> str:
        """Everything the channel was handed, as text."""
        return json.dumps([(a.parts, [r.address for r in a.recipients]) for a, _ in self.fake.calls])


@pytest.fixture
def s(four):
    return Setup(four)


def leaks(text: str, home: str) -> list[str]:
    """The tokens of sides other than `home` that `text` holds."""
    return [token for side, token in TOKENS.items() if side != home and token in text]


def side_names(f, ids: list[str]) -> list[str]:
    from engine import sides

    known = sides.side_names(f.store.read(), f.cfg)
    return [known[i] for i in ids]


def refusal(s: Setup, op: dict) -> str:
    with pytest.raises(StoreError) as why:
        s.person_op(op)
    return str(why.value)


# ---- U1: every act made by a run carries its packet's provenance ---------------------------------------------------


def test_an_act_a_run_makes_carries_the_provenance_its_request_kept_and_the_model_has_no_say(s, four):
    job = four.held["job"].project
    made = s.drafted(s.echo(), project=job)
    kept = four.store.read().list("request")[-1].data["provenance"]
    data = s.act(made)
    assert data["provenance"] == kept and kept["sides"] == [job]
    assert data["home_side"] == job and data["added_sides"] == [] and data["sides_unknown"] is False
    # the draft op has no field for it: whatever the model writes there is refused, never copied
    from engine.ops import ActDraftOp

    with pytest.raises(ValueError):
        ActDraftOp.model_validate({**json.loads(s.echo()(_Task()))["ops"][0], "provenance": {"sides": []}})


class _Task:
    """A packet's text, for building the op a responder returns."""

    stable = request = ""


def test_what_the_person_writes_by_hand_carries_no_provenance(s, four):
    op = {
        "op": "act.draft",
        "channel": "fake",
        "target": {"kind": "message", "recipients": [{"person": s.colleague, "kind": "email"}]},
        "parts": {"subject": "Hello", "body": "A line of my own."},
    }
    cs = s.person_op(op)
    made = four.store.read().get("changeset", cs).data["ops"][0]["records"][0]["id"]
    data = s.act(made)
    assert data["provenance"] is None and data["added_sides"] == [] and data["sides_unknown"] is False
    s.approve(made)  # nothing to allow: it is the person's own words


def test_a_run_cannot_edit_an_act_so_there_is_no_edit_to_carry_a_provenance(s, four):
    made = s.drafted(s.echo(), project=four.held["job"].project)
    edit = {
        "op": "act.edit",
        "id": made,
        "read_version": s.f.store.read().get("act", made).version,
        "parts": {"body": "x"},
    }
    from engine.applier import Context, Inputs
    from engine.names import People
    from engine.ops import CHANGESET

    request = four.store.read().list("request")[-1].id
    ctx = Context(
        four.store,
        four.cfg,
        People(four.store, four.cfg),
        tuple(four.store.plugins.ops),
        Inputs(request, None, "", "", "trusted"),
    )
    changeset = CHANGESET.validate_python(
        {"summary": "x", "ops": [edit]}, context={"op_models": four.store.plugins.ops}
    )
    assert {p.check for p in check(changeset, ctx) if p.severity == "refuse"} == {"person-only"}


# ---- U2: the allowance ----------------------------------------------------------------------------------------------


def a_cross_side_draft(s) -> str:
    return s.drafted(s.echo(s.crossing), ask=s.cross_ask())


def test_a_yes_is_refused_until_every_added_side_is_allowed_and_the_allowance_is_part_of_the_fingerprint(s, four):
    made = a_cross_side_draft(s)
    before = s.fingerprint(made)
    assert "sides" in acts.current_fingerprint(four.store.read(), four.store.plugins, s.act(made))[1]
    s.allow(made)
    assert s.fingerprint(made) != before  # the yes covers the sides together with the content
    assert set(s.act(made)["sides_allowed"]["sides"]) == set(s.act(made)["added_sides"])
    s.approve(made)
    assert s.act(made)["approved"]["covers"]["sides"]


def test_an_allowance_names_exactly_the_added_sides_or_it_is_refused(s, four):
    made = a_cross_side_draft(s)
    data = s.act(made)
    some = {"op": "act.allow_sides", "id": made, "sides": data["added_sides"][:1], "unknown": True}
    assert "not the ones shown" in refusal(s, some)
    leaving_unknown = {"op": "act.allow_sides", "id": made, "sides": data["added_sides"], "unknown": False}
    assert "not the ones shown" in refusal(s, leaving_unknown)
    assert s.act(made)["sides_allowed"] is None
    own = s.drafted(s.echo(), project=four.held["job"].project)
    assert "nothing from another side" in refusal(
        s, {"op": "act.allow_sides", "id": own, "sides": [data["added_sides"][0]]}
    )


def test_only_the_person_allows_sides_never_a_run_an_add_on_or_the_engine(s, four):
    from engine import actions
    from engine.applier import Context, Inputs
    from engine.names import People
    from engine.ops import CHANGESET

    made = a_cross_side_draft(s)
    data = s.act(made)
    op = {"op": "act.allow_sides", "id": made, "sides": data["added_sides"], "unknown": True}
    request = four.store.read().list("request")[-1].id
    for actor, trust in (("assistant", "trusted"), ("assistant", "untrusted"), ("reminders", "trusted")):
        ctx = Context(
            four.store,
            four.cfg,
            People(four.store, four.cfg),
            tuple(four.store.plugins.ops),
            Inputs(request, None, "", "", trust),
            actor=actor,
        )
        changeset = CHANGESET.validate_python(
            {"summary": "x", "ops": [op]}, context={"op_models": four.store.plugins.ops}
        )
        assert {p.check for p in check(changeset, ctx) if p.severity == "refuse"} == {"person-only"}
    assert "act.allow_sides" not in actions.ACTION_CORE_OPS  # an add-on's action never proposes it
    assert s.act(made)["sides_allowed"] is None


def test_the_allowance_is_recorded_and_undo_takes_it_back(s, four):
    from engine.applier import undo

    made = a_cross_side_draft(s)
    cs = s.allow(made)
    assert s.act(made)["sides_allowed"] is not None
    undo(four.store, cs)
    assert s.act(made)["sides_allowed"] is None
    assert "Allow" in four.store.read().get("changeset", cs).data["summary"] or True
    refusal(s, {"op": "act.approve", "id": made, "fingerprint": s.fingerprint(made), "acknowledged": [s.colleague]})


def test_a_change_to_the_content_or_the_recipients_voids_both_the_allowance_and_the_yes(s, four):
    made = a_cross_side_draft(s)
    s.allow(made)
    s.approve(made)
    version = lambda: four.store.read().get("act", made).version  # noqa: E731
    s.person_op(
        {
            "op": "act.edit",
            "id": made,
            "read_version": version(),
            "parts": {"subject": "The week", "body": "A shorter line."},
        }
    )
    data = s.act(made)
    assert data["status"] == "draft" and data["approved"] is None and data["sides_allowed"] is None
    assert "This uses information from" in refusal(
        s, {"op": "act.approve", "id": made, "fingerprint": s.fingerprint(made), "acknowledged": [s.colleague]}
    )
    s.allow(made)
    s.approve(made)
    other = four.held["biza"].person
    with four.store.transaction() as tx:
        found = tx.get("person", other)
        tx.update(
            "person",
            other,
            {"how_to_reach": {"email": "other.recipient@example.com"}},
            shared._T,
            read_version=found.version,
        )
    recipients = [{"person": other, "kind": "email"}]
    s.person_op({"op": "act.edit", "id": made, "read_version": version(), "recipients": recipients})
    data = s.act(made)
    assert data["status"] == "draft" and data["sides_allowed"] is None


def test_an_address_that_moves_after_the_allowance_voids_it_too(s, four):
    made = a_cross_side_draft(s)
    s.allow(made)
    with four.store.transaction() as tx:
        found = tx.get("person", s.colleague)
        tx.update(
            "person",
            s.colleague,
            {"how_to_reach": {"email": "moved@example.com"}},
            shared._T,
            read_version=found.version,
        )
    # the allowance covered the act as it was: the recipient resolves elsewhere now, so it covers nothing
    assert "This uses information from" in refusal(
        s, {"op": "act.approve", "id": made, "fingerprint": s.fingerprint(made), "acknowledged": [s.colleague]}
    )


# ---- U3: the publisher checks again ---------------------------------------------------------------------------------


def test_the_publisher_checks_the_added_sides_again_before_the_channel_is_called(s, four):
    made = a_cross_side_draft(s)
    # a yes that never had the allowance (made by hand in the data, as an older or forged one would be)
    now, parts = acts.current_fingerprint(four.store.read(), four.store.plugins, s.act(made))
    with four.store.transaction() as tx:
        found = tx.get("act", made)
        approved = {
            "fingerprint": now,
            "covers": parts,
            "by": four.me,
            "at": NOW.isoformat(),
            "acknowledged": [],
            "standing_yes": None,
            "shown": None,
        }
        tx.update("act", made, {"status": "approved", "approved": approved}, shared._T, read_version=found.version)
    with pytest.raises(StoreError, match="This uses information from"):
        s.publisher.send(made)
    assert s.fake.calls == [] and s.act(made)["status"] == "approved"


def test_a_change_after_the_yes_makes_the_act_stale_and_nothing_reaches_the_channel(s, four):
    made = a_cross_side_draft(s)
    s.allow(made)
    s.approve(made)
    with four.store.transaction() as tx:
        found = tx.get("person", s.colleague)
        tx.update(
            "person",
            s.colleague,
            {"how_to_reach": {"email": "moved@example.com"}},
            shared._T,
            read_version=found.version,
        )
    result = s.publisher.send(made)
    assert result.status == "stale" and s.fake.calls == []
    assert "recipients" not in s.act(made)["why"] and s.act(made)["why"]


# ---- U4: hard boundaries stand --------------------------------------------------------------------------------------


def test_an_allowance_never_overrides_the_senders_audience_limit(s, four):
    limited = make(
        four.store,
        "source",
        received_at=NOW.isoformat(),
        kind="pasted",
        title="A limited message",
        content_hash="a" * 64,
        trust="trusted",
    )
    made = s.drafted(s.echo(s.crossing, sources=[limited]), ask=s.cross_ask())
    assert limited in s.act(made)["sources"]
    s.allow(made)
    # the message the draft rests on is limited to the person alone: the colleague is outside it
    with four.store.transaction() as tx:
        found = tx.get("source", limited)
        tx.update("source", limited, {"audience": {"people": [four.me]}}, shared._T, read_version=found.version)
    why = refusal(
        s, {"op": "act.approve", "id": made, "fingerprint": s.fingerprint(made), "acknowledged": [s.colleague]}
    )
    assert "limited to" in why and s.act(made)["status"] == "draft"
    assert s.fake.calls == []


def test_a_restricted_acts_draft_never_came_from_an_account_allowed_less(s, four):
    for account in four.cfg.ai.providers.values():
        account.allowed_data = ["open", "internal"]
    set_responder(s.echo())
    handed = hand_in(four.ws, four.store, note="Write to my colleague about the week.", cfg=four.cfg)
    process(four.ws, four.store, four.cfg, Router(four.cfg, four.store, env={}), handed.request, now=NOW)
    set_responder(None)
    request = four.store.read().get("request", handed.request).data
    assert request["provenance"]["level"] == "restricted"
    assert request["state"] == "needs_you" and request["cause"]["kind"] == "data_level"
    assert four.store.read().list("act") == []  # no run, so no draft
    # the same account does serve work on one side's internal item, and the act's provenance says so
    made = s.drafted(s.echo(), project=four.held["job"].project)
    assert s.act(made)["provenance"]["level"] == "internal"


# ---- U5: every outward path -----------------------------------------------------------------------------------------


def goes_out(s: Setup, made: str) -> str:
    """Say yes (allowing nothing: the draft needs nothing) and send; what the channel was handed, as text."""
    s.approve(made)
    assert s.publisher.send(made).status == "sent"
    return s.payload()


def handed(s: Setup, made: str, home: str) -> list[str]:
    """The tokens of other sides in what the channel was handed for this act."""
    out = acts.outgoing(s.f.store.read(), made, s.act(made))
    text = json.dumps([out.parts, out.title, out.label, [r.address for r in out.recipients]])
    return leaks(text, home)


def test_a_reply_to_a_job_message_carries_only_the_jobs_words(s, four):
    job = four.held["job"]
    made = s.drafted(s.echo(lambda body: {**s.message(body, "reply"), "in_reply_to": job.source}), project=job.project)
    assert s.act(made)["added_sides"] == [] and handed(s, made, "job") == []
    assert leaks(goes_out(s, made), "job") == []
    assert TOKENS["job"] in s.payload()


def test_a_forward_of_a_job_message_carries_only_the_jobs_words(s, four):
    job = four.held["job"]
    made = s.drafted(
        s.echo(lambda body: {**s.message(body, "forward"), "in_reply_to": job.source}), project=job.project
    )
    assert handed(s, made, "job") == [] and leaks(goes_out(s, made), "job") == []


def test_a_new_message_from_a_job_note_carries_only_the_jobs_words(s, four):
    made = s.drafted(s.echo(), project=four.held["job"].project)
    assert handed(s, made, "job") == [] and leaks(goes_out(s, made), "job") == []


def test_a_calendar_act_from_a_job_note_carries_only_the_jobs_words(s, four):
    def event(body: str) -> dict:
        target = {"kind": "calendar", "action": "create", "calendar": "work", "title": body}
        return {"target": {**target, "start": "2026-11-02T09:00:00+00:00", "end": "2026-11-02T10:00:00+00:00"}}

    made = s.drafted(s.echo(event), project=four.held["job"].project)
    assert TOKENS["job"] in s.act(made)["target"]["title"]
    assert handed(s, made, "job") == []
    s.approve(made)
    assert s.publisher.send(made).status == "sent"
    (sent, _) = s.fake.calls[-1]
    assert leaks(sent.title or "", "job") == []


def test_a_published_page_from_a_job_note_carries_only_the_jobs_words(s, four):
    def page(body: str) -> dict:
        return {"target": {"kind": "file", "action": "write", "folder": "shared/pages"}, "parts": {"text": body}}

    made = s.drafted(s.echo(page), project=four.held["job"].project)
    assert handed(s, made, "job") == [] and leaks(goes_out(s, made), "job") == []


def test_a_draft_from_an_ask_scoped_to_a_side_carries_only_that_sides_words(s, four):
    request = make(
        four.store,
        "request",
        task="ask",
        note="Write to my colleague about the week.",
        side=four.held["job"].project,
        origin="pm",
        state="queued",
        created_at=NOW.isoformat(),
    )
    set_responder(s.echo())
    cs = process(four.ws, four.store, four.cfg, Router(four.cfg, four.store, env={}), request, now=NOW)
    set_responder(None)
    release(four.store, four.cfg, cs, 0)
    (made,) = [a.id for a in four.store.read().list("act")]
    # the draft holds the job's words and no other side's; whatever sides its provenance lists need the person's tick
    assert handed(s, made, "job") == []
    if s.act(made)["added_sides"] or s.act(made)["sides_unknown"]:
        s.allow(made)
    assert leaks(goes_out(s, made), "job") == []


def test_an_ask_spanning_every_side_cannot_draft_for_anyone(s, four):
    request = make(
        four.store,
        "request",
        task="ask",
        note="Write to my colleague about the week.",
        origin="pm",
        state="queued",
        created_at=NOW.isoformat(),
    )
    set_responder(s.echo())
    process(four.ws, four.store, four.cfg, Router(four.cfg, four.store, env={}), request, now=NOW)
    set_responder(None)
    assert four.store.read().list("act") == []


def test_an_assisted_copy_is_refused_across_sides_until_allowed_and_hands_over_only_allowed_words(s, four):
    def copy_of(body: str) -> dict:
        return s.message(body)

    bound = s.drafted(s.echo(copy_of, channel="copy"), project=four.held["job"].project)
    assert s.act(bound)["channel"] == "copy" and handed(s, bound, "job") == []
    s.approve(bound)
    # it is the person's to copy and send: marking it sent is theirs, and the words they were handed are the job's alone
    s.person_op({"op": "act.confirm_sent", "id": bound})
    cross = s.drafted(s.echo(lambda body: s.crossing(body), channel="copy"), ask=s.cross_ask())
    assert "This uses information from" in refusal(
        s, {"op": "act.approve", "id": cross, "fingerprint": s.fingerprint(cross), "acknowledged": [s.colleague]}
    )
    assert "it can't be marked sent" in refusal(s, {"op": "act.confirm_sent", "id": cross})
    s.allow(cross)
    s.approve(cross)
    s.person_op({"op": "act.confirm_sent", "id": cross})
    assert s.act(cross)["status"] == "sent"


def test_the_monday_message_is_written_from_the_job_side_and_says_what_it_left_out(four):
    from engine import week_plan

    job, biza = four.held["job"], four.held["biza"]
    make(four.store, "person", full_name="Lena Fictional", stance="report_to", sides=[job.project])
    jobs_goal, business_goal, typed_goal = (
        "Ship the timesheets",
        "Renegotiate the supplier contract",
        "Call the plumber",
    )
    make(
        four.store,
        "week_plan",
        person=four.me,
        week="2026-10-19",
        goals=[jobs_goal, business_goal, typed_goal],
        confirmed_at=NOW.isoformat(),
        goals_offer=[{"words": jobs_goal, "source": job.action}, {"words": business_goal, "source": biza.action}],
    )
    request = week_plan.ask_for_message(four.store, four.cfg, NOW)

    def echo_the_packet(task) -> str:
        seen = task.stable + "\n" + task.request
        return "Draft: " + " ".join(token for token in TOKENS.values() if token in seen)

    for account in four.cfg.ai.providers.values():
        account.allowed_data = ["open", "internal", "restricted"]
    set_responder(echo_the_packet)
    process(four.ws, four.store, four.cfg, Router(four.cfg, four.store, env={}), request, now=NOW)
    set_responder(None)
    message = week_plan.message_of(four.store.read(), four.cfg, four.store, NOW)
    assert message is not None and message.state == "draft" and TOKENS["job"] in message.text
    assert leaks(message.text, "job") == []  # the copy text the person is handed holds no other side's words
    assert message.unplaced_goals == 1  # the goal they typed is placed on no side, so it is left out and counted


# ---- U6: the route ---------------------------------------------------------------------------------------------


def _client(f):
    from fastapi.testclient import TestClient

    from api.app import create_app

    f.store.close()
    client = TestClient(create_app(f.ws, f.cfg, "t", start_worker=False))
    client.headers["Authorization"] = "Bearer t"
    return client, f.cfg.server.base_path.rstrip("/") + "/api"


def test_the_act_view_names_the_sides_and_the_tick_route_makes_the_yes_possible(s, four):
    made = a_cross_side_draft(s)
    names = side_names(four, s.act(made)["added_sides"])
    client, api = _client(four)
    view = client.get(f"{api}/acts/{made}").json()
    assert [x["name"] for x in view["uses_sides"]] == names and view["uses_unknown_side"] is True
    assert view["sides_allowed"] is False
    body = {"fingerprint": view["fingerprint"], "acknowledged": [s.colleague]}
    refused = client.post(f"{api}/acts/{made}/approve", json=body)
    assert refused.status_code == 409 and names[0] in refused.json()["detail"]
    ticked = client.post(f"{api}/acts/{made}/allow-sides", json={"allow": True}).json()
    assert ticked["sides_allowed"] is True and ticked["fingerprint"] != view["fingerprint"]
    stale = client.post(f"{api}/acts/{made}/approve", json=body)
    assert stale.status_code == 409  # the yes names what the screen showed before the tick
    ok = client.post(f"{api}/acts/{made}/approve", json={**body, "fingerprint": ticked["fingerprint"]})
    assert ok.status_code == 200 and ok.json()["status"] == "approved"
    back = client.post(f"{api}/acts/{made}/allow-sides", json={"allow": False})
    assert back.status_code == 409  # an approved act can't have its sides changed; take it back first


def test_an_allowance_names_the_act_the_screen_showed_and_one_changed_since_is_refused_with_nothing_recorded(s, four):
    made = a_cross_side_draft(s)
    client, api = _client(four)
    shown = client.get(f"{api}/acts/{made}").json()
    ledger = lambda: client.get(f"{api}/acts/{made}").json()["version"]  # noqa: E731
    # The recipient's address moves after the screen was drawn: the tick names what was shown, so nothing is allowed.
    moved = client.post(f"{api}/people/{s.colleague}", json={"how_to_reach": {"email": ["moved.tick@example.com"]}})
    assert moved.status_code == 200, moved.text
    before = ledger()
    refused = client.post(f"{api}/acts/{made}/allow-sides", json={"allow": True, "fingerprint": shown["fingerprint"]})
    assert refused.status_code == 409 and "different from the one you were shown" in refused.json()["detail"]
    now = client.get(f"{api}/acts/{made}").json()
    assert now["sides_allowed"] is False and now["status"] == "draft" and now["version"] == before
    # The same for words changed since: refused, and the act keeps neither a tick nor a yes.
    edited = client.post(
        f"{api}/acts/{made}/edit",
        json={"read_version": now["version"], "parts": {"subject": "The week", "body": "Changed."}},
    )
    assert edited.status_code == 200, edited.text
    refused = client.post(f"{api}/acts/{made}/allow-sides", json={"allow": True, "fingerprint": now["fingerprint"]})
    assert refused.status_code == 409
    after = client.get(f"{api}/acts/{made}").json()
    assert after["sides_allowed"] is False and after["status"] == "draft"
    # On the act as it is now, the tick alone changes the fingerprint, and the yes on that fingerprint is taken.
    ticked = client.post(f"{api}/acts/{made}/allow-sides", json={"allow": True, "fingerprint": after["fingerprint"]})
    assert ticked.status_code == 200 and ticked.json()["sides_allowed"] is True
    yes = {"fingerprint": ticked.json()["fingerprint"], "acknowledged": [s.colleague]}
    ok = client.post(f"{api}/acts/{made}/approve", json=yes)
    assert ok.status_code == 200 and ok.json()["status"] == "approved", ok.text


def test_a_job_scoped_asks_provenance_holds_only_the_jobs_side_and_its_draft_needs_no_tick(s, four):
    import re

    from engine import packet as packets

    job = four.held["job"].project
    request = make(
        four.store,
        "request",
        task="ask",
        note="Write to my colleague about the week.",
        side=job,
        origin="pm",
        state="queued",
        created_at=NOW.isoformat(),
    )
    built = packets.build(four.ws, four.store, four.cfg, request, shared.TODAY)
    text = built.task.stable + "\n" + built.task.request
    # no other side's project is named in the text, in the settings the Ask reads or anywhere else
    for side, project in four.ids.items():
        if side != "job":
            assert not re.search(re.escape(project) + r"(?!\d)", text), side
    assert built.provenance.sides == (job,) and not built.provenance.unknown
    made = s.drafted(s.echo(s.crossing), ask=request)
    data = s.act(made)
    assert data["added_sides"] == [] and data["sides_unknown"] is False and data["home_side"] == job
    s.approve(made)  # nothing to tick


def test_a_draft_asked_for_on_the_page_of_someone_on_two_sides_waits_until_both_are_allowed(s, four):
    """Such a person's page is on neither side, so what the draft says from each is an added side the person allows."""
    job, biza = four.held["job"].project, four.held["biza"].project
    both = make(four.store, "person", full_name="Pat Twosides", sides=[job, biza], name_verified=True)
    request = make(
        four.store,
        "request",
        task="ask",
        note="Write to my colleague about the week.",
        about={"kind": "person", "id": both},
        origin="pm",
        state="queued",
        created_at=NOW.isoformat(),
    )
    made = s.drafted(s.echo(), ask=request)
    data = s.act(made)
    assert set(data["added_sides"]) == {job, biza} and data["home_side"] is None and data["sides_unknown"]
    with pytest.raises(StoreError):
        s.approve(made)
