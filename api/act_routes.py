"""API routes for the outward act and the publisher (design 6.12): acts by state, one act with the fingerprint a yes
would cover, the person's yes, taking one back, sending (the yes and the send in one, after the yes) and the answers
for an act the app can't confirm went out.

Every change is the person's own click on that act, applied as theirs through the applier, so each is in the ledger.
The person also drafts an act here (a reply, a change to their mail, an answer to an invitation), and asks what can be
done about a saved message or an invitation and which times are free to propose.
Only the publisher calls a channel, and only for an act whose yes still covers it."""

from __future__ import annotations

import os
import threading
from collections.abc import Iterable
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import ValidationError

from api.schemas import (
    AccountFoldersView,
    AccountFolderView,
    ActAboutView,
    ActAccountsView,
    ActAccountView,
    ActAllowSidesIn,
    ActApproveIn,
    ActArchiveFolderIn,
    ActBatchIn,
    ActBatchOptionsView,
    ActBatchResultView,
    ActBatchSkipped,
    ActBatchUndoIn,
    ActBatchView,
    ActBatchYesIn,
    ActCalendarOptionsView,
    ActChangeView,
    ActCodeView,
    ActDraftIn,
    ActEditIn,
    ActFailureView,
    ActListView,
    ActOptionsView,
    ActPickFolderView,
    ActRecipientView,
    ActResultView,
    ActSendOptionsView,
    ActSettleIn,
    ActSideView,
    ActView,
    DropNoteDone,
    DropNotesView,
    FreeSlotsView,
    FreeSlotView,
    RepliesEndedView,
)
from api.scoped import read_scoped, waits_outside
from engine import (
    act_accounts,
    act_codes,
    act_run,
    act_sides,
    act_twins,
    acts,
    archive_folders,
    own_accounts,
    person_facts,
    propose_times,
    reminder_acts,
    reply_ended,
    reply_recipients,
    reply_sent,
    secrets_kept,
    sides,
    source_trial,
)
from engine.applier import apply_as_person, release
from engine.channel_folders import FolderLists, lists_folders
from engine.channels import COPY
from engine.channels_mailbox import ANSWERS as MAILBOX_ANSWERS
from engine.channels_mailbox import NO_PROPOSE
from engine.channels_mailbox import for_workspace as mailbox_channel
from engine.config import Config
from engine.connectors import ConnectorError
from engine.connectors.folder_names import spelled
from engine.connectors.mailbox import list_folders
from engine.contacts import one_email_address
from engine.drop_notes import chosen_account, note_the_drops
from engine.entry_state import on_connected_calendar
from engine.local_day import day_text, zone_of
from engine.mail_addresses import name_and_address
from engine.names import People
from engine.ops import ACT_ACTIONS, ACT_REPLY_ACTIONS, ActDraftOp, ActRecipientIn
from engine.publisher import Publisher
from engine.reminder_content import OWN_CALENDAR
from engine.route_words import refusal_words, said
from engine.storage import Store, StoreError
from engine.worker import Events, Worker
from engine.workspace import Workspace


def build_act_router(ws: Workspace, cfg: Config, store: Store, events: Events, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=read_scoped(store))
    folder_lists = FolderLists(store, cfg)
    drafting = threading.Lock()  # two windows that ask for the same draft at once are answered by one
    mailbox_settings = mailbox_channel(store, lambda: cfg).settings_of

    def guard(fn: Any) -> Any:
        try:
            return fn()
        except (StoreError, ValueError, KeyError) as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None

    def about_of(rid: str) -> ActAboutView:
        """One thing an act is about, labeled for the screen."""
        view = store.read()
        message = view.get("source", rid)
        if message is not None:
            data = message.data
            sent = data.get("sent_at") or data.get("received_at")
            return ActAboutView(
                id=rid,
                kind="message",
                title=data.get("title") or "",
                sender=(data.get("watched") or {}).get("author"),
                when=day_text(sent, zone_of(cfg)) if sent else None,
            )
        entry = view.get("event", rid)
        if entry is not None:
            return ActAboutView(
                id=rid, kind="event", title=entry.data["title"], when=entry.data["start"], end=entry.data.get("end")
            )
        return ActAboutView(id=rid, kind="missing", title="")

    def pick_folder(data: Any) -> ActPickFolderView | None:
        """Where the archive folder is picked, for an Archive the mailbox had no folder for."""
        if data["status"] != "failed" or (data.get("failure") or {}).get("kind") != "no_folder":
            return None
        settings = mailbox_settings(data.get("account") or "")
        if settings is None:
            return None
        return ActPickFolderView(
            source=act_accounts.name_of(data["account"]),
            reading=spelled(settings.folder),
            chosen=spelled(settings.archive_folder) if settings.archive_folder else None,
        )

    def changes_of(view: Any, data: Any) -> list[ActChangeView]:
        """What is different now in a stale act from what the yes was given on: the exact content and target kept on the
        yes, set against the act as it resolves now."""
        was = data.get("was_approved") if data["status"] == "stale" else None
        if not was or not was.get("shown"):
            return []
        out = []
        for d in acts.differences(was["shown"], acts.current_shown(view, store.plugins, data)):
            before, after = d.before, d.after
            if d.part == "account" and d.field == "account":
                before, after = (act_accounts.label_of(store, cfg, v) if v else None for v in (before, after))
            elif d.part == "channel":
                before, after = (
                    (c.label if (c := acts.channel_of(store.plugins, v)) is not None else v) for v in (before, after)
                )
            out.append(ActChangeView(part=d.part, field=d.field, name=d.name, before=before, after=after))
        return out

    def view_of(found: Any) -> ActView:
        view = store.read()
        data = found.data
        people = People(store, cfg)
        limited = acts.limited_recipients(view, people, data)
        called = {c.key: c.reasons for c in acts.callouts(view, people.pm, data, act_id=found.id, limited=limited)}
        recipients = []
        act_side = person_facts.side_of(view, data)
        side_titles = sides.side_names(view, cfg)
        orgs = {o.id: str(o.data.get("name") or "") for o in view.list("organization")}
        for rec in data["target"].get("recipients") or []:
            key = acts.recipient_key(rec.get("person"), rec["address"])
            address = acts.current_address(view, rec)
            known = view.get("person", rec["person"]) if rec.get("person") else None
            recipients.append(
                ActRecipientView(
                    key=key,
                    person=rec.get("person"),
                    name=people.name(rec["person"]) if rec.get("person") else rec["address"],
                    address=address,
                    role=rec["role"],
                    reasons=list(called.get(key, ())),
                    limited_by=limited.get(key) if key in called else None,
                    side_names=[side_titles[i] for i in sides.person_sides(view, cfg, known.data) if i in side_titles]
                    if known is not None
                    else [],
                    org_name=(orgs.get(person_facts.value(known.data, "org", act_side) or "") or None)
                    if known is not None
                    else None,
                )
            )
        channel = acts.channel_of(store.plugins, data["channel"])
        target = data["target"]
        account = data.get("account")
        approval = data.get("approved")
        failure = data.get("failure")
        elsewhere = reply_recipients.asked_elsewhere(ws, view, data)
        return ActView(
            id=found.id,
            version=found.version,
            channel=data["channel"],
            channel_label=channel.label if channel is not None else data["channel"],
            kind=target["kind"],
            action=acts.what(data),
            about=[about_of(rid) for rid in target.get("about") or []],
            account=account,
            account_label=act_accounts.label_of(store, cfg, account),
            acting=act_accounts.acting_on(cfg, account),
            copied_because="acting_off" if data.get("intended_channel") else None,
            reply_from=elsewhere[0] if elsewhere else None,
            reply_address=elsewhere[1] if elsewhere else None,
            left_out=reply_recipients.left_out(ws, view, data),
            goes_at=reminder_acts.goes_at(store, cfg, view, people, found),
            intended_channel=data.get("intended_channel"),
            label=target.get("label"),
            start=target.get("start"),
            end=target.get("end"),
            title=target.get("title"),
            alarm_minutes=target.get("alarm_minutes"),
            answer=target.get("answer"),
            proposed_start=target.get("proposed_start"),
            proposed_end=target.get("proposed_end"),
            undoable=can_take_back(data),
            undone_at=data.get("undone_at"),
            undo_failure=ActFailureView(**data["undo_failure"]) if data.get("undo_failure") else None,
            uncertain_reason=data.get("uncertain_reason") if data["status"] == "uncertain" else None,
            status=data["status"],
            parts=dict(data["parts"]),
            recipients=recipients,
            codes=[ActCodeView(key=c.key, name=c.name) for c in act_codes.codes(store, cfg, data)]
            if data["status"] not in ("sent", "withdrawn", "undone")
            else [],
            calendar=data["target"].get("calendar"),
            when=data["target"].get("when"),
            folder=data["target"].get("folder"),
            folder_name=data["target"].get("folder_name"),
            label_name=data["target"].get("label_name"),
            template=(data.get("template") or {}).get("name"),
            fingerprint=acts.current_fingerprint(view, store.plugins, data)[0],
            approved_by=approval["by"] if approval else None,
            approved_at=approval["at"] if approval else None,
            withheld=acts.name_problem(view, cfg, data),
            credited_name=acts.credited_name(view, cfg, data),
            mention=acts.name_mention(view, cfg, data),
            secret_left_out=data.get("secret_left_out") or None,
            week=data.get("week"),
            failure=ActFailureView(**failure) if failure else None,
            pick_folder=pick_folder(data),
            why=list(data.get("why") or []),
            changes=changes_of(view, data),
            changes_known=bool(data["status"] == "stale" and (data.get("was_approved") or {}).get("shown")),
            approved_before_by=(data.get("was_approved") or {}).get("by") if data["status"] == "stale" else None,
            approved_before_at=(data.get("was_approved") or {}).get("at") if data["status"] == "stale" else None,
            service_id=data.get("service_id"),
            sent_at=data.get("sent_at"),
            sent_by=data.get("sent_by"),
            made_by=data["made_by"],
            sensitivity=data["sensitivity"],
            uses_sides=[
                ActSideView(id=i, name=n)
                for i, n in zip(
                    data.get("added_sides") or [],
                    act_sides.names_of(view, cfg, list(data.get("added_sides") or [])),
                    strict=True,
                )
            ],
            uses_unknown_side=bool(data.get("sides_unknown")),
            sides_allowed=bool(data.get("added_sides") or data.get("sides_unknown"))
            and act_sides.problem(view, cfg, data, acts.current_fingerprint(view, store.plugins, data)[1]) is None,
            side=data.get("home_side"),
            side_name=side_titles.get(data.get("home_side") or ""),
            attachments=[],
        )

    def need(act_id: str) -> Any:
        found = store.read().get("act", act_id)
        if found is None:
            raise HTTPException(status_code=404, detail=said("routes.act_actid_doesnt_exist", act_id=act_id))
        return found

    def can_take_back(data: dict[str, Any]) -> bool:
        """Whether a sent act can be taken back now: its channel can, for what it did, and nobody has asked yet."""
        channel = acts.channel_of(store.plugins, data["channel"])
        return (
            data["status"] == "sent"
            and data.get("sent_by") == "publisher"
            and channel is not None
            and channel.undo is not None
            and acts.undoable(data)
            and not data.get("undo_requested_at")
        )

    def status_of(act_id: str) -> str:
        return store.read().get("act", act_id).data["status"]

    def serving(account: str, kind: str, action: str) -> tuple[str, Any] | None:
        return act_accounts.serving(store.plugins, account, kind, action)

    def check_typed(recipients: Iterable[ActRecipientIn], held: Iterable[str] = ()) -> None:
        """Refuse a recipient typed as an address that isn't one address; `held` are the ones the act has already."""
        known = {a.casefold() for a in held}
        for r in recipients:
            address = (r.address or "").strip()
            if not r.person and address.casefold() not in known and not one_email_address(address):
                raise HTTPException(status_code=409, detail=said("routes.that_doesnt_look_like_an_email_address"))

    def message_of(view: Any, record: str) -> str:
        """The saved message or entry a record stands for: a reply owed stands for the message that asked."""
        action = view.get("action", record)
        return (action.data.get("replies_to") or "") if action is not None else record

    def mine(entry: Any) -> bool:
        """Whether a calendar entry is the person's own on a connected calendar: it was read from one, it isn't called
        off, and it isn't an invitation from someone else."""
        data = entry.data
        if not on_connected_calendar(data) or data.get("cancelled"):
            return False
        if not data.get("invitation"):
            return True
        organizer = ((data.get("organizer") or {}).get("address") or "").strip().casefold()
        return bool(organizer) and organizer in {n.casefold() for n in own_accounts.own_names(cfg)}

    @r.get("/acts/options")
    def options(record: str) -> ActOptionsView:
        """What the person can do about a saved message, a calendar entry or a reply owed: the account it came in on,
        whether acting is on for it, the actions its channel does and the ways an invitation can be answered."""
        view = store.read()
        rid = message_of(view, record)
        kind = "message" if view.get("source", rid) else "event" if view.get("event", rid) else None
        if kind is None:
            return ActOptionsView(record=record, kind="missing")
        account = act_accounts.of_record(view, store, cfg, rid)
        acting = act_accounts.acting_on(cfg, account)
        carrier = (
            serving(account, "message" if kind == "message" else "calendar", "reply" if kind == "message" else "answer")
            if account
            else None
        )
        channel = carrier[1] if carrier else None
        mailbox = account is not None and act_accounts.kind_of(account) == act_accounts.MAILBOX
        out = ActOptionsView(
            record=rid,
            kind=kind,
            account=account,
            account_label=act_accounts.label_of(store, cfg, account),
            acting=acting,
            channel_label=channel.label if channel else None,
        )
        if kind == "message":
            author = ((view.get("source", rid).data.get("watched") or {}).get("author")) or ""
            address = name_and_address(str(author))[1] or str(author)
            out.from_automated = (
                address.strip().lower().startswith(tuple(w.lower() for w in cfg.watch.automated_mail.senders))
            )
            out.actions = list(ACT_REPLY_ACTIONS)
            out.can_act = bool(channel and acting and channel.takes("message", "reply"))
            # What files messages is the account's mailbox channel, which needn't be the one that replies.
            if account:
                serves = serving(account, "mailbox", "archive")
                mail = serves[1] if serves else None
                if mailbox:
                    out.folder_source = act_accounts.name_of(account)
                out.actions += [
                    a
                    for a in ("archive", "move", "label", "mark_read")
                    if mail is not None and mail.takes("mailbox", a)
                ]
                if not mailbox and lists_folders(store, account):
                    out.folders_account = account
                out.folders_listed = bool(out.folder_source or out.folders_account)
        elif channel is not None and channel.takes("calendar", "answer"):
            out.can_act = acting
            out.answers = list(MAILBOX_ANSWERS) if mailbox else ["accepted", "tentative", "declined", "propose"]
            out.propose_refusal = NO_PROPOSE if mailbox else None
        if kind == "event":
            entry = view.get("event", rid)
            out.event_own = not on_connected_calendar(entry.data)
            if account and mine(entry):
                for a in ("move", "cancel"):
                    carrier = serving(account, "calendar", a)
                    if acting and carrier is not None and carrier[1].takes("calendar", a):
                        out.event_actions.append(a)
                if not acting:
                    out.event_why = "acting_off"
                elif not out.event_actions:
                    out.event_why = "app_only"
        return out

    @r.get("/acts/calendar-options")
    def calendar_options() -> ActCalendarOptionsView:
        """The connected calendar accounts a new event can be put on after the person's yes: acting is on for the
        account and its channel declares `calendar: create`."""
        found = []
        for info in act_accounts.known(store, cfg):
            carrier = serving(info.id, "calendar", "create")
            if info.acting and carrier is not None and carrier[1].takes("calendar", "create"):
                sign_in = store.plugins.sign_ins().get(act_accounts.kind_of(info.id))
                found.append(
                    ActAccountView(
                        id=info.id,
                        label=info.label,
                        acting=True,
                        sign_in=sign_in.name if sign_in is not None else None,
                        can_act=True,
                    )
                )
        return ActCalendarOptionsView(accounts=found)

    @r.get("/acts/batch-options")
    def batch_options(record: Annotated[list[str], Query()]) -> ActBatchOptionsView:
        """What Move to can offer for several saved messages: the one account they all came in on and whether it lists
        its folders. Messages from several accounts get no list, since a folder belongs to one account."""
        view = store.read()
        accounts = {
            a.lower(): a for rid in record if (a := act_accounts.of_record(view, store, cfg, message_of(view, rid)))
        }
        if len(accounts) > 1:
            return ActBatchOptionsView(several_accounts=True)
        account = next(iter(accounts.values()), None)
        if account is None:
            return ActBatchOptionsView()
        listed = act_accounts.kind_of(account) == act_accounts.MAILBOX
        channel_lists = not listed and lists_folders(store, account)
        return ActBatchOptionsView(
            account=account,
            account_label=act_accounts.label_of(store, cfg, account),
            folder_source=act_accounts.name_of(account) if listed else None,
            folders_listed=listed or channel_lists,
            folders_account=account if channel_lists else None,
        )

    @r.get("/acts/accounts/{account:path}/folders")
    @waits_outside
    def account_folders(account: str) -> AccountFoldersView:
        """The folders and labels the account's channel lists, for Move to and Label: asked when the person opens the
        form and kept for `watch.folders_cache_minutes`. An account whose channel can't list them is `listed: false`;
        a channel that can but didn't (it failed, took longer than `watch.folders_timeout_seconds` or answered badly)
        gives no folders and its `reason`, and the person types the name."""
        if not any(act_accounts.same(info.id, account) for info in act_accounts.known(store, cfg)):
            return AccountFoldersView()
        answer = folder_lists.get(account, worker.now())
        return AccountFoldersView(
            listed=answer.listed,
            folders=[AccountFolderView(id=f.id, name=f.name, kind=f.kind) for f in answer.folders],
            reason=answer.problem,  # type: ignore[arg-type]
        )

    @r.post("/acts/batch")
    def draft_batch(body: ActBatchIn) -> ActBatchView:
        """The person drafts one change to their mail for several selected saved messages: an act for each message, on
        the account it came in on, all in one change that Undo takes back. A message that can't be acted on (it came in
        no account, acting is off for its account, the account's service doesn't do this) is skipped and named with
        the reason; nothing is carried out until the person's one yes at `/acts/batch/send`."""
        view = store.read()
        ops: list[dict[str, Any]] = []
        skipped: list[ActBatchSkipped] = []
        names: dict[tuple[str, str], str | None] = {}

        def named_once(account: str, kind: str, picked: str | None) -> str | None:
            """The picked folder's name, asked of the account's list once for the whole selection."""
            key = (account.lower(), kind)
            if key not in names:
                names[key] = folder_lists.named(account, kind, picked, worker.now())
            return names[key]

        for rid in dict.fromkeys(body.about):
            found = view.get("source", rid)
            title = (found.data.get("title") or "") if found is not None else ""
            account = act_accounts.of_record(view, store, cfg, rid) if found is not None else None
            label = act_accounts.label_of(store, cfg, account)
            if found is None:
                skipped.append(ActBatchSkipped(record=rid, why="gone"))
            elif account is None:
                skipped.append(ActBatchSkipped(record=rid, title=title, why="no_account"))
            elif not act_accounts.acting_on(cfg, account):
                skipped.append(ActBatchSkipped(record=rid, title=title, why="acting_off", account_label=label))
            elif (carrier := serving(account, "mailbox", body.action)) is None or not carrier[1].takes(
                "mailbox", body.action
            ):
                skipped.append(ActBatchSkipped(record=rid, title=title, why="cannot", account_label=label))
            else:
                target = {
                    "kind": "mailbox",
                    "action": body.action,
                    "about": [rid],
                    "folder": body.folder,
                    "label": body.label,
                    "folder_name": named_once(account, "folder", body.folder),
                    "label_name": named_once(account, "label", body.label),
                }
                ops.append(
                    {
                        "op": "act.draft",
                        "channel": carrier[0],
                        "account": account,
                        "target": {k: v for k, v in target.items() if v not in (None, [])},
                        "parts": {},
                    }
                )
        for op in ops[:1]:
            try:
                ActDraftOp.model_validate(op)
            except ValidationError as err:
                reason = "; ".join(str(e["msg"]).removeprefix("Value error, ") for e in err.errors())
                raise HTTPException(status_code=409, detail=reason) from None
        if not ops:
            return ActBatchView(acts=[], skipped=skipped)
        cs = guard(lambda: apply_as_person(store, cfg, ops, "Drafted what goes out"))
        events.wrote()
        made = store.read().get("changeset", cs).data["ops"]
        return ActBatchView(acts=[view_of(need(m["records"][0]["id"])) for m in made], skipped=skipped, changeset=cs)

    #: How long an answer about several acts waits for them to be carried out, so a few quick ones need no second look.
    batch_wait_seconds = 2.0

    def already(found: Any, fingerprint: str) -> bool:
        """The person said yes to exactly this act before and it went out, is going, or may have gone: a second click
        on a slow page. It is answered with where the act is; nothing is sent again."""
        yes = found.data.get("approved")
        return (
            found.data["status"] in ("sending", "sent", "uncertain") and bool(yes) and yes["fingerprint"] == fingerprint
        )

    def replies_of(act_id: str) -> RepliesEndedView | None:
        """The to-dos that asked for the reply an act is: done by its sending, or still open while it is on its way or
        can't be told to have gone."""
        view = store.read()
        ended = reply_ended.by_sending(view, act_id)
        if ended.still:
            return RepliesEndedView(count=len(ended.still), changeset=ended.change)
        on_its_way = need(act_id).data["status"] in ("sending", "uncertain")
        waiting = reply_sent.endings(ws, view, act_id) if on_its_way else []
        return RepliesEndedView(count=len(waiting)) if waiting else None

    def in_line(found: Any, fingerprint: str) -> bool:
        """The person's yes to exactly this act stands and it waits for its turn."""
        yes = found.data.get("approved")
        return act_run.waiting(found.data) and bool(yes) and yes["fingerprint"] == fingerprint

    def progress_of(ids: list[str], refused: dict[str, str], changes: dict[str, str]) -> ActBatchResultView:
        view = store.read()
        results = []
        for act_id in ids:
            data = view.get("act", act_id).data
            waits = act_id not in refused and act_run.waiting(data)
            results.append(
                ActResultView(
                    id=act_id,
                    status=data["status"],
                    reason=refused.get(act_id) or (None if waits else act_run.reason_of(data)),
                    changeset=changes.get(act_id),
                    waiting=waits,
                    unclear=act_id not in refused and act_run.unclear(data),
                    undoable=can_take_back(data),
                )
            )
        done = sum(not one.waiting for one in results)
        return ActBatchResultView(results=results, done=done, finished=done == len(results))

    @r.post("/acts/batch/send")
    def send_batch(body: ActBatchYesIn) -> ActBatchResultView:
        """The person's one yes on several acts, each with the fingerprint their screen showed: each is approved as its
        own act (its own change, each in the ledger), then the publisher sends them one after another in the background.
        One that was different from what the person saw, or that the channel refused or couldn't do, says why and
        doesn't stop the others; one already sent on the same yes answers that it is. The answer comes at once, or once
        they are done when that is quick: GET /acts/batch/progress says how far it is. Closing the page or the app
        loses nothing. Each sent one can be taken back with `/acts/{id}/undo` where its channel can."""
        for one in body.acts:
            need(one.id)
        refused: dict[str, str] = {}
        changes: dict[str, str] = {}
        for one in body.acts:
            found = need(one.id)
            if already(found, one.fingerprint):
                continue
            covered = found.data.get("approved") if found.data["status"] == "approved" else None
            try:
                if covered is not None and covered["fingerprint"] != one.fingerprint:
                    raise StoreError("This act is different from the one you were shown.")
                if in_line(found, one.fingerprint):
                    continue
                op = {
                    "op": "act.approve",
                    "id": one.id,
                    "fingerprint": one.fingerprint,
                    "acknowledged": one.acknowledged,
                    "in_turn": True,
                }
                changes[one.id] = apply_as_person(store, cfg, [op], "Said yes to what goes out")
            except (StoreError, ValueError, KeyError) as err:
                # Another answer to the same yes, given at the same moment, may have put it in line or sent it.
                now = need(one.id)
                if not already(now, one.fingerprint) and not in_line(now, one.fingerprint):
                    refused[one.id] = str(err)
        events.wrote()
        worker.act_run.carry_on()
        worker.act_run.wait(batch_wait_seconds)
        return progress_of([one.id for one in body.acts], refused, changes)

    @r.post("/acts/batch/undo")
    def undo_batch(body: ActBatchUndoIn) -> ActBatchResultView:
        """Take back several sent acts: the person's request is recorded on each, then the channel is asked for one
        after another in the background, as for `/acts/batch/send`. One already taken back answers that it is; one that
        can't be says why and doesn't stop the others."""
        for act_id in body.acts:
            need(act_id)
        refused: dict[str, str] = {}
        changes: dict[str, str] = {}
        for act_id in body.acts:
            data = need(act_id).data
            if data["status"] == "undone" or (data["status"] == "sent" and act_run.waiting(data)):
                continue
            try:
                op = {"op": "act.undo", "id": act_id, "in_turn": True}
                changes[act_id] = apply_as_person(store, cfg, [op], "Asked to take it back")
            except (StoreError, ValueError, KeyError) as err:
                now = need(act_id).data  # asked back at the same moment by another click: not refused
                if now["status"] != "undone" and not act_run.waiting(now):
                    refused[act_id] = str(err)
        events.wrote()
        worker.act_run.carry_on()
        worker.act_run.wait(batch_wait_seconds)
        return progress_of(body.acts, refused, changes)

    @r.get("/acts/batch/progress")
    def batch_progress(act: Annotated[list[str], Query(min_length=1)]) -> ActBatchResultView:
        """How far several acts the person said yes to, or took back, together are (`act` repeated for each)."""
        for act_id in act:
            need(act_id)
        return progress_of(act, {}, {})

    @r.get("/acts/send-options")
    def send_options() -> ActSendOptionsView:
        """Whether a new message can be carried out after the person's yes, and through which account: the account
        their latest act named when acting is on for it and a channel sends messages through it, else the only account
        that can. Several that could and none chosen is no account: nothing is picked for the person."""
        chosen = chosen_account(store, cfg)
        if chosen is None:
            return ActSendOptionsView()
        return ActSendOptionsView(can_act=True, account=chosen, account_label=act_accounts.label_of(store, cfg, chosen))

    @r.post("/changesets/{cs_id}/ops/{index}/release-with-note")
    def release_with_note(cs_id: str, index: int) -> DropNoteDone:
        """ "Drop it and tell them": apply a held drop of an action that reached someone, and draft a note to each
        person who was told, as an outward act (a message on the account that can carry it, else Copy) that waits for
        the person's yes on its exact content. Nothing is sent."""
        found = store.read().get("changeset", cs_id)
        if found is None:
            raise HTTPException(status_code=404, detail=said("routes.changeset_csid_doesnt_exist", cs_id=cs_id))
        if not 0 <= index < len(found.data["ops"]):
            raise HTTPException(status_code=404, detail=said("routes.that_item_isnt_in_the_change"))
        held = found.data["ops"][index]
        op = held["op"]
        if held["status"] != "held" or op.get("op") != "action.drop":
            raise HTTPException(status_code=409, detail=said("routes.that_isnt_a_drop_waiting_for_you"))
        guard(lambda: release(store, cfg, cs_id, index, ws=ws))
        drafted = note_the_drops(store, cfg, cs_id, [op["id"]])
        events.wrote()
        return DropNoteDone(
            changesets=[cs_id, *drafted.changesets],
            acts=drafted.acts,
            notes=DropNotesView.of(drafted.notes(People(store, cfg))),
        )

    @r.get("/acts/accounts")
    def accounts() -> ActAccountsView:
        """The accounts an act can go through, each with the person's switch for letting the assistant act on it after
        their yes (the `watch.acting` setting). `sign_in` names the sign-in a signed-in account belongs to, which the
        screen starts with `acting` to ask the service for the wider access; a plain mailbox has none."""
        sign_ins = store.plugins.sign_ins()
        found = []
        for info in act_accounts.known(store, cfg):
            sign_in = sign_ins.get(act_accounts.kind_of(info.id))
            found.append(
                ActAccountView(
                    id=info.id,
                    label=info.label,
                    acting=info.acting,
                    sign_in=sign_in.name if sign_in is not None else None,
                    can_act=sign_in is None or bool(sign_in.acting_scopes),
                )
            )
        return ActAccountsView(accounts=found)

    @r.get("/acts/{act_id}/accounts")
    def accounts_for_act(act_id: str) -> ActAccountsView:
        """The accounts this message can be sent from after the person's yes: acting is on for each, and its channel
        does what the act does. A reply or a forward through a signed-in service is only offered the account its
        message came in on. Empty for an act that isn't a message."""
        found = acts.accounts_for(store, cfg, need(act_id).data)
        return ActAccountsView(accounts=[ActAccountView(id=a.id, label=a.label, acting=True) for a in found])

    @r.get("/acts/free-slots")
    def free_slots(about: str) -> FreeSlotsView:
        """The free times to offer when proposing another time for the calendar entry `about`: each as long as the
        entry, starting a gap in the working week, earliest first."""
        found = propose_times.slots(store, cfg, worker.now(), about)
        return FreeSlotsView(slots=[FreeSlotView(start=s.start.isoformat(), end=s.end.isoformat()) for s in found])

    def goes_another_way_now(act: dict[str, Any], asked: ActDraftOp) -> bool:
        """Whether acting was turned on or off for an act's account since it was drafted, so that it waits to be copied
        though the account could carry it after a yes, or the other way round."""
        account = act.get("account")
        if account is None or account != asked.account or act["status"] not in act_twins.OPEN:
            return False
        copied = act["channel"] == COPY.name and act.get("intended_channel") is not None
        carried = act["channel"] != COPY.name
        return copied if act_accounts.acting_on(cfg, account) else carried

    def waits_already(asked: ActDraftOp, body: ActDraftIn) -> ActView | None:
        """The act that already waits for what is asked for: as it is when the words are the same or when its own are
        ones the person wrote there (unless `over` says to replace them), or with the words asked for now, which takes
        any yes away. One that was drafted while acting was the other way for its account goes the way it is now. None
        when nothing waits, so it is drafted."""
        plain = {**asked.model_dump(mode="json"), "in_reply_to": asked.in_reply_to}
        plain["target"] = {**plain["target"], "action": asked.target.what}
        found = act_twins.waiting(store.read(), plain)
        if found is None:
            return None
        act, words = found
        change: dict[str, Any] = {}
        if words == "other" or (words == "yours" and body.over):
            change["parts"] = dict(asked.parts)
        if goes_another_way_now(act.data, asked):
            change["account"] = asked.account
        if not change:
            return view_of(act).model_copy(update={"waits": "yours" if words == "yours" else "same"})
        step = {"op": "act.edit", "id": act.id, "read_version": act.version, **change}
        cs = guard(lambda: apply_as_person(store, cfg, [step], "Changed the message that waits"))
        if body.secret_left_out and "parts" in change:
            secrets_kept.note_on_draft(store, cs)
        events.wrote()
        return view_of(need(act.id)).model_copy(update={"waits": "changed", "changeset": cs})

    def waiting_for_week(week: str) -> ActView | None:
        """The message for that week that still waits to go out, if there is one."""
        found = acts.of_week(store.read(), week)
        return view_of(found) if found is not None and found.data["status"] in acts.WEEK_WAITING else None

    @r.post("/acts")
    def draft(body: ActDraftIn) -> ActView:
        """The person drafts an act, applied as theirs with the account and channel chosen as the engine does: the
        account named, else the one the message or invitation came in on. Acting off for the account makes it a Copy
        act (`copied_because`). Nothing is sent. A draft its channel can't carry (proposing a time through a plain
        mailbox, a move the channel doesn't do) is refused with the reason. The week's message (`week`) is drafted
        once: asked for again while it waits, the one that waits is the answer. So is any act that already waits to do
        the same thing for the same people in the same words (`waits` "same"); a reply or a forward asked for with other
        words changes the one that waits, which needs its yes again (`waits` "changed", with the change Undo takes),
        unless the person changed its words where it waits: then it stays as it is (`waits` "yours") until `over` is
        asked."""
        view = store.read()
        if body.week is not None and (waits := waiting_for_week(body.week)) is not None:
            return waits
        what = body.action or ACT_ACTIONS[body.kind][0]
        account = body.account
        if account is None:
            ids = [body.in_reply_to] if what in ACT_REPLY_ACTIONS and body.in_reply_to else list(body.about)
            came_in = {a.lower(): a for rid in ids if (a := act_accounts.of_record(view, store, cfg, rid))}
            if len(came_in) > 1:
                raise HTTPException(status_code=409, detail=said("routes.these_came_in_on_different_accounts_draft"))
            account = next(iter(came_in.values()), None)
            if account is None and what in ("send", "create"):
                account = act_accounts.last_picked(view)
        if body.answer == "propose" and account is not None and act_accounts.kind_of(account) == act_accounts.MAILBOX:
            raise HTTPException(status_code=409, detail=NO_PROPOSE)
        check_typed(body.recipients)
        recipients = [r.model_dump(mode="json", exclude_none=True) for r in body.recipients]
        if body.kind == "message" and not recipients and what in ("reply", "reply_all") and body.in_reply_to:
            recipients = reply_recipients.of_message(ws, view, cfg, body.in_reply_to, what)
        target = {
            "kind": body.kind,
            "action": body.action,
            "recipients": recipients,
            "about": body.about,
            "folder": body.folder,
            "label": body.label,
            "folder_name": folder_lists.named(account, "folder", body.folder, worker.now())
            if body.kind == "mailbox"
            else None,
            "label_name": folder_lists.named(account, "label", body.label, worker.now())
            if body.kind == "mailbox"
            else None,
            "answer": body.answer,
            "proposed_start": body.proposed_start,
            "proposed_end": body.proposed_end,
            "calendar": body.calendar or (OWN_CALENDAR if body.kind == "calendar" and what == "create" else None),
            "when": body.when,
            "start": body.start,
            "end": body.end,
            "title": body.title,
            "alarm_minutes": body.alarm_minutes,
        }
        carrier = serving(account, body.kind, what) if account else None
        op: dict[str, Any] = {
            "op": "act.draft",
            "channel": carrier[0] if carrier else COPY.name,
            "target": {k: v for k, v in target.items() if v not in (None, [])},
            "parts": body.parts,
        }
        if account:
            op["account"] = account
        if body.in_reply_to:
            op["in_reply_to"] = body.in_reply_to
        if body.week:
            op["week"] = body.week
        try:
            asked = ActDraftOp.model_validate(op)
        except ValidationError as err:
            # The rule's own words ("a move names the folder"), never the raw input the validator echoes.
            reason = "; ".join(str(e["msg"]).removeprefix("Value error, ") for e in err.errors())
            raise HTTPException(status_code=409, detail=reason) from None
        with drafting:
            if body.week is None and (answer := waits_already(asked, body)) is not None:
                return answer
            try:
                cs = guard(lambda: apply_as_person(store, cfg, [op], "Drafted what goes out"))
            except HTTPException:
                # Another press made the week's message at the same moment: that one is the answer.
                if body.week is not None and (waits := waiting_for_week(body.week)) is not None:
                    return waits
                raise
        if body.secret_left_out:
            secrets_kept.note_on_draft(store, cs)
        events.wrote()
        made = store.read().get("changeset", cs).data["ops"][0]["records"][0]["id"]
        return view_of(need(made))

    def _recheck_approved() -> None:
        """A yes whose act changed since (an address moved) no longer stands: it goes stale before acts are read."""
        if Publisher(store, cfg, now=worker.now).stale_check():
            events.wrote()

    @r.get("/acts")
    def list_acts(
        status: Annotated[list[str] | None, Query()] = None, limit: Annotated[int | None, Query(ge=1)] = None
    ) -> ActListView:
        """The acts, newest first; with `status` (repeat it for several), only those in one of those states (Waiting to
        go out reads draft, approved, stale, failed and uncertain), and with `limit`, at most that many."""
        _recheck_approved()
        view = store.read()
        found = view.find_any("act", "status", status) if status else view.list("act")
        found.sort(key=lambda a: int(a.id.rpartition("-")[2]), reverse=True)
        return ActListView(acts=[view_of(a) for a in found[:limit]])

    @r.get("/acts/{act_id}")
    def read_act(act_id: str) -> ActView:
        """One act: its exact content and target, the fingerprint a yes would cover and the recipients called out."""
        _recheck_approved()
        return view_of(need(act_id))

    @r.post("/acts/{act_id}/approve")
    def approve(act_id: str, body: ActApproveIn) -> ActResultView:
        """The person's yes on this exact act: the fingerprint their screen showed and the recipients called out they
        acknowledged. Nothing is sent. A different fingerprint, or a recipient not acknowledged, is refused."""
        need(act_id)
        op = {"op": "act.approve", "id": act_id, "fingerprint": body.fingerprint, "acknowledged": body.acknowledged}
        cs = guard(lambda: apply_as_person(store, cfg, [op], "Said yes to what goes out"))
        events.wrote()
        return ActResultView(id=act_id, status=status_of(act_id), changeset=cs)

    @r.post("/acts/{act_id}/allow-sides")
    def allow_sides(act_id: str, body: ActAllowSidesIn) -> ActView:
        """The person's tick on the information the act uses from other sides: exactly the sides it shows (and a side
        that could not be told, when it has one), recorded as theirs with Undo; with `allow` false, the tick is taken
        back. The act's fingerprint changes with it, so the screen reads it again before the yes. A change to the act
        voids the tick."""
        found = need(act_id)
        data = found.data
        op = {
            "op": "act.allow_sides",
            "id": act_id,
            "sides": list(data.get("added_sides") or []) if body.allow else [],
            "unknown": bool(data.get("sides_unknown")) and body.allow,
            **({"fingerprint": body.fingerprint} if body.allow and body.fingerprint is not None else {}),
        }
        guard(lambda: apply_as_person(store, cfg, [op], "Allowed information from other sides in a message"))
        events.wrote()
        return view_of(need(act_id))

    @r.post("/acts/{act_id}/edit")
    def edit(act_id: str, body: ActEditIn) -> ActView:
        """The person's own change to a draft: its content, who it goes to or the account that sends it, whichever are
        given. It clears any yes: the act is a draft again and needs a new one, and Undo puts back what was there. A
        version that is not the one now is refused. A message the person was to copy goes by the channel that serves
        the account named, when acting is on for it."""
        found = need(act_id)
        check_typed(body.recipients or [], {r["address"] for r in found.data["target"].get("recipients") or []})
        change = body.model_dump(mode="json", exclude_none=True)
        summary = act_twins.REWORDED if body.parts is not None else "Changed who an act goes to or what sends it"
        guard(lambda: apply_as_person(store, cfg, [{"op": "act.edit", "id": act_id, **change}], summary))
        events.wrote()
        return view_of(need(act_id))

    @r.post("/acts/{act_id}/name-is-a-person")
    def name_is_a_person(act_id: str) -> ActView:
        """The person's answer for content held because it credits the assistant: the name it holds is someone's, so
        they join People and the content is no longer held. Nothing is sent; their yes is asked as for any act."""
        found = need(act_id)
        name = acts.credited_name(store.read(), cfg, found.data)
        if name is None:
            raise HTTPException(status_code=409, detail=said("routes.nothing_in_this_act_credits_the_assistant"))
        op = {"op": "person.add", "full_name": name}
        guard(lambda: apply_as_person(store, cfg, [op], f"Added {name} to People"))
        events.wrote()
        return view_of(need(act_id))

    @r.post("/acts/{act_id}/withdraw")
    def withdraw(act_id: str) -> ActResultView:
        """Take an act back: it will not go. Undo brings it back as it was."""
        need(act_id)
        cs = guard(lambda: apply_as_person(store, cfg, [{"op": "act.withdraw", "id": act_id}], "Took it back"))
        events.wrote()
        return ActResultView(id=act_id, status=status_of(act_id), changeset=cs)

    @r.post("/acts/{act_id}/send")
    @waits_outside
    def send(act_id: str, body: ActApproveIn) -> ActResultView:
        """Approve and send in one, after the yes. An act already approved is sent as it stands, and only when the
        fingerprint named is the one the yes covers; one already sent on this yes answers that it is, and nothing goes
        twice. The publisher checks again at send time."""
        found = need(act_id)
        cs: str | None = None
        if already(found, body.fingerprint):
            return ActResultView(id=act_id, status=found.data["status"], replies=replies_of(act_id))
        if found.data["status"] != "approved":
            op = {"op": "act.approve", "id": act_id, "fingerprint": body.fingerprint, "acknowledged": body.acknowledged}
            cs = guard(lambda: apply_as_person(store, cfg, [op], "Said yes to what goes out"))
        elif found.data["approved"]["fingerprint"] != body.fingerprint:
            raise HTTPException(status_code=409, detail=said("routes.this_act_is_different_from_the_one"))
        sent = guard(lambda: Publisher(store, cfg, now=worker.now).send(act_id))
        events.wrote()
        replies = replies_of(act_id)
        return ActResultView(id=act_id, status=sent.status, reason=sent.reason, changeset=cs, replies=replies)

    @r.post("/acts/{act_id}/archive-folder")
    @waits_outside
    def archive_folder(act_id: str, body: ActArchiveFolderIn) -> ActResultView:
        """The folder the person picked for an Archive refused because its mailbox had none to archive to: it is kept
        as the mailbox's archive folder, and the messages are filed there. The pick is the person's yes on the act
        they were shown. A folder the mailbox doesn't have now, or a mailbox that can't be asked, is refused and
        changes nothing."""
        found = need(act_id)
        asked = pick_folder(found.data)
        if asked is None:
            raise HTTPException(status_code=409, detail=said("routes.no_archive_folder_to_pick"))
        if acts.current_fingerprint(store.read(), store.plugins, found.data)[0] != body.fingerprint:
            raise HTTPException(status_code=409, detail=said("routes.this_act_is_different_from_the_one"))
        codes = act_codes.codes(store, cfg, found.data)
        if (why := act_codes.problem(cfg, codes, body.acknowledged, several=False, standing=False)) is not None:
            raise HTTPException(status_code=409, detail=why)
        settings = mailbox_settings(found.data["account"])
        try:
            folder = list_folders(settings).find(body.folder)
        except ConnectorError as err:
            raise HTTPException(status_code=409, detail=source_trial.plain_reason(err, settings.host)) from None
        if folder is None or folder == asked.reading:
            raise HTTPException(status_code=409, detail=said("routes.choose_a_folder_from_the_list"))
        guard(lambda: archive_folders.keep(ws, cfg, store, asked.source, folder, os.environ))
        worker.apply_live()
        now = acts.current_fingerprint(store.read(), store.plugins, found.data)[0]
        op = {"op": "act.approve", "id": act_id, "fingerprint": now, "acknowledged": body.acknowledged}
        cs = guard(lambda: apply_as_person(store, cfg, [op], "Said yes to what goes out"))
        sent = guard(lambda: Publisher(store, cfg, now=worker.now).send(act_id))
        events.wrote()
        return ActResultView(id=act_id, status=sent.status, reason=sent.reason, changeset=cs)

    @r.post("/acts/{act_id}/undo")
    @waits_outside
    def undo(act_id: str) -> ActResultView:
        """Take back a sent act where its channel can (a mailbox act, an event it created): the person's request is
        recorded as theirs, then the channel is asked once. A refusal or no answer leaves the act sent, with the reason
        on it. A sent message, or a change or answer others were told of, is refused."""
        if need(act_id).data["status"] == "undone":
            return ActResultView(id=act_id, status="undone")
        cs = guard(lambda: apply_as_person(store, cfg, [{"op": "act.undo", "id": act_id}], "Asked to take it back"))
        result = guard(lambda: Publisher(store, cfg, now=worker.now).undo(act_id))
        events.wrote()
        return ActResultView(
            id=act_id, status=status_of(act_id), reason=result.reason, unclear=result.unclear, changeset=cs
        )

    @r.post("/acts/{act_id}/settle")
    @waits_outside
    def settle(act_id: str, body: ActSettleIn) -> ActResultView:
        """The person's answer for an act the app can't confirm went out (or one they carried out themselves): `sent`
        marks it sent; `again` approves it again as it is and sends it, or, when what the yes covered changed, makes it
        stale and needs a new yes. Undo takes `sent` back."""
        need(act_id)
        name = "act.confirm_sent" if body.answer == "sent" else "act.resend"
        # A reply that did go out ends the to-do that asked for it, in the same change, so Undo takes both back.
        ends = reply_sent.endings(ws, store.read(), act_id) if body.answer == "sent" else []
        cs = guard(lambda: apply_as_person(store, cfg, [{"op": name, "id": act_id}, *ends], "Said whether it went out"))
        if body.answer == "sent":
            reply_sent.went_out(store, cfg, act_id)  # what the reply was joined with stops asking for it
        events.wrote()
        if body.answer == "again" and status_of(act_id) == "approved":
            sent = guard(lambda: Publisher(store, cfg, now=worker.now).send(act_id))
            events.wrote()
            replies = replies_of(act_id)
            return ActResultView(id=act_id, status=sent.status, reason=sent.reason, changeset=cs, replies=replies)
        return ActResultView(id=act_id, status=status_of(act_id), changeset=cs, replies=replies_of(act_id))

    return r
