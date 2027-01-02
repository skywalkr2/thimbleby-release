"""Today's queue: what needs the person, ranked (design 7.7).

One line per thing to do, each starting with what to do. Lines fall in groups, in this order: decide (decisions and
everything held for the person), risk (work that failed, the person's overdue to-dos), review (the assistant's work and
incoming changes to look over), send (messages to send and people to follow up with), and last setup (what first-run
setup has not finished: never counted among what needs the person today). Within a group the line that
has waited longest, or is due first, comes first. Nothing here calls AI or reaches a service; it reads records only.
Plugin Today lines and stage lines are added by the screen into their groups.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from engine import (
    action_reads,
    action_work,
    answer_hold,
    areas,
    attention_learning,
    called_off,
    dated_facts,
    day_capacity,
    day_clashes,
    draft_offer,
    endings,
    held_ask,
    held_copies,
    invitation_lines,
    meeting_prep,
    message_endings,
    move_groups,
    name_asks,
    new_terms,
    not_added,
    offer_mail,
    patterns,
    people_memory,
    people_to_add,
    person_facts,
    promises,
    provenance,
    question_sent,
    release_hours,
    reminder_lines,
    reply_lines,
    reply_sent,
    review_batches,
    running,
    sender_link,
    sent_version,
    side_needed,
    sides,
    since_yesterday,
    source_intake,
    stalled_work,
    suggestions,
    to_you,
    todo_now,
    watch,
    week_plan,
)
from engine.ai.pricing import is_flat
from engine.ai.spending import ACCOUNT_CHECK
from engine.blocked import holds_up, overdue_day
from engine.followups import ROUTING, sections
from engine.language_words import language_words
from engine.local_day import day_text, maybe_day
from engine.names import People
from engine.origin import from_outside
from engine.owners import suggest_owner
from engine.plugin_api import TODAY_GROUPS
from engine.scope import stance_of
from engine.storage.store import ByIdData, id_number
from engine.titles import Title, head_of, subject_of, title_for
from engine.today import zone
from engine.who_is import waits_on_nothing

#: The groups in the order the queue ranks them: the plugin-facing four, then the core's own last group, "setup" (what
#: setup has not finished yet: not something that needs the person today, and never counted among the things that do).
GROUPS: tuple[str, ...] = (*TODAY_GROUPS, "setup")
#: The most characters of the person's own words a line quotes.
NO_EFFECT_WORDS = 200


def _cut(words: str) -> str:
    """The person's own words on a line of Today, cut when they are long."""
    return words if len(words) <= NO_EFFECT_WORDS else words[: NO_EFFECT_WORDS - 1].rstrip() + "…"


#: The key of the one line that offers the people to add; a held add of a person a message names is answered there.
PEOPLE_LINE = "people_offers"


@dataclass
class Line:
    """One line of the queue. `key` is stable while the thing it stands for waits. `kind`: decision, question (one
    the person was asked), who_is (a name the assistant couldn't place; where one answer settles
    several messages, `count` of them and the other messages' lines in `parts`), owner (an action with no owner), held
    (an item waiting for the person's yes), go (a run waiting for the person's go), first_go (every run waiting for the
    first go in the workspace, as one line: `estimate_usd` is their total estimate and `unpriced` how many have
    none), catch_up_go (the learning runs for the catch-up list, held together for one go: `count` runs, their total
    `estimate_usd` and `unpriced` how many have none), intake_go (a newly added `source`, `subject` its label, taken in
    quietly: its `count` items held together for one go, their total `estimate_usd`, `unpriced` how many have none and
    `days` how far back its mail was read, none for a source with no mail), intake_review (what was found in a newly
    added `source`: `count` items with something to look over and their results counted in `outcome`, which replace
    the lines each would have had; the list opens in the details pane, and Dismiss there lets it go),
    batches (batches left unopened for `ui.today.fold_batches_after_days`, folded into one line: `count` of them,
    each a `review` or `intake_review` line in `parts`, oldest first), refused (and failed:
    several with one cause are one line, `count` of them, each in `items`, `state` no_person for that cause),
    restart (work held until the person
    restarts the app: `count` is how many requests wait), stuck (background work that stopped checking in:
    `waiting_since` is when it last did; the person restarts the app), handover (the synced folder can't be used until
    the person settles it: `state` is diverged, chosen or elsewhere and `text` the other computer), failed,
    paused (an AI account waiting for its usage limit to reset: `account`, `until` and `count` waiting), borrow (a
    question: every account a kind of work can use is paused, so may another kind of work's free `account` (with its
    `model`) take that work, the `tier`'s, until `until`, when the paused account `text` resets? `count` waiting items
    it would take, their `estimate_usd` together and `unpriced` how many have no price), offline (work
    that has waited for the network longer than the configured time: `count` waiting and `waiting_since`, when the
    oldest began), overdue, todo_now (one of the person's own to-dos that is for today: its id in `actions`, its
    words in `text` and `subject`; with `state` due it is due today (`due`, and `at` when it is due at a meeting of
    today), with `state` urgent somebody says it can't wait and it has no day (`person`, or `sender` the name as written
    when nobody known has it). What `ui.today.due_lines` of them leave over is one line of the same kind: `count` of
    them, each one's line in `parts`, and `state` mixed when some are due and some urgent),
    account_check (an AI account in a fallback chain that can't stand in yet: its `account`, the
    `tier` whose chain it is in, its `model`, and `check_failed` when its last check failed rather than it never having
    been checked),
    work_access (an account the person answered "Not now" about reading their work mail and notes: its `account`;
    Allow is POST /api/ai/accounts/{account}/allow-work),
    identity (an agent account whose sign-in changed or doesn't fit the work waiting on it: its `account`; with `state`
    changed, the sign-in found now in `text` and the recorded one in `subject`, to keep or sign in again; with `state`
    level, the sign-in in `text` (none when unknown), the levels of the waiting work in `names` and how many requests
    wait in `count`),
    switch_failed (a switch of the `tier`'s account or model whose finished check found problems: the new
    `account`, the earlier one in `text`, `count` cases that didn't come out right with the first of them in `names`;
    `waiting` when the earlier account is out of credit),
    account_move (a saved account that uses the generic connection to a service that has its own: its `account`, the
    service's name in `subject`; Move shows the identity the new connection signs in as and checks it first, Not now
    puts it off for good),
    model_watch (an account whose tiers have news about their models: `names` the tiers, `account`; with `state` newer,
    a newer model of the tier's own family exists, `candidates` maps each such tier to it, `usd_per_day` is what it
    would change in cost per day at the current use (none when a price isn't known), `reason` why it isn't moved to on
    its own: asks, costs_more, price_unknown, check_failed (`count` cases that didn't come out right, `check_failed`
    when the check couldn't finish) or check_cost (its check's `estimate_usd` is above the amount asked about); with
    `state` price, a tier's current model went up in price by `usd_per_day`),
    cost_gap (days when what an account's provider charged is well above the app's own figure: `account`, `count` days,
    `provider_usd` and `app_usd` over them; Open shows the comparison, Not now is POST
    /api/ai/costs/{account}/not-now), cost_read_failed (an account's report of what its provider charged failed three
    reads in a row: `account` and `state`, the kind of failure),
    model_moved (a tier moved on its own to a newer model of its family after a check passed: the new `account`, the
    earlier one in `text`, `usd_per_day` the change in cost; Keep clears it, Switch back restores the earlier model),
    credential (a key or sign-in that stops working on `due`, or already has: `credential_kind` is account or
    sign_in, `credential_name` its name, `waiting_days` the days left, below zero once it has passed, and `places`
    every place the same credential is used),
    moved (the questions a follow-on run asked the person about one move, as one line: `count` of them in
    `questions`, the move in `after_move`), review, unfiled (what the assistant filed under no project: `count` of
    them, with `state` which_side when a business is set: one question, personal or the business, whose name is in
    `subject`),
    rule_review (standing rules to look over: `count` flagged as never applying in `days`, their ids in `rules`,
    the always-sent section's `stable_size` against its `stable_budget`, and `moved` rules sent only with the runs they
    cover), people_offers (people the assistant offered to add after a look at who the person deals
    with: `count` of them; the person adds or leaves out each one; not shown while the person is still before the People
    screen in an open walkthrough), slow_work (the app gave up on the
    helper programs it builds the assistant's packets in, so background work runs in the app itself, more slowly: `text`
    says why in plain words, `since` when), failing_step (parts of the background work that keep failing while the rest
    goes on: `names` which parts, `count` how many and `waiting_since` when the first began to; the line offers Report a
    problem, never a restart, and goes once they work, or the person sends a report or sets it aside), ended (the last
    run of the app ended without quitting: `subject` its
    build, `waiting_since` when it was last seen; the line offers Report a problem and goes once the person sends a
    report or sets it aside), addon_off (an add-on the app turned off while it runs because it kept failing or its
    declarations can't be used, or the parts of a running one it turned off: `subject` the add-on's
    name, `text` why; Start again is POST /api/packs/{name}/start-again), addon_update (a newer version of an add-on
    that is on, one line for each release file: `subject` the add-on whose install takes the file, `names` every one it
    updates, `text` the version here and `version` the one offered; it goes once installed or put off), extractor (a
    kind of file that
    isn't being read: `file_kind` is the kind, and `text` why; or one file that couldn't be read for a cause of its own:
    `subject` its name, `file` the copy kept, and `unread` what puts it away; or, with `count` and no name, the files
    past the ones named, all in `unread`), source_unread (a source that has failed for longer than
    its usual gap, or whose own data is older than its normal refresh (`problem_kind` "old_data", `days_old` how
    many days old): `source` is its id, `subject` its label, `problem_kind` the kind of failure, `text` what went wrong
    and what to do, and `waiting_since` when it was last read, or first tried when it never was; for old data, when
    the data was made; `problem_kind` "quiet" for a source that expects change and got none), source_older_copy (a
    source serving a copy older than one it served before, so nothing is compared: `source`, `subject`, `at` when the
    copy was made, `waiting_since` when the newer one was last read; the button is "Use this copy from now on"),
    person_side (someone on two or more sides whose role, organization, team or stance has no word on which side it
    holds for: `person`, `subject` their name, `choices` the ids of the sides they are on with their names in `names`,
    in the same order, and "every side" as a further answer the screen words; until it is answered those values apply
    to no side's work),
    draft_offer (a draft the assistant offered for a to-do made from outside text: the to-do's id in `actions`, whom it
    would be to in `person`, what it is about in `text`, the input's words in `quote` and the input in
    `evidence_source`, and `offer_seen`, the version of the offer, which Create draft carries back (POST
    /api/actions/{id}/create-draft; Not now is POST /api/actions/{id}/decline-draft). `state` is offered (the person
    decides), drafting (the person said yes and the draft is being written) or drafted (the pending message is
    `offer_act`, and the line goes when it is approved, withdrawn or undone)),
    side_needed (outward work the person asked for in a note on no side: `request` is the note's request, `text` what
    was asked, one line, and `choices` the ids of the person's sides to pick from with their own names in `names`, in
    the same order; the pick drafts it on that side, and leaving it ends the line with nothing drafted),
    source_gone (a folder read that lacked every file the folder held, or nearly all, or a calendar read every event,
    and was held instead of taken as removals: `source`, `subject`, `count` files or events (`file_kind` is `event`
    for a calendar's), `waiting_since`; the answers are "They were removed" and "Wait for
    them to come back"), older_read (a read
    of a source's older mail that stopped after its tries and waits for the person: `source` is its id, `subject` its
    label, `count` the items taken in so far, `problem_kind` why it stopped and `waiting_since` when; the line's
    button carries it on from where it stopped), promise (one open
    action that needs a look: its id in `actions`, its words in `text`, its day in `due` (none when undated),
    `waiting_days` (days past its date, below zero while the date is ahead, or days with nothing heard when undated),
    and in `person` the one to chase, none when it is the person's own, with `stance`: who they are to the person, so
    the line says Chase or Waiting on; none for the person's own), reminder (an open action whose reminder has
    reached the person: its id in `actions`, its words in `text`, the moment it was set for in `at` on the person's
    clock, `late` when it came due and wasn't shown in time, `asleep` when the app also knows it was not running (the
    computer asleep or the app closed) when it came due, and in `snoozes` the choices that still have a time, each
    `choice` with the `at` it resolves to), reminder_digest (reminders that fell in quiet hours, or, by the person's
    choice, were missed, arriving together: `reminders` lists each with its action, words and `at`, `late` says which
    of the two it is, and `asleep` that the app knows it was not running for every one), reply (a reply owed, one open
    action: its id in `actions`, its words in `text`, the message's `subject`, who it is to in `person` or, for nobody
    known, `sender` as written with `sender_address`, and the drafted `reply` with `reply_reviewed`, or `reply_unread`,
    a draft to nobody known, or for a message that can't be read, that the person reads before they use it;
    `sender_unsaid` when nothing says who asked, and `reply_address` when the message asks for replies at another
    address than the one it is from; ranked by when the message came, oldest first),
    no_effect (the person's answer or correction to a question was handled twice and changed nothing: the question's
    title in `subject` and id in `question`, their own words in `text`; the line opens the question to answer again, and
    "Leave it" dismisses the request),
    sent_folder (a connected mailbox that reads no sent folder: its first source's id in `source`, the mailbox's name in
    `subject`;
    several mailboxes are one line with `count`, their sources in `sources` and names in `names`;
    the line opens where the source's folders are chosen, and Dismiss ends it for good),
    folder_rename (a folder made under the product's earlier name, found where the new default would be: `state` is
    backups or workspace, `subject` the folder as it is named now and `text` as it would be named; Rename is the
    person's own change and Keep stops the offer for good),
    update (a newer version of the app is ready: `subject` its version, `names` up to five lines of what changed,
    `at` its date and `text` the page of everything that changed, none when the release has none; Later is
    POST /api/update/later with Undo at POST /api/update/later/undo, and nothing here installs it),
    restore (a restore of a backup copy over the workspace: `state` pending while it waits for the restart that swaps it
    in, restored for the first look after it was (`text` the folder that holds what was there before), or not_restored
    when the swap didn't happen and the workspace is as it was (`text` says why); `at` is the moment the workspace
    goes back to, or went back to; Restart now is POST /api/restart, Cancel POST /api/backups/restore/cancel, Put back
    what was there before POST /api/restore/put-back and Dismiss POST /api/restore/dismiss),
    sent_check (a message the person copied that no sent message has matched, asked about once a sent folder is
    being read: its copy's id in `sent_copy`, who it was for in `person`, what it covered in `questions` and
    `actions`),
    since_yesterday (what the assistant or a rule did that the person hasn't looked over, one line for all of it:
    `count` entries, counted by act in `outcome`; Look over opens the list), send or nudge.
    escalate (the one thing a person still hasn't answered after `ui.followups.escalate_after_chases` follow-ups, as a
    suggestion to ask someone else: its id in `questions` or `actions`, its words in `text`, who hasn't answered in
    `person`, the follow-ups it has had in `count` and the days since the last word in `waiting_days`), stale (the
    person's own open to-dos with no date that nothing has changed for `ui.today.stale_after_days`, one line for each:
    its id in `actions`, the days untouched in `waiting_days` and its own words in `subject`), work_draft (what the
    assistant wrote for one to-do and nobody has used yet: its id in `actions`, its words in `subject` and the version
    of the text in `draft`), needs_date (one line for
    the person's own to-dos added in the last `steward.dates.undated_line_days` days
    with no date: `count` of them, their ids in `actions`, and a single one's own words in `subject`, which the line
    names and opens; several open the to-dos screen's "Needs a date" group), terms
    (the questions about unknown words that wait for an answer, as one line: `count` of them, their ids in `questions`).
    nudge is the one follow-up line for a person the person is waiting on (`count` of their items, `overdue` how many
    are past their date and `due` the oldest of those, `due_items` the to-dos that are overdue or due within
    `ui.followups.action_due_within_days`, earliest first (each its `id`, `text`, `due` and whether it is
    `overdue`), which the line names, `waiting_days` the longest wait, `replies` the most replies without an answer
    any of its promises has had, which the line says), opening the one message to them. A promise
    line says its `replies` the same way.
    tie (a calendar entry proposed for an open to-do, because its title and the to-do's words contain one another on the
    to-do's day: the to-do's id in `actions`, its words in `text`, the entry's id in `entry`, its title in `other` and
    its day in `due`; Tie it is POST /api/actions/{id}/tie and Not this POST /api/actions/{id}/not-this),
    guests (the known people a plain calendar entry's title names, proposed as on it: the entry's id in `entry`, its
    title in `text`, the people's names in `names` and its day in `due`; Yes is POST /api/events/{id}/guests/confirm
    and Not them POST /api/events/{id}/guests/not-them),
    attention (the person has put off one kind of suggestion enough times that Today asks whether to quiet it into the
    morning brief, or stop offering it: the kind in `text`, how many times in `count`, `state` quiet or stopped; Quiet
    them is POST /api/attention/{kind}/quiet (or /stop) and Keep showing POST /api/attention/{kind}/keep, both with
    Undo),
    invitation (a calendar entry that came as an invitation and has not been answered, starting soon: its id in `event`,
    its title in `text`, who invited in `subject`, `at` when it starts; the entry's page answers it), meeting_prep (a
    calendar entry with other people on it that starts soon: its id in `event`, its title in `text`, `at` when it
    starts, `names` the known people coming, `count` how many others are on it and `open_items` how many
    things are open with them; it opens the entry's page and goes when the entry starts), meeting_capture (an entry
    with other people on it that has ended and has nothing written down: `event`, `text` and `at` when it ended; it goes
    when the person writes down what happened or says there is nothing to note), quiet_promise (an open promise that
    has had no news for `steward.people.quiet_promise_days`: its id in `actions`, its words in `text`, `person` to
    follow up with, `state` to when the person promised it to them or from when they promised it to the person, `due`
    its day when it has one and `waiting_days` the days with no news).
    pack_tier (a tier an add-on declared for its own work, `tier` its id and `subject` its label, that the person hasn't
    mapped to an account: its work runs on the core tier named in `text` until they do, `count` kinds of work),
    backup (no backup that works: `state` is unset for none set up,
    key_pending for a key made at setup that waits to be saved (nothing is copied until then), folder_missing for a
    folder that isn't there (`subject` its name, `since` when the copy kept on this computer was made), unlocked for
    copies going to a folder with no key (asked once: it goes when a key is set or the person says Not now; `subject`
    the folder), never for none yet, failed for a try that failed and none before it, overdue for a last one older than
    `storage.backups.every_hours` twice over, whose age in hours is `age_hours`), whose (what was made with its place
    left open waits for the person to say whom it is from, or which side they are on: `state` which of those it asks
    (new, who, side, sender, item), `subject` the sender's name, `sender_address` their address, `person` their id when
    they are on file, `names` the items that wait and `count` how many; answered with POST /api/whose/answer),
    endings (the to-dos one message asks to close or drop, each with a plain yes or no: `count` of them, `subject` what
    the message is about, their ids in `actions` and the held line of each in `parts`; answered with POST
    /api/changesets/{id}/endings),
    same_person (two entries, or a sender and an entry, that are likely one person: `subject` and `person` the entry
    that would stay, `other` the second's name, `sender_address` a sender's address, `state` why (name, address, fits)
    and `text` what the two share; answered with POST /api/same-person/answer).
    `count` is how many things the line covers; `text` the decision, question or held item in one line; `subject` the
    one thing's own words when a review or overdue line covers exactly one (the screen titles it by them) and `did` what
    that one thing was, as the op's name and the item's own words (the screen says it in the past tense); `deciding`
    the keys of the Decide lines of a review line's own held ops, which the line leaves out of its count; `title`
    the input the line is about; `outcome` what the assistant did, counted by kind; `waiting` why the work stopped, as
    the engine said it."""

    key: str
    group: str
    kind: str
    count: int = 1
    text: str | None = None
    said: str | None = None
    title: Title | None = None
    person: str | None = None
    project: str | None = None
    due: str | None = None
    #: For a question or decision: when it is needed by (a day, or a day with a time, as the source said it), and the
    #: open work that waits on it (`blocks`: its action id and words), which the row names.
    needed_by: str | None = None
    blocks: list[dict[str, str]] = field(default_factory=list)
    #: Whether the line ranks ahead of an undated At-risk line (one with no time and the risk group's first place):
    #: the screen draws the rows it adds of that kind, such as accounts not being read, right after the lines marked so.
    ahead_of_undated_risk: bool = False
    waiting_days: int | None = None
    waiting: str | None = None
    subscription: bool = False
    #: For a paused line: why the account is held when it isn't a usage limit (`HOLD_KINDS`: a refused key, a sign-in
    #: that ended, a key not found, a program the service no longer lets run); None for a limit.
    hold_cause: str | None = None
    subject: str | None = None
    request: str | None = None
    changeset: str | None = None
    question: str | None = None
    op: int | None = None
    actions: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    outcome: dict[str, int] = field(default_factory=dict)
    did: dict[str, str | None] | None = None
    #: For a `batch_item` that is a draft: the drafted text, so the review shows what it asks to be approved.
    draft: str | None = None
    #: For a `batch_item`: the exact words of the input the op rests on, and the input they are in, so the review can
    #: open the evidence in place.
    quote: str | None = None
    evidence_source: str | None = None
    #: For a `batch_item` that couldn't be added: why, for the screen (`engine/not_added.py`).
    not_added: dict[str, str | None] | None = None
    #: For a line whose question the assistant's own continuing work can answer (the items it asks about get filed or
    #: closed as more is read): when such a line leaves, the screen says the assistant worked it out, not that it was
    #: settled elsewhere.
    assistant_settles: bool = False
    #: For a `batch_item` whose to-do or question is no longer as the assistant made it: where it stands now (`dropped`,
    #: `done`, `answered` or `gone`), whether the person's own hand did it, and the change that did it (Undo takes it
    #: back).
    settled: str | None = None
    settled_by_you: bool = False
    settled_change: str | None = None
    #: The op in `settled_change` that settled it: Undo takes back that op alone, never the rest of the change.
    settled_op: int | None = None
    #: For a `batch_item` that made a to-do, question or draft: the made record's kind and id, so two records with the
    #: same words are two rows.
    made: str | None = None
    #: For a held line: what the step does (`held_copies.key_of`), which joins copies made by several messages, and how
    #: many such copies the line stands for (one answer applies to each).
    copy_key: str | None = None
    copies: int = 0
    deciding: list[str] = field(default_factory=list)
    #: For a batch to look over (`review`, `intake_review`): what needs a look, one `batch_item` line for each (its
    #: `what` is action, question or draft; a `held` line for what waits for the person's yes), and the changesets
    #: Dismiss lets go (`review_batches.dismissable`). For `batches`, the batch lines folded into it, oldest first, in
    #: `parts`.
    what: str | None = None
    items: list[Line] = field(default_factory=list)
    parts: list[Line] = field(default_factory=list)
    changesets: list[str] = field(default_factory=list)
    untrusted: bool = False
    estimate_usd: float | None = None
    estimate_max_usd: float | None = None  # with `estimate_usd`: the most the work could cost (intake_go)
    unpriced: int = 0
    account: str | None = None
    until: str | None = None
    waiting_since: str | None = None
    #: For a line of messages to send: the day the oldest of them became ready to send, where the workspace is.
    ready_since: str | None = None
    state: str | None = None
    #: For a draft_offer: the version of the offer the person is shown (their Create draft carries it back), and the
    #: pending message once the draft exists.
    offer_seen: str | None = None
    offer_act: str | None = None
    rules: list[str] = field(default_factory=list)
    stable_size: int | None = None
    stable_budget: int | None = None
    moved: int | None = None
    days: int | None = None
    suggestion: dict[str, Any] | None = None
    held: dict[str, Any] | None = None
    after_move: dict[str, Any] | None = None
    #: For a line that follows from the person's answer to another (which side someone is on, once it is known who they
    #: are), or a review line that redoes work the person sent back: the keys of the lines it takes the place of, so a
    #: screen that had one open follows it to this one.
    replaces: list[str] = field(default_factory=list)
    tier: str | None = None
    model: str | None = None
    check_failed: bool | None = None
    file_kind: str | None = None
    #: For an extractor line about files: the kept copy it opens, and the files Put away and its Undo name.
    file: str | None = None
    unread: list[str] = field(default_factory=list)
    source: str | None = None
    problem_kind: str | None = None
    days_old: int | None = None
    credential_kind: str | None = None
    credential_name: str | None = None
    #: For a credential line of a sign-in: the address of the account to sign in again, when the add-on names one.
    credential_account: str | None = None
    places: list[str] = field(default_factory=list)
    #: For a sent_folder line that covers several mailboxes, their sources' ids (their names are in `names`); for an
    #: intake_go line, every source of the account its Start sets off.
    sources: list[str] = field(default_factory=list)
    #: For an intake_go line: a source's older mail is still being looked up, and Start agrees to that as well.
    more_coming: bool = False
    names: list[str] = field(default_factory=list)
    #: For an addon_update line: the version offered.
    version: str | None = None
    #: For an offered area: the subjects of the messages waiting with it, newest first.
    mail: list[str] = field(default_factory=list)
    #: For an offered area: of how many items each of `names` is one row, and of how many messages each of `mail` is.
    names_told: list[int] = field(default_factory=list)
    mail_told: list[int] = field(default_factory=list)
    usd_per_day: float | None = None
    #: For a cost_gap line: what the provider charged and what the app worked out, over its days, in US dollars.
    provider_usd: float | None = None
    app_usd: float | None = None
    reason: str | None = None
    candidates: dict[str, str] = field(default_factory=dict)
    at: str | None = None
    late: bool | None = None
    #: For a late reminder, or a line of the ones that were missed: the app knows it was not running when each came due
    #: (the computer asleep or the app closed). Without that, the line says only that it is overdue.
    asleep: bool | None = None
    snoozes: list[dict[str, str]] = field(default_factory=list)
    #: For a line about a promise gone quiet or a dated fact: the days it can be put off for, each `days` and the day it
    #: returns (`on`).
    snooze_days: list[dict[str, Any]] = field(default_factory=list)
    reminders: list[dict[str, str]] = field(default_factory=list)
    reply: str | None = None
    reply_reviewed: bool | None = None
    #: Whether a password, a code or an account number was left out of the drafted `reply`, said beside it.
    secret_left_out: bool | None = None
    #: For a reply line: what the message asks (the assistant's own recorded words, else none), the message's first
    #: lines, and where the message can be opened.
    reply_asks: str | None = None
    reply_message: str | None = None
    origin: dict[str, Any] | None = None
    sender: str | None = None
    #: For a reply line to nobody known: the address the message is from, the person whose name it gives at an address
    #: that isn't theirs, and the draft the person hasn't read yet (`reply` is then empty).
    sender_address: str | None = None
    sender_alike: str | None = None
    reply_unread: str | None = None
    reply_from: list[dict[str, str]] = field(default_factory=list)
    reply_needs: str | None = None
    #: For a reply line: nothing says who asked, and where a reply goes when that isn't the address the message is from.
    sender_unsaid: bool | None = None
    reply_address: str | None = None
    #: For the question of who something is from: the replies owed among what waits on it, which can be read before it
    #: is answered.
    reply_actions: list[str] = field(default_factory=list)
    #: For a reply line: who on the message a reply to everyone can't reach, each as the message wrote them.
    reply_leaves_out: list[str] = field(default_factory=list)
    stance: str | None = None
    sent_copy: str | None = None
    draft: str | None = None  # a work_draft line's draft: the version of the text that waits
    overdue: int = 0
    due_items: list[dict[str, Any]] = field(default_factory=list)
    replies: int = 0
    age_hours: float | None = None
    event: str | None = None
    open_items: int | None = None
    #: For a capacity line, the free minutes left today (`minutes`) and the effort due today (`needed_minutes`); for a
    #: clash line, the minutes of overlap or the travel time short (`minutes`) and the other meeting's title (`other`),
    #: with the entry to open in `entry`.
    minutes: int | None = None
    needed_minutes: int | None = None
    other: str | None = None
    entry: str | None = None
    #: For a clash line, each meeting's calendar (the source's name; none for the app's own), when it starts and ends
    #: on the person's clock, and the second one's entry to open.
    source_name: str | None = None
    other_source_name: str | None = None
    starts: str | None = None
    ends: str | None = None
    other_starts: str | None = None
    other_ends: str | None = None
    other_entry: str | None = None
    #: For a clash line whose meeting is a connected calendar's event the app keeps no entry for: the page of what its
    #: calendar says (the event and the date of it), and the calendar's own address to open it there.
    event_page: str | None = None
    #: For a line about one date of the person's own repeating entry (`event`, or `entry` and `other_entry` of a clash):
    #: when its rule had that date.
    occurrence: str | None = None
    other_occurrence: str | None = None
    other_event_page: str | None = None
    calendar_link: str | None = None
    other_calendar_link: str | None = None
    #: The side the line is on when its own fields don't say (a clash: the side its meetings are on; design 6.32).
    side: str | None = None
    #: Every side the line is on, for one about entries on more than one (a clash between two calendars that serve
    #: different sides): the side filter shows it under each. Empty for a line on one side or none.
    sides: list[str] = field(default_factory=list)
    #: For a clash line, the key of every clash in its run (`key` is its first), so a briefing built for one side, which
    #: names a clash by its own key, finds the line that holds it.
    holds: list[str] = field(default_factory=list)
    #: For a travel clash line, the travel time asked for between the two places (`travel_minutes`) and where each
    #: meeting is (`place`, `other_place`).
    travel_minutes: int | None = None
    place: str | None = None
    other_place: str | None = None
    #: For a date_reminder line: the dated fact it is about (`due` is its day, `state` its kind, `at` the reminder).
    fact: str | None = None
    #: For a quiet_promise line: whether somebody said they would do it, or it was only asked for.
    promised: bool | None = None
    #: What its day asks of the person (`Fact.on_asks`): act, use, or None when nobody said.
    asks: str | None = None
    #: For a date_reminder line: a few everyday words that the day itself follows (`Fact.on_line`), when it has them.
    plain: str | None = None
    #: Every fact that tells of the same thing, oldest first: putting the line away puts them all away.
    facts: list[str] = field(default_factory=list)
    #: For a pattern line, a stale line and the like: the choices the line offers, in order, as ids the screen words.
    choices: list[str] = field(default_factory=list)
    since: str = ""


def _one_line_per_cause(found: dict[tuple[str, str, str | None, str | None], list[Line]]) -> list[Line]:
    """Stopped requests with one known cause are one line with a count and the lines behind it in `items` (`state` is
    the cause's kind), never one line each; a request that stopped alone, or with no known cause, keeps its own line."""
    lines: list[Line] = []
    for (kind, group, cause_kind, waiting), members in found.items():
        # Only a known cause groups: two requests that stopped with the same general words may have stopped for
        # different reasons, so each keeps its own line.
        if len(members) == 1 or not cause_kind:
            lines.extend(members)
            continue
        lines.append(
            Line(
                key=f"{kind}:all:{cause_kind or waiting or ''}",
                group=group,
                kind=kind,
                count=len(members),
                waiting=waiting,
                state=cause_kind if cause_kind == "no_person" else None,
                items=members,
                since=min(m.since or "" for m in members),
            )
        )
    return lines


def _folder_lines(ws: Any, store: Any, cfg: Any, home: Path | None = None) -> list[Line]:
    """Lines about folders: a connected mailbox that reads no sent folder, and a folder made under the product's earlier
    name that is offered a rename once."""
    from engine import folder_rename, sent_folders

    lines: list[Line] = []
    private = ws.private_dir
    gone = sent_folders.dismissed(private)
    boxes = [box for box in sent_folders.missing(cfg, watch.connectors(store)) if box.source not in gone]
    if len(boxes) == 1:
        lines.append(
            Line(
                key=f"sent_folder:{boxes[0].source}",
                group="setup",
                kind="sent_folder",
                source=boxes[0].source,
                subject=boxes[0].label,
            )
        )
    elif boxes:
        # Mailboxes with the same missing folder are one line with a count and their names, not one line each.
        lines.append(
            Line(
                key="sent_folder:all",
                group="setup",
                kind="sent_folder",
                count=len(boxes),
                source=boxes[0].source,
                sources=[box.source for box in boxes],
                names=[box.label for box in boxes],
            )
        )
    if cfg.server.mode != "hosted":
        here = home or Path.home()
        for which in folder_rename.offers(cfg, private, ws.root, here):
            if which == folder_rename.BACKUPS:
                old, new = cfg.storage.backups.former_cloud_path, cfg.storage.backups.cloud_path
            else:
                old, new = [folder_rename.FORMER_FOLDER], [folder_rename.DEFAULT_FOLDER]
            lines.append(
                Line(
                    key=f"folder_rename:{which}",
                    group="decide",
                    kind="folder_rename",
                    state=which,
                    subject=folder_rename.shown(list(old)),
                    text=folder_rename.shown(list(new)),
                )
            )
    return lines


def _restore_lines(ws: Any, cfg: Any) -> list[Line]:
    """Lines about restoring a backup copy over the workspace (design 5.0): one while a restore waits for the restart
    that swaps it in, and one for how the last swap went (the workspace is back as it was then, or the swap didn't
    happen and why), until the person dismisses it."""
    from engine import restore_in_app

    here = zone(cfg)

    def local(stamp: str | None) -> str | None:
        return datetime.fromisoformat(stamp).astimezone(here).isoformat() if stamp else None

    lines: list[Line] = []
    staged = restore_in_app.pending(ws)
    if staged is not None:
        lines.append(
            Line(
                key="restore:pending",
                group="decide",
                kind="restore",
                state="pending",
                at=local(staged.made_at),
                since=staged.staged_at,
            )
        )
    noted = restore_in_app.note(ws)
    if noted is not None and noted.state == restore_in_app.RESTORED:
        lines.append(
            Line(
                key="restore:restored",
                group="review",
                kind="restore",
                state="restored",
                at=local(noted.made_at),
                text=noted.kept,
            )
        )
    elif noted is not None:
        lines.append(
            Line(
                key="restore:not_restored",
                group="risk",
                kind="restore",
                state="not_restored",
                at=local(noted.made_at),
                text=noted.reason,
            )
        )
    return lines


def _update_lines(ws: Any, cfg: Any) -> list[Line]:
    """The line that offers a newer version of the app, from what the last look at the release feed kept (with `state`
    manual when this copy isn't the installed app and can only point to the download), and the line that says the app
    was updated, until the person has seen it. With highlights still to be seen (`engine.whats_new`) that line names
    them and opens their page (`state` highlights), also when a new installer was run by hand."""
    from engine import app_update, update_offer, whats_new

    if cfg.server.mode == "hosted":
        return []
    lines: list[Line] = []
    found = update_offer.shown(ws, cfg)
    if found is not None:
        lines.append(
            Line(
                key=f"update:{found.version}",
                group="decide",
                kind="update",
                subject=found.version,
                names=found.notes,
                at=found.date or None,
                text=found.page,
                state=None if app_update.own_install() is not None else "manual",
                reason="other_key" if found.other_key else "early" if found.early else None,
            )
        )
    done = app_update.updated(ws)
    if new := whats_new.unseen(ws):
        lines.append(
            Line(
                key=f"updated:{whats_new.running()}",
                group="review",
                kind="updated",
                subject=whats_new.running(),
                names=[item["title"] for release in new for item in release["highlights"]][: update_offer.NOTE_LINES],
                at=str((done or {}).get("at") or "") or None,
                text=whats_new.page(ws),
                state="highlights",
            )
        )
    elif done is not None and isinstance(done.get("version"), str):
        notes = [n for n in done.get("notes") or [] if isinstance(n, str)]
        page = done.get("page")
        lines.append(
            Line(
                key=f"updated:{done['version']}",
                group="review",
                kind="updated",
                subject=done["version"],
                names=notes,
                at=str(done.get("at") or "") or None,
                text=page if isinstance(page, str) and page.startswith("https://") else None,
            )
        )
    return lines


def _addon_update_lines(ws: Any, cfg: Any) -> list[Line]:
    """One line for each release file with a newer version of an add-on that is on, until it is installed or put off."""
    from engine import addon_updates

    return [
        Line(
            key=f"addon_update:{update.ids[0]}:{update.version}",
            group="decide",
            kind="addon_update",
            subject=update.ids[0],
            names=list(update.names),
            text=update.have,
            version=update.version,
        )
        for update in addon_updates.shown(ws, cfg)
    ]


def _model_lines(store: Any, cfg: Any) -> list[Line]:
    """Lines about the accounts' models: a tier moved on its own that waits for Keep or Switch back, an account that
    could move to its service's own connection, and the news the weekly look kept (a newer model, a price rise)."""
    from engine.ai import model_watch, native_move, switch_check

    lines: list[Line] = []
    for tier, entry in sorted(switch_check.moved(store).items()):
        tiers = cfg.ai.tiers.get(tier)
        if tiers is None or tiers.use != entry.get("after"):
            continue  # the person has changed the tier since: there is nothing to keep or switch back
        lines.append(
            Line(
                key=f"model_moved:{tier}",
                group="decide",
                kind="model_moved",
                text=str(entry["before"]).partition("/")[0],
                account=str(entry["after"]).partition("/")[0],
                tier=tier,
                usd_per_day=entry.get("usd_per_day"),
                since=str(entry.get("at") or ""),
            )
        )
    if any(p.adapter == native_move.GENERIC and p.base_url for p in cfg.ai.providers.values()):
        from engine.setup import known_endpoints

        for move in native_move.candidates(cfg, known_endpoints(), store):
            lines.append(
                Line(
                    key=f"account_move:{move.account}",
                    group="decide",
                    kind="account_move",
                    account=move.account,
                    subject=move.service,
                )
            )
    for (account, state), offers in model_watch.shown_offers(cfg, store).items():
        tiers = sorted(offers)
        deltas = [
            offers[t].get("usd_per_day") if state == model_watch.NEWER else offers[t]["price_rise"]["usd_per_day"]
            for t in tiers
        ]
        reasons = [model_watch.reason_of(offers[t]) for t in tiers] if state == model_watch.NEWER else []
        checks = [offers[t].get("check_usd") for t in tiers]
        failed = [offers[t].get("check") or {} for t in tiers]
        lines.append(
            Line(
                key=f"model_watch:{account}:{state}",
                group="decide",
                kind="model_watch",
                account=account,
                state=state,
                names=tiers,
                candidates={t: offers[t]["candidate"] for t in tiers} if state == model_watch.NEWER else {},
                usd_per_day=None if any(d is None for d in deltas) else round(sum(deltas), 4),
                reason=next((r for r in model_watch.REASON_ORDER if r in reasons), None),
                estimate_usd=None if any(c is None for c in checks) else round(sum(checks), 4),
                count=sum(int(c.get("count") or 0) for c in failed) or 1,
                check_failed=any(c.get("state") == "unfinished" for c in failed) or None,
            )
        )
    return lines


def _cost_lines(store: Any, cfg: Any, now: datetime) -> list[Line]:
    """Lines about what an account's provider charged: one for the days when it is well above the app's own figure, and
    one for a report that has failed three reads in a row."""
    from engine.ai import cost_report

    lines: list[Line] = []
    for found in cost_report.failing(store, cfg):
        lines.append(
            Line(
                key=f"cost_read_failed:{found.account}",
                group="risk",
                kind="cost_read_failed",
                account=found.account,
                state=found.kind,
                since=found.since.isoformat(),
            )
        )
    for gap in cost_report.gaps(store, cfg, now):
        lines.append(
            Line(
                key=f"cost_gap:{gap.account}",
                group="decide",
                kind="cost_gap",
                account=gap.account,
                count=len(gap.days),
                provider_usd=gap.provider_usd,
                app_usd=gap.app_usd,
            )
        )
    return lines


#: The side choice for work on no side.
UNASSIGNED_SIDE = "unassigned"
#: The one-time line that asks to lock backups already going to a folder with no key (a put-off is kept under this key).
LOCK_BACKUPS_KEY = "backup_lock"


def _in_side(view: Any, cfg: Any, side: str | None) -> Any:
    """A test for the work a view of `side` may name, rank by or show the time of. In a named-side view only work
    on that side counts: a record whose side is not established is out, and so is anything on another side. The
    unassigned view keeps only work on no side. With no side, or in a workspace with one side, everything counts."""
    if side is None or not provenance.has_sides(view, cfg):
        return lambda record: True
    wanted = frozenset() if side == UNASSIGNED_SIDE else frozenset({side})

    def keep(record: Any) -> bool:
        theirs = provenance.sides_of_item(view, cfg, record.kind, record.id)
        return not theirs if not wanted else bool(theirs) and theirs <= wanted

    return keep


def _of_this_view(view: Any, in_scope: Any, kind: str, record_id: str) -> bool:
    """Whether a view of one side may name this record (`_in_side`)."""
    record = view.get(kind, record_id)
    return record is not None and in_scope(record)


def queue_split(
    ws: Any,
    store: Any,
    cfg: Any,
    now: datetime,
    handover: tuple[str, str] | None = None,
    stuck: str | None = None,
    side: str | None = None,
) -> suggestions.Split:
    """The queue's lines split by the attention rules (design 6.32): what shows on Today now, and the suggestions saved
    for the brief."""
    with store.read_scope():  # a caller outside a request (the worker) shares one memo too, as a request's reads do
        return suggestions.split(cfg, store.read(), _everything(ws, store, cfg, now, handover, stuck, side=side), now)


def queue(
    ws: Any,
    store: Any,
    cfg: Any,
    now: datetime,
    handover: tuple[str, str] | None = None,
    stuck: str | None = None,
    side: str | None = None,
) -> list[Line]:
    """Every line that needs the person now, in rank order, with the suggestions the attention rules hold back left out.
    `handover`: what stops the synced folder from being used, as the worker reports it (state and the other computer's
    name), which is a line of its own. `stuck`: when background work that stopped checking in last did,
    as the worker reports it, which is a line of its own. `side`: a side being viewed (`UNASSIGNED_SIDE` for
    work on no side), or None for every side; in a named-side view a row's reason, time and rank come only from that
    side's work."""
    return queue_split(ws, store, cfg, now, handover, stuck, side).shown


def held_for_hours(ws: Any, store: Any, cfg: Any, now: datetime) -> tuple[int, datetime | None]:
    """How many lines are held until the person's working hours, and when the first of them arrives; none and no time
    when holding is off or nothing waits (`steward.hold_outside_hours`)."""
    held: list[datetime] = []
    _everything(ws, store, cfg, now, held_out=held, held_only=True)
    return len(held), min(held, default=None)


def _source_of(reader: Any, kind: str, record_id: str) -> str | None:
    """The input a record came from, or None."""
    record = reader.get(kind, record_id)
    return record.data.get("source") if record is not None else None


def _by_person(request: Any) -> bool:
    """Whether a run is one the person started themselves: a note, a paste or a file they handed in."""
    return request is not None and request.data.get("origin") == "pm"


def _holds_held(change: dict[str, Any]) -> bool:
    """Whether a change has a step that waits for the person's yes."""
    return any(o.get("status") == "held" for o in change.get("ops") or [])


class _Requests:
    """The requests in play (`Tx.requests_in_play`) that the queue reads: those that await something, and the finished
    ones whose change holds a step for the person. Any other request in play is read by id when asked for, so what the
    queue reads doesn't grow with the finished work."""

    def __init__(self, reader: Any, held_changes: list[Any], leaving_looked_over: bool = False) -> None:
        self._reader = reader
        found = {r.id: r for r in reader.requests_awaiting(leaving_looked_over)}
        for request in reader.requests_of_changesets(c.id for c in held_changes):
            found.setdefault(request.id, request)
        self._found = dict(sorted(found.items(), key=lambda kv: (id_number(kv[0]) or 0, kv[0])))
        self._asked_for: dict[str, Any] = {}
        self._pm: set[str] | None = None

    def values(self) -> Any:
        return self._found.values()

    def get(self, request_id: str, default: Any = None) -> Any:
        if request_id in self._found:
            return self._found[request_id]
        if request_id not in self._asked_for:
            self._asked_for[request_id] = self._reader.request_in_play(request_id) if request_id else None
        found = self._asked_for[request_id]
        return default if found is None else found

    def pm_sources(self) -> set[str]:
        """The sources of the requests in play that the person's own notes made (read the first time it is asked)."""
        if self._pm is None:
            self._pm = self._reader.request_sources_of_origin("pm")
        return self._pm


class _ByChange:
    """The request in play that names a change, by the change's id (the latest when several do)."""

    def __init__(self, reader: Any, requests: _Requests) -> None:
        self._reader = reader
        self._requests = requests
        self._found: dict[str, Any] = {}
        ids = sorted({r.data["changeset"] for r in requests.values() if r.data.get("changeset")})
        self._known = ids
        self._fill(ids)

    def _fill(self, ids: list[str]) -> None:
        for request in self._reader.requests_of_changesets(ids):
            if request.data.get("changeset"):
                self._found[request.data["changeset"]] = self._requests.get(request.id) or request
        for each in ids:
            self._found.setdefault(each, None)

    def known(self) -> list[str]:
        """The changes named by the requests that were read whole."""
        return self._known

    def get(self, change_id: str, default: Any = None) -> Any:
        if change_id not in self._found:
            self._fill([change_id] if change_id else [])
            self._found.setdefault(change_id, None)
        found = self._found[change_id]
        return default if found is None else found


class _Changesets:
    """The given changes by id, read whole once, with any other read by id when asked for. It lists only the ones it
    was given (what the loops over changes act on), and answers `get` for any change that exists."""

    def __init__(self, reader: Any, ids: Iterable[str]) -> None:
        self._reader = reader
        self._known = {c.id: c.data for c in reader.shared_among("changeset", ids)}

    def get(self, change_id: str, default: Any = None) -> Any:
        if change_id in self._known:
            return self._known[change_id]
        found = self._reader.get("changeset", change_id) if change_id else None
        return found.data if found is not None else default

    def items(self) -> Any:
        return self._known.items()


class _Asked:
    """What a change's steps are already asked on a line of their own: step index to that line's key. Worked out for a
    change when it is asked for, from the lines, the side a step waits for and the questions its steps put."""

    def __init__(self, base: dict[str, dict[int, str]], changesets: _Changesets, on_a_line: dict[str, str]) -> None:
        self._base = base
        self._changesets = changesets
        self._on_a_line = on_a_line
        self._done: dict[str, dict[int, str]] = {}

    def get(self, change_id: str | None, default: Any = None) -> Any:
        if not change_id:
            return default
        if change_id not in self._done:
            asked = dict(self._base.get(change_id, {}))
            cs = self._changesets.get(change_id)
            outcomes = (cs or {}).get("ops", [])
            # A step held for the side a run on no side was for is asked on that one line, so its change doesn't count
            # it again.
            for outcome in outcomes:
                if side_needed.is_waiting(outcome) or side_needed.is_open(outcome):
                    asked.setdefault(outcome["index"], f"side_needed:{(cs or {}).get('request')}")
                elif people_to_add.is_hold(outcome):
                    # Someone a message names is offered in the one list of people to add, never as a row here.
                    asked.setdefault(outcome["index"], PEOPLE_LINE)
            for outcome in outcomes:
                if outcome.get("status") != "applied" or (outcome.get("op") or {}).get("op") != "question.add":
                    continue
                key = next(
                    (self._on_a_line[r["id"]] for r in outcome.get("records") or [] if r.get("id") in self._on_a_line),
                    None,
                )
                if key is not None:
                    asked[outcome["index"]] = key
            self._done[change_id] = asked
        return self._done[change_id] or default


def held_by_side(ws: Any, store: Any, cfg: Any, now: datetime) -> list[tuple[str | None, int, datetime]]:
    """The lines held until their side's hours, grouped by side (None for a line on no side): the side's id, how many
    wait and when the first of them arrives, in the order the sides are listed."""
    held: list[datetime] = []
    on: list[str | None] = []
    _everything(ws, store, cfg, now, held_out=held, held_sides=on, held_only=True)
    order = sides.side_ids(store.read(), cfg)
    found: dict[str | None, list[datetime]] = {}
    for at, side in zip(held, on, strict=True):
        found.setdefault(side, []).append(at)
    ranked = sorted(found, key=lambda s: order.index(s) if s in order else len(order))
    return [(s, len(found[s]), min(found[s])) for s in ranked]


def _paused_level(store: Any, waiting: list[Any]) -> str:
    """The most private level among the requests waiting on a paused account. Open when none names one."""
    from engine.dispatcher import _data_level

    order = ("open", "internal", "restricted")
    need = "open"
    for row in waiting:
        found = _data_level(store, row.data)
        if found in order and order.index(found) > order.index(need):
            need = found
    return need


def _everything(
    ws: Any,
    store: Any,
    cfg: Any,
    now: datetime,
    handover: tuple[str, str] | None = None,
    stuck: str | None = None,
    held_out: list[datetime] | None = None,
    side: str | None = None,
    held_sides: list[str | None] | None = None,
    held_only: bool = False,
) -> list[Line]:
    """Every line, in rank order, before the attention rules. `held_out` collects the arrival time of each line held for
    working hours. `side` is the side being viewed, or None for every side. The batches that hold only what was done
    (`review_batches.routine`) are not lines of Today: what the assistant did lists them. `held_only` is for the readers
    that want only what is held (`held_out`): the parts that only make lines of kinds that are never held are left out,
    and no lines come back."""
    if held_only and not cfg.steward.hold_outside_hours:
        return []  # nothing is held while holding is off
    with store.read_scope():
        return _lines_of_everything(ws, store, cfg, now, handover, stuck, held_out, side, held_sides, held_only)


def _lines_of_everything(
    ws: Any,
    store: Any,
    cfg: Any,
    now: datetime,
    handover: tuple[str, str] | None,
    stuck: str | None,
    held_out: list[datetime] | None,
    side: str | None,
    held_sides: list[str | None] | None,
    held_only: bool = False,
) -> list[Line]:
    today = now.astimezone(zone(cfg)).date()
    people = People(store, cfg)
    reader = store.read()
    in_scope = _in_side(reader, cfg, side)
    sources = ByIdData(reader, "source")
    skip = list(language_words(cfg.language, "title_skip"))

    titled: dict[tuple[int, int | None], Title] = {}

    def title(request: dict[str, Any], cs: dict[str, Any] | None) -> Title:
        # A request's title is read once for all the lines and rows that name it.
        key = (id(request), id(cs) if cs is not None else None)
        if key not in titled:
            titled[key] = _title(request, cs)
        return titled[key]

    def _title(request: dict[str, Any], cs: dict[str, Any] | None) -> Title:
        source = sources.get(request.get("source") or "")
        watched = (source or {}).get("watched") or {}
        head = head_of(ws.sources_dir, (source or {}).get("content_hash"))
        return title_for(
            request,
            source,
            cs,
            people=people,
            skip=skip,
            min_words=cfg.language.title_min_words,
            head=head,
            watched_kind=watched_kind(reader, watched.get("source"), watched.get("key")),
            subject=(
                subject_of(reader, request)
                if source is None and (request.get("origin") != "pm" or request.get("task") == "action-work")
                else ""
            ),
        )

    def held_line(req: Any, cs_id: str, cs: dict[str, Any], outcome: dict[str, Any]) -> Line:
        """A held op as the question the person is asked: its line under Decide, and its row in a batch."""
        return Line(
            key=f"held:{cs_id}:{outcome['index']}",
            group="decide",
            kind="held",
            text=outcome.get("label") or _op_text(outcome.get("op") or {}),
            title=title(req.data, cs),
            request=req.id,
            changeset=cs_id,
            op=outcome["index"],
            waiting=held_ask.reason_of(outcome),
            held=held_ask.of_outcome(
                reader,
                people,
                outcome,
                cfg=cfg,
                request=req.id,
                asked_at=cs.get("created_at"),
                now=now,
                outcomes=cs.get("ops", []),
            ),
            untrusted=cs.get("trust") == "untrusted",
            since=str(req.data.get("created_at") or ""),
            copy_key=held_copies.key_of(outcome),
        )

    def batch_items(req: Any, cs_id: str, cs: dict[str, Any], shown: list[dict[str, Any]]) -> list[Line]:
        """What needs a look in one request's changeset, as the rows of a batch: a to-do, a question or a draft the
        assistant made, and what waits for the person's yes, which is answered in the batch."""
        found: list[Line] = []
        named = title(req.data, cs)
        for outcome in shown:
            if outcome.get("status") == "held":
                found.append(held_line(req, cs_id, cs, outcome))
                continue
            made = next((r["id"] for r in outcome.get("records") or [] if r.get("kind") == "action"), None)
            todo = reader.get("action", made) if made else None
            owners = (todo.data.get("owners") or []) if todo is not None else []
            now = _settled_since(reader, outcome, people.pm)
            draft = (
                (outcome.get("op") or {}).get("text") if (outcome.get("op") or {}).get("op") == "text.draft" else None
            )
            quote = ((outcome.get("op") or {}).get("evidence") or {}).get("quote")
            found.append(
                Line(
                    key=f"item:{cs_id}:{outcome['index']}",
                    group="review",
                    kind="batch_item",
                    what=review_batches.item_kind(outcome),
                    text=outcome.get("label") or _op_text(outcome.get("op") or {}),
                    title=named,
                    person=(owners[0].get("person") if owners else None),
                    project=(todo.data.get("project") if todo is not None else None),
                    draft=str(draft) if draft else None,
                    quote=quote or None,
                    evidence_source=(str(req.data["source"]) if quote and req.data.get("source") else None),
                    settled=now[0] if now else None,
                    settled_by_you=bool(now and now[1]),
                    settled_change=now[2] if now else None,
                    settled_op=now[3] if now else None,
                    made=next(
                        (
                            f"{r.get('kind')}:{r.get('id')}"
                            for r in outcome.get("records") or []
                            if r.get("kind") in ("action", "question", "draft")
                        ),
                        None,
                    ),
                    request=req.id,
                    changeset=cs_id,
                    op=outcome["index"],
                    untrusted=cs.get("trust") == "untrusted",
                    since=str(req.data.get("created_at") or ""),
                )
            )
        # What the applier refused is listed too, as a row that says it was not recorded, so a count of refused things
        # always has the things beside it.
        for outcome in cs.get("ops") or []:
            if outcome.get("status") != "refused" or _look_word(cs, outcome, req.data.get("origin")) != "refused":
                continue
            if review_batches.already_there(reader, outcome):
                continue
            alike = review_batches.mine_alike(reader, outcome, people.pm)
            found.append(
                Line(
                    key=f"item:{cs_id}:{outcome['index']}",
                    group="review",
                    kind="batch_item",
                    what="refused",
                    not_added=not_added.why(outcome),
                    text=outcome.get("label") or _op_text(outcome.get("op") or {}),
                    title=named,
                    made=f"action:{alike}" if alike else None,
                    request=req.id,
                    changeset=cs_id,
                    op=outcome["index"],
                    untrusted=cs.get("trust") == "untrusted",
                    since=str(req.data.get("created_at") or ""),
                )
            )
        return found

    lines: list[Line] = []
    at_once: set[str] = set()  # the lines that count several things, one of them handed in by the person
    # A source failing for longer than its usual gap is one line of its own, which stands in for the question the
    # watcher files about the same source.
    unread: dict[str, Any] = {}
    runs_of = watch.failing_runs(store.read())  # one read for every failing source, not one each
    for watched_source in cfg.watch.sources:
        found = watch.unread(store, cfg, watched_source, now, runs_of=runs_of)
        if found is None:
            # A source whose own data is older than its normal refresh is never a clean "nothing new".
            old = watch.old_data(store, cfg, watched_source, now)
            if old is not None:
                from engine.sides import word as sides_word

                found = watch.Unread(
                    since=old.generated_at,
                    kind="old_data",
                    problem=sides_word(cfg, "read.old_data.hint"),
                    days=old.days,
                )
        if found is None and (quiet := watch.expected_change_missing(store, cfg, watched_source, now)) is not None:
            # A folder that was told to expect change, and got none, is never a clean "nothing new"; whether it is
            # still syncing can't be seen from here, and the line says so.
            from engine.sides import word as sides_word

            found = watch.Unread(since=quiet, kind="quiet", problem=sides_word(cfg, "read.quiet.hint"))
        if found is not None:
            unread[watched_source.id] = found
    held_changes = [c for c in reader.shared_mentioning("changeset", '"held"') if _holds_held(c.data)]
    # Today's own lines leave out a batch that is only to be looked over (it is Handled's): its request is not read.
    requests = _Requests(reader, held_changes, leaving_looked_over=True)
    # What a newly added source's intake found has one line for the whole source, not one for each item, until the
    # person opens the list.
    on = {s.id for s in cfg.watch.sources}
    intake_unseen = source_intake.unseen(reader, on)
    hidden = {r.id for found in intake_unseen.values() for r in found}
    by_changeset = _ByChange(reader, requests)
    # Only the changes of requests that await something, and those holding a held step, are read whole; any other one
    # asked for by id is read on its own.
    changesets = _Changesets(reader, [*by_changeset.known(), *(c.id for c in held_changes)])

    # What waits on a question: the open work held on it (`holds_up`, the one reading the chase and the lists share),
    # with the day that work is due.
    waiting_on: dict[str, list[dict[str, str]]] = {}
    for blocked_id, held_ids in holds_up(reader, people, today).items():
        for held_id in held_ids:
            held_action = reader.get("action", held_id)
            if not in_scope(held_action):
                continue
            waiting_on.setdefault(blocked_id, []).append(
                {
                    "action": held_id,
                    "text": held_action.data.get("text") or "",
                    **({"due": str(held_action.data["due"])} if held_action.data.get("due") else {}),
                }
            )

    # Decide: questions to the person (decisions, questions, who-is and owner questions).
    for q in reader.list("question"):
        d = q.data
        if d.get("to") != people.pm or people.pm is None or d.get("status") != "open":
            continue
        if answer_hold.is_put_off(reader, d, today, zone(cfg)):
            continue  # the person put it off to a later day: it is back on that day
        resolves = d.get("resolves") or {}
        about = resolves.get("kind")
        line = Line(key=f"question:{q.id}", group="decide", kind="question", text=d["title"], question=q.id)
        line.project = (d.get("projects") or [None])[0]
        line.needed_by = d.get("needed_by") or None
        line.blocks = waiting_on.get(q.id, [])
        line.since = _created(reader, "question", q.id)
        if about == "held-op":
            if waits_on_nothing(reader, q):
                continue  # every to-do it was about has ended or was taken back
            cs_id = resolves.get("changeset")
            line.kind, line.changeset, line.op = "who_is", cs_id, resolves.get("op")
            line.actions = list(resolves.get("actions") or [])
            line.text = resolves.get("name") or d["title"]
            req = by_changeset.get(cs_id)
            if req is not None:
                line.request = req.id
                line.title = title(req.data, changesets.get(cs_id))
                line.untrusted = (changesets.get(cs_id) or {}).get("trust") == "untrusted"
        elif about == "owner":
            line.kind = "owner"
            action = reader.get("action", resolves.get("action"))
            if action is not None:
                line.actions = [action.id]
                line.text = action.data["text"]
                line.due = str(action.data["due"]) if action.data.get("due") else None
                line.project = action.data.get("project")
                found = suggest_owner(reader, cfg, action.id)
                line.suggestion = found.shown(people) if found is not None else None
        elif about in ROUTING or (about == "watch" and resolves.get("source") in unread):
            continue
        elif new_terms.term_of(q) is not None:
            continue  # the day's questions about words are one Review line, below
        else:
            line.kind = "decision" if d.get("kind") == "decision" else "question"
            if about == "watch_unreadable":
                line.state = "unread"  # nothing to answer: it tells of what a read couldn't fetch
        lines.append(line)
    lines = move_groups.group(reader, people, zone(cfg), lines, Line)
    # A name asked about in several messages is one line only where one answer settles them all (`name_asks`): the line
    # names each of those messages, and the change it came in with leaves the question to the one line, so no list to
    # look over holds it a second time (`same_name`, op by changeset).
    same_name: dict[str, dict[int, str]] = {}
    by_question = {each.question: each for each in lines if each.kind == "who_is"}
    if len(by_question) > 1:
        asks = [a for a in name_asks.waiting(reader, cfg) if a.question in by_question]
        for group in name_asks.one_each(cfg, people, asks):
            head, *rest = [by_question[a.question] for a in group]
            if not rest:
                continue
            head.count = len(group)
            head.parts = rest
            if any(line.project != head.project for line in rest):
                head.project = None  # no one project is the line's: it is on the sides of all its messages
            head.since = min(line.since for line in (head, *rest))
            for each in rest:
                if each.changeset and each.op is not None:
                    same_name.setdefault(each.changeset, {})[each.op] = head.key
        joined_lines = {id(part) for each in by_question.values() for part in each.parts}
        lines = [each for each in lines if id(each) not in joined_lines]

    # Decide: held items with no question (they wait for the person's yes), and runs waiting for a go. A held item has
    # its line whatever became of the request that made it, a dismissed one included: Today's line is the only place
    # to answer it.
    for cs_id, cs in changesets.items():
        req = by_changeset.get(cs_id)
        if req is None or req.id in hidden:
            continue
        # A project ending read from an input is one line with its drops inside it, not a line for each item.
        winding = endings.held_endings(reader, cs_id, cs.get("ops", []))
        folded = {i for each in winding for i in (each.index, *(item.index for item in each.items), *each.settled)}
        for each in winding:
            project = reader.get("project", each.project)
            lines.append(
                Line(
                    key=f"ending:{cs_id}:{each.index}",
                    group="decide",
                    kind="project_ending",
                    count=len(each.items),
                    subject=project.data["name"] if project is not None else each.project,
                    project=each.project,
                    title=title(req.data, cs),
                    request=req.id,
                    changeset=cs_id,
                    op=each.index,
                    actions=[item.id for item in each.items if item.kind == "action"],
                    questions=[item.id for item in each.items if item.kind == "question"],
                    untrusted=cs.get("trust") == "untrusted",
                    since=str(req.data.get("created_at") or ""),
                )
            )
        for outcome in cs.get("ops", []):
            if (
                outcome.get("status") != "held"
                or outcome.get("question")
                or outcome["index"] in folded
                or _comes_with_another(outcome, cs.get("ops", []))  # it asks nothing of its own
                or side_needed.is_waiting(outcome)  # asked once, on the line that asks for the side
                or people_to_add.is_hold(outcome)  # offered once, in the one list of people to add
                or sender_link.waiting_on(cs["ops"], outcome)  # asked once, on the row that asks who the sender is
            ):
                continue
            lines.append(held_line(req, cs_id, cs, outcome))
    from engine import catch_up
    from engine.dispatcher import FIRST_GO, waits_on_first_go

    first_go: list[Any] = []
    catch_up_go: list[Any] = []
    intake_go: dict[str, list[Any]] = {}
    started_accounts: dict[str, bool] = {}
    turned_off = {s.id for s in cfg.watch.sources if not s.enabled}

    def account_started(source_id: str) -> bool:
        """Whether the person started other mail of this source's account: what it still holds then has its own line,
        because the question it waited behind is never asked again."""
        if source_id not in started_accounts:
            source = next((s for s in cfg.watch.sources if s.id == source_id), None)
            started_accounts[source_id] = bool(
                source is not None and source.enabled and source_intake.account_started(cfg, store, source)
            )
        return started_accounts[source_id]

    same_cause: dict[tuple[str, str, str | None, str | None], list[Line]] = {}
    for req in requests.values():
        d = req.data
        if d.get("dismissed") or d.get("state") not in ("needs_you", "failed"):
            continue
        if d.get("no_effect"):
            # The person's answer or correction to a question was handled twice and changed nothing: never a silent
            # stop. The line quotes their words and offers to open the question (to answer again) or to leave it.
            from engine.intake import source_text

            asked = reader.get("question", (d.get("about") or {}).get("id") or "")
            words = " ".join(source_text(ws, store, d.get("source")).split())
            still_asked = next(
                (
                    x
                    for x in lines
                    if asked is not None and x.question == asked.id and x.kind in ("decision", "question")
                ),
                None,
            )
            if still_asked is not None:
                # The question is open again and on the list: its own line says what the person said.
                still_asked.said = _cut(words)
                continue
            lines.append(
                Line(
                    key=f"no_effect:{req.id}",
                    group="decide",
                    kind="no_effect",
                    text=_cut(words),
                    subject=asked.data["title"] if asked is not None else None,
                    question=asked.id if asked is not None else None,
                    request=req.id,
                    waiting=d.get("waiting"),
                    since=str(d.get("created_at") or ""),
                )
            )
            continue
        if waits_on_first_go(d):
            first_go.append(req)
            continue
        if catch_up.waits_on_go(d):
            catch_up_go.append(req)
            continue
        if source_intake.waits_on_go(d):
            if d["intake"] in turned_off:
                continue  # a folder that is off asks for nothing; what it holds has its line once it is on again
            if d.get("awaits_reach") and not account_started(d["intake"]):
                continue  # older mail waits for the answer to how far back, asked on setup's mail step and in settings
            intake_go.setdefault(d["intake"], []).append(req)
            continue
        if d["state"] == "failed":
            kind, group = "failed", "risk"
        elif d.get("approval") == "required":
            kind, group = "go", "decide"
        else:
            # Work that stopped is at risk, after the accounts and the clashes; it is never a decision itself.
            kind, group = "refused", "risk"
        stopped = Line(
            key=f"{kind}:{req.id}",
            group=group,
            kind=kind,
            title=title(d, changesets.get(d.get("changeset") or "")),
            request=req.id,
            waiting=d.get("waiting"),
            since=str(d.get("created_at") or ""),
        )
        if kind == "go":
            lines.append(stopped)
        else:
            cause_kind = (d.get("cause") or {}).get("kind")
            same_cause.setdefault((kind, group, cause_kind, d.get("waiting")), []).append(stopped)
    lines.extend(_one_line_per_cause(same_cause))

    from engine import helper_health

    if (given_up := helper_health.stopped(ws)) is not None:
        # Background work that fell back to running in the app is never a silent stop: it runs, but slower, and the
        # restart that may fix it is the person's.
        lines.append(Line(key="slow_work", group="risk", kind="slow_work", text=given_up[0], since=given_up[1]))

    from engine import failing_steps

    if (failing := failing_steps.failing(ws)) is not None:
        # A step that fails each time is never a silent stop, nor a stalled app: the rest goes on, and a restart mends
        # nothing, so the line offers Report a problem. It is the person's to do, so the notices count it.
        parts, first = failing
        lines.append(
            Line(
                key="failing_step",
                group="decide",
                kind="failing_step",
                names=parts,
                count=len(parts),
                waiting_since=first,
                since=first,
            )
        )

    from engine import run_record

    if (ended := run_record.ended_unexpectedly(ws)) is not None:
        # A run that ended without quitting is never a silent stop: the line offers Report a problem, the person's.
        lines.append(
            Line(
                key="ended",
                group="risk",
                kind="ended",
                subject=str(ended.get("build") or "") or None,
                waiting_since=str(ended.get("last_seen") or ended.get("started") or "") or None,
                since=str(ended.get("last_seen") or ended.get("started") or ""),
            )
        )

    from engine import forget_cleanup

    for unfinished in forget_cleanup.unfinished(ws):
        # Copies of a forgotten person that couldn't be deleted yet are never a silent stop: the next start tries again.
        # Each person has a line of their own until theirs are gone, told apart by when they were forgotten.
        lines.append(
            Line(
                key=f"forget_unfinished:{unfinished.person}",
                group="risk",
                kind="forget_unfinished",
                count=len(unfinished.left),
                waiting_since=unfinished.since or None,
                since=unfinished.since,
            )
        )

    from engine.extract import health

    for problem in health.problems(ws):
        # A kind of file that can't be read is never a silent stop: nothing in such files reaches the assistant.
        lines.append(
            Line(
                key=f"extractor:{problem.kind}",
                group="risk",
                kind="extractor",
                text=problem.reason,
                file_kind=problem.kind,
                since=problem.since,
            )
        )
    unread_files = health.unread_files(ws, store.read())
    for one in unread_files[: health.NAMED]:
        # A file that can't be read for a cause of its own is about that file, never about its reader.
        lines.append(
            Line(
                key=f"extractor:file:{one.key}",
                group="risk",
                kind="extractor",
                subject=one.name,
                text=one.reason,
                file=one.file,
                file_kind=one.kind,
                unread=[one.key],
                since=one.since,
            )
        )
    if more := unread_files[health.NAMED :]:
        lines.append(
            Line(
                key="extractor:files",
                group="risk",
                kind="extractor",
                count=len(more),
                unread=[one.key for one in more],
                since=unread_files[0].since,  # after the ones named
            )
        )

    for name, why in sorted(store.plugins.turned_off().items()):
        # An add-on the app turned off (or a part of one) is never a silent stop: the line says why, and starting it
        # again is the person's.
        lines.append(Line(key=f"addon_off:{name}", group="risk", kind="addon_off", subject=name, text=why, since=""))

    # One account's sources that fail the same way are one line, naming the account, not one line for each of them.
    grouped: dict[tuple[str, str], list[Any]] = {}
    for watched_source in cfg.watch.sources:
        found = unread.get(watched_source.id)
        if found is None:
            continue
        grouped.setdefault((watched_source.account or watched_source.id, found.kind), []).append(watched_source)
    for (_, _), members in grouped.items():
        watched_source = members[0]
        found = unread[watched_source.id]
        # A source that can't be read is never a silent stop or a clean "nothing needs you":
        # the line says which, and since when (the earliest of the group's).
        since = min(unread[m.id].since for m in members)
        lines.append(
            Line(
                key=f"source_unread:{watched_source.id}",
                group="risk",
                kind="source_unread",
                source=watched_source.id,
                subject=(watched_source.account if len(members) > 1 else None)
                or watched_source.label
                or watched_source.id,
                problem_kind=found.kind,
                days_old=max(unread[m.id].days for m in members) or None,
                text=found.problem,
                waiting_since=since,
                since=since,
                count=len(members),
            )
        )

    for watched_source in cfg.watch.sources:
        # A source serving an older copy compares nothing until it catches up: one line, and the person may use that
        # copy from now on.
        older = watch.older_copy(reader, watched_source)
        if older is not None and older.made_at is not None:
            lines.append(
                Line(
                    key=f"source_older_copy:{watched_source.id}",
                    group="risk",
                    kind="source_older_copy",
                    source=watched_source.id,
                    subject=watched_source.label or watched_source.id,
                    at=older.made_at,
                    waiting_since=older.newer_seen_at,
                    since=older.newer_seen_at or older.made_at,
                )
            )
        # A folder whose read lacked every file it held (or nearly all), or a calendar every event it held, kept what it
        # knew: the person says whether they were removed.
        held = watch.removal_hold(reader, watched_source)
        if held is not None and not held.waiting:
            lines.append(
                Line(
                    key=f"source_gone:{watched_source.id}",
                    group="decide",
                    kind="source_gone",
                    source=watched_source.id,
                    subject=watched_source.label or watched_source.id,
                    count=held.count,
                    file_kind=watch.held_kind(watched_source),
                    waiting_since=held.since,
                    since=held.since,
                )
            )
    # Outward work asked in a note on no side waits for the side it is for: one line each, the sides to pick from by
    # their own names.
    # A person whose role, organization, team or stance holds for no side's work (on two or more sides with no word on
    # which, or said to hold for a side they have left): one line each, applied to no side's work until answered, the
    # person's own sides to pick from (and every side).
    for person in reader.shared_list("person"):
        if person_facts.undecided(person.data):
            held = sides.person_sides(reader, cfg, person.data)
            shown = sides.side_names(reader, cfg)
            lines.append(
                Line(
                    key=f"person_side:{person.id}",
                    group="decide",
                    kind="person_side",
                    person=person.id,
                    subject=person.data["full_name"],
                    choices=held,
                    names=[shown.get(s, s) for s in held],
                    since="",
                )
            )
    for offered in draft_offer.lines(reader, cfg):
        # A draft offered for a to-do: the person's one decision while it is offered, then the line says it is being
        # written, then it holds the way to the pending message until that leaves the drafts.
        drafted = offered.state == "drafting" and offered.act is not None
        lines.append(
            Line(
                key=f"draft_offer:{offered.action}",
                group="send" if drafted else "decide",
                kind="draft_offer",
                actions=[offered.action],
                person=offered.to,
                text=offered.about,
                quote=offered.quote,
                evidence_source=offered.source,
                state="drafted" if drafted else offered.state,
                offer_seen=offered.version,
                offer_act=offered.act,
                since="",
            )
        )
    for asked in side_needed.waiting(reader, cfg):
        lines.append(
            Line(
                key=f"side_needed:{asked.request}",
                group="decide",
                kind="side_needed",
                request=asked.request,
                text=asked.wants,
                choices=[side for side, _ in asked.choices],
                names=[name for _, name in asked.choices],
                waiting_since=asked.asked_at,
                since=asked.asked_at,
            )
        )
    for watched_source in cfg.watch.sources:
        # A read of older mail that ran out of tries is never a silent stop: one line, whose button carries it on.
        stopped = source_intake.older_read_waiting(reader, watched_source.id)
        if stopped and stopped.get("gave_up"):
            lines.append(
                Line(
                    key=f"older_read:{watched_source.id}",
                    group="risk",
                    kind="older_read",
                    source=watched_source.id,
                    subject=watched_source.label or watched_source.id,
                    count=int(stopped.get("taken") or 0),
                    problem_kind=str(stopped.get("kind") or ""),
                    waiting_since=stopped.get("stopped_at"),
                    since=str(stopped.get("stopped_at") or ""),
                )
            )

    if handover is not None:
        # The folder not being written is never a silent stop; the line opens the page that settles it.
        lines.append(
            Line(key="handover", group="decide", kind="handover", text=handover[1], state=handover[0], since="")
        )

    if stuck:
        # Background work that stopped checking in is never a silent stop; the line asks for a restart, the person's.
        stalled = stalled_work.holding_up(
            reader,
            (
                r
                for r in requests.values()
                if r.data.get("state") in ("queued", "running") and not r.data.get("dismissed")
            ),
            lambda times: _earliest(times, zone(cfg)),
            in_scope,
        )
        lines.append(Line(key="stuck", group="decide", kind="stuck", waiting_since=stuck, since=stuck, blocks=stalled))

    from engine.worker import RESTART_NEEDED, held_for_restart

    held = [
        r
        for r in requests.values()
        if r.data.get("state") == "queued" and not r.data.get("dismissed") and held_for_restart(r.data.get("waiting"))
    ]
    if held:
        # Work held until a restart is never a silent stop: the first line of the day, with the count. It only asks;
        # the restart is the person's to start.
        lines.append(
            Line(
                key="restart",
                group="decide",
                kind="restart",
                count=len(held),
                waiting=RESTART_NEEDED,
                blocks=stalled_work.holding_up(
                    reader,
                    held,
                    lambda times: _earliest(times, zone(cfg)),
                    in_scope,
                ),
                since=min(str(r.data.get("created_at") or "") for r in held),
            )
        )

    # The go is for starting work, so it is asked for only once there is an AI account to do the work: until then
    # the one line is the one that says to choose an account (below, `no_account`), and nothing asks for a go that
    # could not start anything.
    ai_set_up = any(
        tier.use and tier.use.partition("/")[0] in cfg.ai.providers
        for name, tier in cfg.ai.tiers.items()
        if "/" not in name
    )
    if first_go and ai_set_up:
        from engine.watch import first_go_sorting

        priced = [r.data["estimate_usd"] for r in first_go if r.data.get("estimate_usd") is not None]
        # The go also makes the sorting run for mail handed in unsorted; the person approves that spend with it.
        _runs, sorting_usd, sorting_unpriced = first_go_sorting(ws, store, cfg)
        total = sum(priced) + (sorting_usd or 0.0)
        lines.append(
            Line(
                key="first_go",
                group="decide",
                kind="first_go",
                count=len(first_go),
                estimate_usd=round(total, 4) if priced or sorting_usd is not None else None,
                unpriced=len(first_go) - len(priced) + sorting_unpriced,
                waiting=FIRST_GO,
                since=min(str(r.data.get("created_at") or "") for r in first_go),
            )
        )

    if catch_up_go:
        _, total, unpriced = catch_up.total_waiting(reader)
        lines.append(
            Line(
                key="catch_up_go",
                group="decide",
                kind="catch_up_go",
                count=len(catch_up_go),
                estimate_usd=total,
                unpriced=unpriced,
                waiting=catch_up.WAITING,
                since=min(str(r.data.get("created_at") or "") for r in catch_up_go),
            )
        )

    told: set[str] = set()
    for source_id, held_for_go in sorted(intake_go.items()):
        # One line for each account with something held, with the total of everything its go starts: all its sources.
        if source_id in told:
            continue
        held_in = [s for s in source_intake.account_sources(cfg, source_id) if source_intake.waiting(reader, s)]
        told.update(held_in)
        cost = source_intake.account_waiting_cost(ws, store, cfg, source_id)
        count = cost.count
        source = next((s for s in cfg.watch.sources if s.id == source_id), None)
        label = (source.label or source.id) if source is not None else source_id
        if len(held_in) > 1 and source is not None and source.account:
            label = source.account
        days = [d for d in (source_intake.days_taken(reader, s) for s in held_in or [source_id]) if d is not None]
        lines.append(
            Line(
                key=f"intake_go:{source_id}",
                group="decide",
                kind="intake_go",
                count=count or len(held_for_go),
                source=source_id,
                subject=label,
                sources=held_in or [source_id],
                more_coming=any(source_intake.reach_held(reader, s) for s in held_in or [source_id]),
                days=max(days) if days else None,
                estimate_usd=cost.likely,
                estimate_max_usd=cost.at_most,
                unpriced=cost.unpriced,
                waiting=source_intake.WAITING,
                since=min(str(r.data.get("created_at") or "") for r in held_for_go),
            )
        )

    # Risk: an AI account paused until its usage limit resets, with the work waiting on it.
    from engine.ai.pauses import (
        Pauses,
        hold_cause,
        pauses_path,
        refused_hold,
        refused_text,
        unsafe_reason,
        unsafe_text,
        waiting_text,
    )
    from engine.legacy_names import private_dir
    from engine.worker import waits_for_its_time

    sorter = _sorting_account(cfg)
    paused = Pauses(pauses_path(store), lambda: now).active()
    for r in requests.values():
        # An account whose limit has lifted keeps its line until the work that waits on it has gone.
        cause = r.data.get("cause") or {}
        if r.data.get("state") == "queued" and cause.get("kind") == "paused" and waits_for_its_time(r.data, now):
            until = datetime.fromisoformat(str(cause["until"]))
            paused.setdefault(cause["account"], until if until.tzinfo else until.replace(tzinfo=UTC))
    for account, until in sorted(paused.items(), key=lambda x: (x[1], x[0])):
        waiting = [
            r
            for r in requests.values()
            if r.data.get("state") == "queued"
            and not r.data.get("dismissed")
            and (
                (
                    (r.data.get("cause") or {}).get("kind") == "paused"
                    and (r.data.get("cause") or {}).get("account") == account
                )
                # Mail waiting for the assistant's sorting waits on the account the sorting runs on.
                or (r.data.get("sort_pending") and account == sorter)
            )
        ]
        if waiting:
            unsafe = unsafe_reason(private_dir(store.path.parent), account)
            refused = refused_hold(private_dir(store.path.parent), account)
            if unsafe:
                said = unsafe_text(account, unsafe)
            elif refused:
                said = refused_text(cfg, account, refused)
            else:
                said = waiting_text(cfg, account, until, now, data_level=_paused_level(store, waiting))
            lines.append(
                Line(
                    key=f"paused:{account}",
                    group="risk",
                    kind="paused",
                    count=len(waiting),
                    text=account,
                    account=account,
                    until=until.isoformat(),
                    subscription=is_flat(cfg, account),
                    hold_cause=hold_cause(private_dir(store.path.parent), account),
                    waiting=said,
                    since=until.isoformat(),
                )
            )

    # Risk: waiting work a spending limit has no room for (the day's or the month's), with when it lifts.
    from engine.ai import measure

    unheld = [
        r
        for r in requests.values()
        if r.data.get("state") == "queued" and not r.data.get("dismissed") and not r.data.get("cause")
    ]
    limited = None if held_only else measure.held_by_limit(store, cfg, unheld, now)
    # Queued work nothing is reading now, for as long as an account, the network, a limit or an answer holds it. One
    # about to be tried again is being read.
    held_up = {
        r.id
        for r in requests.values()
        if r.data.get("state") == "queued"
        and (
            (r.data.get("cause") or {}).get("kind") not in (None, "retry")
            or (r.data.get("sort_pending") and sorter in paused)
        )
    } | ({r.id for r in unheld} if limited is not None else set())
    # Work the dispatcher already parked on a refused limit: one line for the longest wait among them.
    parked = [
        r
        for r in requests.values()
        if r.data.get("state") == "queued"
        and not r.data.get("dismissed")
        and (r.data.get("cause") or {}).get("kind") == "budget"
        and (r.data["cause"].get("until") or "") > now.isoformat()
    ]
    if parked:
        latest = max(parked, key=lambda r: r.data["cause"]["until"]).data["cause"]
        period = "month" if any(r.data["cause"].get("period") == "month" for r in parked) else "day"
        if limited is None or limited[0] == period or len(parked) >= len(unheld):
            limited = (period, datetime.fromisoformat(latest["until"]))
            unheld = unheld + parked
    if limited is not None:
        lines.append(
            Line(
                key=f"limit:{limited[0]}",
                group="risk",
                kind="limit",
                count=len(unheld),
                text=limited[0],
                until=limited[1].isoformat(),
                since=limited[1].isoformat(),
            )
        )

    # Decide: every account a kind of work can use is paused and another kind of work's account is free: ask before
    # borrowing it, once for the pause. Nothing is borrowed without the person's yes.
    if cfg.ai.borrow_other_tier == "ask":
        lines.extend(_borrow_questions(ws, store, cfg, now, requests))

    # Risk: work that has waited for the network longer than the configured time, as one line.
    from engine.dispatcher import OFFLINE_WAITING, is_waiting_for_network

    offline = [r for r in requests.values() if is_waiting_for_network(r.data)]
    if offline:
        began = min(_aware(str(r.data["cause"]["since"])) for r in offline)
        if now - began >= timedelta(minutes=cfg.dispatch.offline_line_after_minutes):
            lines.append(
                Line(
                    key="offline",
                    group="risk",
                    kind="offline",
                    count=len(offline),
                    waiting=OFFLINE_WAITING,
                    waiting_since=began.isoformat(),
                    since=began.isoformat(),
                )
            )

    # Risk: an account in a fallback chain that is neither checked for that work nor accepted unchecked, or whose last
    # check failed; its line goes once its check passes.
    from engine.ai.checked import cannot_stand_in

    for found in cannot_stand_in(ws, cfg):
        lines.append(
            Line(
                key=f"account_check:{found.tier}:{found.ref}",
                group="risk",
                kind="account_check",
                account=found.account,
                tier=found.tier,
                model=found.model,
                check_failed=found.failed,
            )
        )

    # Risk: a switch whose finished check found problems, until the person decides. One that did not finish is not a
    # failed score.
    from engine.ai import switch_check
    from engine.ai.pauses import Pauses, no_reset, pauses_path, used_up_key
    from engine.sides import word

    credit_holds = Pauses(pauses_path(store), lambda: now).active()
    for tier, entry in sorted(switch_check.failed(store).items()):
        names = list(entry.get("failed") or [])
        previous = str(entry["before"]).partition("/")[0]
        until = credit_holds.get(previous)
        why_held = "held" if hold_cause(private_dir(store.path.parent), previous) else used_up_key(cfg, previous)
        lines.append(
            Line(
                key=f"switch_failed:{tier}",
                group="risk",
                kind="switch_failed",
                count=len(names),
                text=previous,
                account=str(entry["after"]).partition("/")[0],
                tier=tier,
                names=names[: switch_check.NAMED],
                check_failed=bool(entry.get("unfinished")),
                waiting=(
                    word(cfg, f"switch.back_waits.{why_held}").format(account=previous)
                    if until is not None and no_reset(until)
                    else None
                ),
                since=str(entry.get("at") or ""),
            )
        )

    lines.extend(_model_lines(store, cfg))
    lines.extend(_cost_lines(store, cfg, now))
    lines.extend(_folder_lines(ws, store, cfg))
    lines.extend(_restore_lines(ws, cfg))
    lines.extend(_update_lines(ws, cfg))
    lines.extend(_addon_update_lines(ws, cfg))

    # Decide: an account that cannot read work material yet. A stored No raises the line, and so does a switch check
    # that found nothing the account may see. The line goes once the account may see the internal level.
    def _open_only(provider: Any) -> bool:
        return "internal" not in provider.allowed_data and "restricted" not in provider.allowed_data

    shown_access: set[str] = set()
    for name, provider in sorted(cfg.ai.providers.items()):
        if provider.work_data == "not_now" and _open_only(provider):
            lines.append(Line(key=f"work_access:{name}", group="decide", kind="work_access", account=name))
            shown_access.add(name)
    for entry in switch_check.read(store).values():
        if entry.get("state") != switch_check.SKIPPED or entry.get("why") != "not_allowed":
            continue
        name = str(entry.get("after") or "").partition("/")[0]
        provider = cfg.ai.providers.get(name)
        if not name or name in shown_access or provider is None or not _open_only(provider):
            continue
        lines.append(Line(key=f"work_access:{name}", group="decide", kind="work_access", account=name))
        shown_access.add(name)

    # Decide: an agent account whose sign-in changed, until the person keeps it or signs in again; and an agent whose
    # sign-in isn't set for the level of work waiting on it.
    from engine.ai import identity

    for name, (before, found, since) in identity.pending(ws).items():
        if name in cfg.ai.providers:
            lines.append(
                Line(
                    key=f"identity:{name}",
                    group="decide",
                    kind="identity",
                    account=name,
                    text=found.account,
                    subject=before.account,
                    state="changed",
                    since=since,
                )
            )
    by_account: dict[str, set[str]] = {}
    counts: dict[str, int] = {}
    for r in requests.values():
        cause = r.data.get("cause") or {}
        waits = r.data.get("state") == "queued" and not r.data.get("dismissed")
        if (
            waits
            and (cause.get("kind"), cause.get("why")) == ("identity", "level")
            and cause["account"] in cfg.ai.providers
        ):
            by_account.setdefault(cause["account"], set()).add(str(cause.get("level")))
            counts[cause["account"]] = counts.get(cause["account"], 0) + 1
    for name, levels in sorted(by_account.items()):
        lines.append(
            Line(
                key=f"identity:{name}:level",
                group="decide",
                kind="identity",
                count=counts[name],
                account=name,
                text=(identity.recorded(ws, name) or identity.AgentIdentity("", "")).account or None,
                state="level",
                names=[lv for lv in ("open", "internal", "restricted") if lv in levels],
            )
        )

    # Risk: a key or sign-in with a known end that is near or past, with every place the same one is used.
    from engine.credentials import expiring

    for found in expiring(ws, cfg, store, now):
        lines.append(
            Line(
                key=f"credential:{found.kind}:{found.name}" + (f":{found.account}" if found.account else ""),
                group="risk",
                kind="credential",
                credential_kind=found.kind,
                credential_name=found.name,
                credential_account=found.account if found.kind == "sign_in" else None,
                due=found.ends.isoformat(),
                waiting_days=found.days_left,
                places=found.places,
                since=found.ends.isoformat(),
            )
        )

    # Risk: a kind of work with no AI account to do it, which waits until the person picks one. Said whenever it is so,
    # also for a workspace that never had one (setup was skipped, or closed); not while the person is partway through
    # setup and has not reached that screen, since setup is asking for it next.
    from engine import setup as first_run

    unserved = [
        name
        for name, tier in cfg.ai.tiers.items()
        if "/" not in name and (not tier.use or tier.use.partition("/")[0] not in cfg.ai.providers)
    ]
    if unserved and (cfg.ai.providers or not cfg.workspace.demo) and not first_run.not_reached(ws, "ai"):
        # An assistant that never had an account is a setup gap; one that worked and then lost its account has stopped.
        worked = store.read().exists_apart_from("run", {"outcome": "ok"}, "task", ACCOUNT_CHECK)
        lines.append(
            Line(
                key="no_account",
                group="risk" if worked else "setup",
                kind="no_account",
                count=len(unserved),
                tier=unserved[0],
                names=unserved,
            )
        )

    # Decide: a tier an add-on declared for its own work that the person hasn't mapped to an account. Its work runs on
    # the core tier it falls back to meanwhile; the line says so and offers the mapping. Nothing is mapped for them.
    from engine import pack_tiers

    for tier in pack_tiers.unmapped_in_use(cfg, store.plugins):
        lines.append(
            Line(
                key=f"pack_tier:{tier.id}",
                group="decide",
                kind="pack_tier",
                count=len(tier.used_by),
                tier=tier.id,
                subject=tier.label,
                text=tier.falls_back_to,
            )
        )

    # Risk: no backup that works. One place for it besides the header chip: a line with the one button that mends it.
    from engine import backup

    kept = backup.state(ws, cfg, now)
    # Not for a backup the person hasn't been asked about yet: partway through setup, before its screen.
    # With no folder off this computer chosen, the line is the plain nudge to pick one, or the copy kept here failing.
    if (kept.needs_attention or not kept.configured) and not (
        not kept.configured and first_run.not_reached(ws, "backup")
    ):
        # A backup never set up or never run is a setup gap; one that ran and stopped, or that fails, is a risk.
        nudge = not kept.configured and kept.problem is None
        # The nudge stays until a folder is chosen or the person puts it off, and comes back `nudge_again_days` after
        # Not now while there is still no folder; a failed or old copy is another state, so it shows despite a put-off.
        put_off = nudge and suggestions.dismissed(reader).get(("backup", "backup")) == "unset"
        if put_off:
            since = suggestions.put_off_at(reader, "backup", "backup")
            again = timedelta(days=cfg.storage.backups.nudge_again_days)
            put_off = since is not None and now - since < again
        if not put_off:
            gone = kept.problem == "folder_missing"
            lines.append(
                Line(
                    key="backup",
                    group="setup"
                    if nudge or not (kept.last_success or kept.last_error or not kept.configured)
                    else "risk",
                    kind="backup",
                    state="place_asked"
                    if kept.place_asked
                    else "key_pending"
                    if kept.key_pending
                    else "unset"
                    if nudge
                    else "folder_missing"
                    if gone
                    else "never"
                    if kept.problem == "never" and not kept.configured
                    else kept.problem
                    if kept.problem in ("failed", "smaller", "settings") and (kept.last_success or not kept.configured)
                    else "overdue"
                    if kept.last_success or not kept.configured
                    else "failed"
                    if kept.last_error
                    else "never",
                    age_hours=kept.newest_hours if gone or not kept.configured else kept.age_hours,
                    since=(kept.newest_at or "") if gone else (kept.last_success or ""),
                    subject=kept.place,
                    # Settings that couldn't be read stop every copy: the line says that reason, not the general one.
                    text=kept.why or (kept.last_error if backup.settings_unreadable(kept.last_error) else None),
                )
            )

    # Decide: backups that go to a folder without a key. Asked once: it goes when a key is set, and never comes back
    # once put off. Backups keep running meanwhile.
    if (
        backup.unlocked(cfg)
        and not first_run.not_reached(ws, "backup")
        and ("backup", LOCK_BACKUPS_KEY) not in suggestions.dismissed(reader)
    ):
        lines.append(
            Line(
                key=LOCK_BACKUPS_KEY,
                group="setup",
                kind="backup",
                state="unlocked",
                subject=kept.folder,
            )
        )

    # A promise past its date with nothing heard since is a line of its own, with its choices (design 6.33), for the
    # person's own and for one owed by someone the person reports to. One owed by anyone else is chased with the one
    # follow-up line for that person, below. None of these is on the overdue line.
    # What each is to the person decides the line (design 6.33, 6.34): one only watched has none, but is still
    # covered, so no other line picks it up.
    covered = promises.waiting_on(store, cfg, today)
    on_a_line = {x.action for x in covered}
    quiet = {x.action: x.quiet for x in covered if promises.is_follow_up(x)}
    replied = {x.action: x.replies for x in covered}
    for x in covered:
        if x.stance == "watch" or promises.is_follow_up(x):
            continue
        lines.append(
            Line(
                key=f"promise:{x.action}",
                group="send" if x.owner else "risk",
                kind="promise",
                text=x.text,
                person=x.owner,
                project=x.project,
                due=x.due.isoformat() if x.due else None,
                waiting_days=x.quiet,
                actions=[x.action],
                subject=x.text,
                stance=x.stance,
                replies=x.replies,
                since=x.since.isoformat(),
            )
        )

    # Reminders that have reached the person: one line each, and the ones that waited (quiet hours, or a summary of
    # those missed while the computer slept) together as one.
    here = zone(cfg)
    snoozes = [{"choice": choice, "at": at.isoformat()} for choice, at in reminder_lines.choices(cfg, now)]
    reminded = reminder_lines.plan(reader, cfg, now, running.gaps(ws))
    for item in [*reminded.now, *reminded.late]:
        lines.append(
            Line(
                key=f"reminder:{item.action}",
                group="risk",
                kind="reminder",
                text=item.text,
                subject=item.text,
                project=item.project,
                actions=[item.action],
                at=item.due.isoformat(),
                late=item in reminded.late,
                asleep=item.away if item in reminded.late else None,
                snoozes=snoozes,
                since=item.at.isoformat(),
            )
        )
    for key, group, late in (("quiet", reminded.kept, False), ("missed", reminded.missed, True)):
        if group:
            lines.append(
                Line(
                    key=f"reminder_digest:{key}",
                    group="risk",
                    kind="reminder_digest",
                    count=len(group),
                    late=late,
                    asleep=all(x.away for x in group) if late else None,
                    snoozes=snoozes,
                    actions=[x.action for x in group],
                    reminders=[
                        {"action": x.action, "text": x.text, "at": x.due.astimezone(here).isoformat()} for x in group
                    ],
                    since=min(x.at for x in group).isoformat(),
                )
            )

    # A dated fact the person asked to be reminded of (a renewal, an expiry, a warranty end, a bill): a line from its
    # reminder until its day has passed.
    said_to_you = to_you.speaker(reader, cfg)
    for told in [] if held_only else dated_facts.coming_groups(reader, cfg, now):
        fact = max(told, key=lambda f: len(f.data["text"]))  # what two messages tell is said in the fuller words
        lines.append(
            Line(
                key=f"date_reminder:{told[0].id}",
                group="risk",
                kind="date_reminder",
                text=said_to_you(fact.data["text"]),
                subject=said_to_you(fact.data["text"]),
                project=fact.data.get("project"),
                due=str(fact.data["on"]),
                state=fact.data.get("on_kind"),
                asks=dated_facts.asks(told),
                plain=dated_facts.line(told),
                at=min(
                    datetime.fromisoformat(str(f.data["remind_at"])).astimezone(here)
                    for f in told
                    if f.data.get("remind_at")
                ).isoformat(),
                fact=fact.id,
                facts=[f.id for f in told],
                snooze_days=dated_facts.later_days(cfg, date.fromisoformat(str(fact.data["on"])), today),
                untrusted=from_outside(reader, fact),
                since=min(str(f.data["remind_at"]) for f in told if f.data.get("remind_at")),
            )
        )

    # Send and follow up: a reply the person owes, one line each, with the draft and its choices (design 6.35). The
    # oldest message comes first.
    replies = reply_lines.plan(ws, reader, now, people)
    if replies and (leaving := reply_sent.on_the_way(reader)):
        replies = [owed for owed in replies if owed.ask not in leaving]
    lines += [reply_line(owed) for owed in replies]

    # Meetings: the prep before an entry with other people on it, and the question of what happened after it ends.
    # Each date of a meeting has one line, however many calendars it sits on, and is on the sides of all of them.
    def on_sides(copies: list[str]) -> list[str]:
        found = {s for i in copies if (s := sides.side_of_line(reader, cfg, SimpleNamespace(event=i)))}
        return [s for s in sides.side_ids(reader, cfg) if s in found] if len(found) > 1 else []

    for coming in meeting_prep.prep_lines(store, cfg, now, in_scope):
        lines.append(
            Line(
                key=f"meeting_prep:{coming.event}" + (f":{coming.occurrence}" if coming.occurrence else ""),
                group="review",
                kind="meeting_prep",
                state="no_agenda" if coming.no_agenda else None,
                count=coming.others,
                text=coming.title,
                event=coming.event,
                occurrence=coming.occurrence,
                sides=on_sides(coming.copies),
                names=[people.name(p) for p in coming.people],
                open_items=coming.open,
                at=coming.start.astimezone(here).isoformat(),
                untrusted=coming.untrusted,
                since=coming.start.isoformat(),
            )
        )
    for ended in meeting_prep.capture_lines(store, cfg, now, in_scope):
        lines.append(
            Line(
                key=f"meeting_capture:{ended.event}" + (f":{ended.occurrence}" if ended.occurrence else ""),
                group="review",
                kind="meeting_capture",
                count=ended.others,
                text=ended.title,
                event=ended.event,
                occurrence=ended.occurrence,
                sides=on_sides(ended.copies),
                names=[people.name(p) for p in ended.people],
                at=ended.end.astimezone(here).isoformat(),
                untrusted=ended.untrusted,
                since=ended.end.isoformat(),
            )
        )

    # A called-off entry waits for a new date or a drop; a dropped one asks once about the to-dos held for it.
    for held in called_off.held_entries(reader, today, zone(cfg)):
        lines.append(
            Line(
                key=f"called_off:{held.id}",
                group="decide",
                kind="called_off",
                count=len(called_off.held_todos(reader, held.id)),
                text=held.data["title"],
                event=held.id,
                state=(
                    "mail"
                    if held.data.get("called_off_why") and not held.data.get("key")
                    else "connected"
                    if held.data.get("source")
                    else "own"
                ),
                at=str(held.data["start"]),
                untrusted=held.data.get("trust") == "untrusted",
                since=str(held.data["start"]),
            )
        )
    for dropped in called_off.asking_about_todos(reader):
        lines.append(
            Line(
                key=f"called_off_todos:{dropped.id}",
                group="decide",
                kind="called_off_todos",
                count=len(called_off.held_todos(reader, dropped.id)),
                text=dropped.data["title"],
                event=dropped.id,
                actions=[a.id for a in called_off.held_todos(reader, dropped.id)],
                since=str(dropped.data["start"]),
            )
        )

    # An invitation nobody has answered: one line to open its entry, where the answer is drafted for the person's yes.
    for invited in invitation_lines.waiting(store, cfg, now):
        lines.append(
            Line(
                key=f"invitation:{invited.event}",
                group="decide",
                kind="invitation",
                count=1,
                text=invited.title,
                subject=invited.organizer or None,
                event=invited.event,
                at=invited.start.astimezone(here).isoformat(),
                untrusted=invited.untrusted,
                since=invited.start.isoformat(),
            )
        )

    # A promise to or from someone with no news for a while, that has no line of its own already.
    snoozed = suggestions.snoozed(reader, today)
    for gone in people_memory.quiet_promises(store, cfg, today, skip=on_a_line):
        if f"quiet_promise:{gone.action}" in snoozed:
            continue
        lines.append(
            Line(
                key=f"quiet_promise:{gone.action}",
                group="send",
                kind="quiet_promise",
                text=gone.text,
                person=gone.person,
                project=gone.project,
                due=gone.due.isoformat() if gone.due else None,
                waiting_days=gone.quiet,
                actions=[gone.action],
                state=gone.direction,
                promised=gone.promised,
                snooze_days=[
                    {"days": n, "on": (today + timedelta(days=n)).isoformat()}
                    for n in sorted({n for n in cfg.steward.people.snooze_days if n > 0})
                ],
                since=gone.since.isoformat(),
            )
        )

    # A message the person copied that no sent message matched, asked about once, only while a sent folder is read.
    for item in sent_version.unsent(reader, cfg, now):
        lines.append(
            Line(
                key=f"sent_check:{item.copy}",
                group="send",
                kind="sent_check",
                person=item.person,
                questions=item.questions,
                actions=item.actions,
                sent_copy=item.copy,
                since=item.at.isoformat(),
            )
        )

    # What the assistant or a rule did since yesterday that the person hasn't looked over: one line, in the review group
    # with the other things to look over, which goes when the list is opened and comes back with the next change. It
    # counts the list it opens, read the same way (`since_yesterday.listed`): neither holds a new to-do that a batch
    # already holds to look over. With only mail a rule set aside to show there is no line.
    done = since_yesterday.listed(
        ws, reader, cfg, people, now, with_names=False, hidden=hidden, request_of=by_changeset.get
    )
    if done.to_look_over:
        if any(_by_person(by_changeset.get(e.changeset or "")) for e in done.to_look_over):
            at_once.add("since_yesterday")
        lines.append(
            Line(
                key="since_yesterday",
                group="review",
                kind="since_yesterday",
                # On the day the app is set up there is no yesterday to speak of.
                state="first_day" if maybe_day(reader.ledger_began(), zone(cfg)) == today else None,
                count=len(done.to_look_over),
                outcome=done.counts(),
                since=min(e.when for e in done.to_look_over),
            )
        )

    # Risk: the person's own overdue to-dos, one line for those on no side and one for each side that has some, so a
    # side's filter shows its own and a line never counts another side's.
    overdue: dict[str | None, list[tuple[date, str]]] = {}
    for action in [] if held_only else action_reads.open_only(reader):
        d = action.data
        due = overdue_day(reader, d, today, people, zone(cfg))
        if due is None or people.pm is None or action.id in on_a_line:
            continue
        if not any(o.get("person") == people.pm for o in d.get("owners") or []):
            continue
        overdue.setdefault(sides.side_of_item(reader, cfg, action), []).append((due, action.id))
    for side, found in sorted(overdue.items(), key=lambda kv: (kv[0] is not None, kv[0] or "")):
        found.sort()
        lines.append(
            Line(
                key="overdue" if side is None else f"overdue:{side}",
                group="risk",
                kind="overdue",
                count=len(found),
                actions=[a for _, a in found],
                due=found[0][0].isoformat(),
                waiting_days=(today - found[0][0]).days,
                subject=_one_text(reader, found[0][1]) if len(found) == 1 else None,
                since=found[0][0].isoformat(),
                side=side,
            )
        )

    # Review: the person's own to-dos nobody has touched for a while, one line each with Keep, Drop and Snooze. The
    # attention budget's daily cap decides how many show; the rest wait for the brief.
    from engine.open_items import stale_actions

    for r in [] if held_only else stale_actions(store, cfg, now):
        if r.id in on_a_line:
            continue
        lines.append(
            Line(
                key=f"stale:{r.id}",
                group="review",
                kind="stale",
                count=1,
                actions=[r.id],
                waiting_days=r.untouched_days,
                subject=r.text,
                choices=list(patterns.STALE_CHOICES),
                since=r.since,
            )
        )

    # Review: what the assistant wrote for a to-do, until the person uses it or drops it: never only on the row.
    for each in [] if held_only else action_work.handed(reader):
        todo = reader.get("action", each.action) if each.state == "draft" else None
        if todo is None or todo.data["status"] != "open":
            continue
        lines.append(
            Line(
                key=f"work_draft:{each.action}",
                group="review",
                kind="work_draft",
                actions=[each.action],
                draft=each.draft,
                subject=todo.data["text"],
                project=todo.data.get("project"),
                since=_created(reader, "text_version", each.draft),
            )
        )

    # Review: new to-dos with no date, as one line that opens the group where each is given one (design 7.5).
    from engine.open_items import undated_new_actions

    # One of the person's own that somebody says can't wait has a line of its own, and is never one of these.
    cant_wait = {
        a.id
        for a in ([] if held_only or people.pm is None else action_reads.open_only(reader))
        if todo_now.says_it_cant_wait(a.data) and any(o.get("person") == people.pm for o in a.data.get("owners") or [])
    }
    undated = (
        [] if held_only else [r for r in undated_new_actions(store, cfg, now) if r.id not in on_a_line | cant_wait]
    )
    # Those whose day is still to be checked have a line of their own, which names the day when there is one.
    for key, rows in (
        ("needs_date", [r for r in undated if not r.due_check]),
        ("check_date", [r for r in undated if r.due_check]),
    ):
        if rows:
            lines.append(
                Line(
                    key=key,
                    group="review",
                    kind="needs_date",
                    state="to_check" if key == "check_date" else None,
                    count=len(rows),
                    actions=[r.id for r in rows],
                    subject=rows[0].text if len(rows) == 1 else None,
                    due=rows[0].due if key == "check_date" and len(rows) == 1 else None,
                    since=rows[0].since,
                )
            )

    # Review: something the person keeps putting off, one line each with its choices (design 6.32, Manner).
    for found in patterns.all_found(store, cfg, now):
        lines.append(
            Line(
                key=f"pattern:{found.state}:{found.subject}",
                group="review",
                kind="pattern",
                count=found.count,
                text=found.text,
                state=found.state,
                person=found.person,
                actions=list(found.actions),
                choices=list(patterns.CHOICES[found.state]),
                since="",
            )
        )

    # Review: the assistant's work waiting for a look. A held op is asked once, on its own line under Decide, so it
    # leaves its change's line, which says how many wait there.
    # The same proposal made by several messages is one line, whose one answer applies to every copy.
    lines, joined = held_copies.fold(lines)
    asked_base: dict[str, dict[int, str]] = {}
    for line in lines:
        if line.kind in ("held", "who_is") and line.changeset and line.op is not None:
            asked_base.setdefault(line.changeset, {})[line.op] = line.key
    for copy, head in joined:
        asked_base.setdefault(copy.changeset, {})[copy.op] = head.key
    # The endings one message asks for are one line, so each of its steps is asked there.
    lines, in_one = message_endings.gather(lines, Line, lambda line: sides.held_to(reader, cfg, line))
    asked_base = {cs: {index: in_one.get(key, key) for index, key in ops.items()} for cs, ops in asked_base.items()}
    for cs_id, ops in same_name.items():
        for index, key in ops.items():
            asked_base.setdefault(cs_id, {}).setdefault(index, key)
    # A question put to the person is answered on its own line too, so the change that asked it doesn't count it again.
    on_a_line = {
        line.question: line.key for line in lines if line.question and line.kind in ("question", "decision", "owner")
    }
    asked = _Asked(asked_base, changesets, on_a_line)
    for req in requests.values():
        d = req.data
        if (
            d.get("dismissed")
            or d.get("task") == week_plan.TASK
            or d.get("state") != "review"
            or not d.get("changeset")
            or req.id in hidden
        ):
            continue
        cs = changesets.get(d["changeset"]) or {}
        if cs.get("reviewed"):
            continue
        waiting = asked.get(d["changeset"], {})
        outcome, shown = _outcome_of(cs, d.get("origin"), set(waiting), reader)
        # What an earlier try at this request left waiting for a look stays in this line, once: a redo that was told to
        # change one item keeps the batch the person was looking at, whatever the new answer repeated or left out.
        from engine.dispatcher import earlier_attempts

        carried_groups: list[tuple[list[Line], int]] = []
        replaces: list[str] = []
        taken = {
            (o.get("op") or {}).get("op", "") + "|" + str(o.get("label") or _op_text(o.get("op") or {})) for o in shown
        }
        taken_records = {r["id"] for o in shown for r in o.get("records") or []}
        for earlier_id in earlier_attempts(store, req.id):
            earlier = reader.get("request", earlier_id)
            earlier_cs_id = earlier.data.get("changeset") if earlier is not None else None
            earlier_cs = changesets.get(earlier_cs_id or "") or {}
            if earlier is not None and earlier.data.get("superseded_by") is not None:
                replaces.append(f"review:{earlier_id}")
            if (
                earlier is None
                or earlier.data.get("superseded_by") is None
                or not earlier_cs
                or earlier_cs.get("reviewed")
            ):
                continue
            _, kept = _outcome_of(earlier_cs, earlier.data.get("origin"), set(asked.get(earlier_cs_id, {})), reader)
            kept = [
                o
                for o in kept
                if o.get("status") == "applied"
                and not any(r["id"] in taken_records for r in o.get("records") or [])
                and (o.get("op") or {}).get("op", "") + "|" + str(o.get("label") or _op_text(o.get("op") or {}))
                not in taken
            ]
            if not kept:
                continue
            for o in kept:
                taken.add((o.get("op") or {}).get("op", "") + "|" + str(o.get("label") or _op_text(o.get("op") or {})))
                taken_records.update(r["id"] for r in o.get("records") or [])
                word = review_batches.look_word(o)
                outcome[word] = outcome.get(word, 0) + 1
            rows = batch_items(earlier, earlier_cs_id, earlier_cs, kept)
            # What replaces the items sent back stands where the first of them was, among the items kept around it.
            cut = min((o["index"] for o in earlier_cs.get("ops", []) if o.get("status") == "undone"), default=0)
            carried_groups.append((rows, cut))
        carried = sum(len(rows) for rows, _ in carried_groups)
        counted = len(shown) + carried
        if not counted and not outcome.get("refused"):
            continue  # nothing applied, held or refused, so nothing to look over
        # When everything was refused, the line counts what was refused, so the work never waits without a line.
        counted = counted or outcome["refused"]
        # A batch that holds only what was done is not Today's: Today's read never builds the line it would leave out,
        # so its cost does not grow with how many of them there are (they hold nothing back for the person's hours
        # either, as they are not what the hours release).
        if review_batches.only_done(outcome):
            continue
        own_items = batch_items(req, d["changeset"], cs, shown)
        for rows, cut in carried_groups:
            own_items = [r for r in rows if (r.op or 0) < cut] + own_items + [r for r in rows if (r.op or 0) >= cut]
        # The same proposal made twice in one answer is one row, one answer for both.
        own_items, folded = held_copies.fold(own_items)
        if folded:
            outcome = _less_held(outcome, len(folded))
            counted -= len(folded)
        about = request_project(reader, req, cs)
        lines.append(
            Line(
                key=f"review:{req.id}",
                group="review",
                kind="review",
                count=counted,
                items=own_items,
                replaces=replaces,
                changesets=[d["changeset"]] if review_batches.dismissable(cs) else [],
                title=title(d, cs),
                subject=(shown[0].get("label") or _op_text(shown[0].get("op") or {}) or None)
                if len(shown) == 1 and not carried
                else None,
                did=_did(reader, shown[0], people.pm)
                if len(shown) == 1 and not carried and shown[0].get("status") == "applied"
                else None,
                deciding=list(dict.fromkeys(waiting[i] for i in sorted(waiting))),
                project=about if _all_in(reader, about, shown) else None,
                side=sides.side_of_project(reader, cfg, about),
                request=req.id,
                changeset=d["changeset"],
                outcome=outcome,
                untrusted=cs.get("trust") == "untrusted",
                since=str(d.get("created_at") or ""),
            )
        )

    # An answer to the person's own question waits to be read, one line each, until it is opened or dismissed. It
    # changed nothing, so it has no approve button (design 6.25).
    from engine import conversation

    for req in requests.values():
        d = req.data
        if d.get("task") != "ask" or d.get("state") not in ("review", "done") or d.get("dismissed"):
            continue
        if d.get("origin") != "pm" or conversation.about(req) is not None or req.id in hidden:
            continue
        # One that ended with nothing to read says so, since the person would wait for it; one that changed something
        # has its own line above.
        missing = conversation.unanswered(reader, req)
        if missing in ("changed", "taken_back") or (missing is None and not reader.find("answer", {"request": req.id})):
            continue
        lines.append(
            Line(
                key=f"answer:{req.id}",
                group="review",
                kind="answer",
                state="none" if missing else None,
                count=1,
                text=" ".join(str(d.get("note") or "").split()),
                request=req.id,
                since=str(d.get("created_at") or ""),
            )
        )

    # Review: what a newly added source's intake found, as one line for the source. While more of the source waits to be
    # read it holds only what needs the person's yes, which never leaves without them; what was done or refused joins
    # once all of its work is finished. A request that redoes one the person sent back (it carries `previous`) joins the
    # line when it is done and never holds it back.
    for source_id, found in sorted(intake_unseen.items()):
        still_reading = any(source_intake.unfinished(r.data) for r in found if not r.data.get("previous"))
        total: dict[str, int] = {}
        items = 0
        rows: list[Line] = []
        to_dismiss: list[str] = []
        rows_of: dict[str, list[Line]] = {}
        cuts: dict[str, int] = {}
        for req in sorted(found, key=lambda r: (str(r.data.get("created_at") or ""), r.id)):
            cs = changesets.get(req.data.get("changeset") or "")
            if not cs or req.data.get("set_aside") or req.data.get("folded_into"):
                continue
            # What is asked on a line of its own under Decide (a name to place) is not listed in the look-over again.
            outcome, shown = _outcome_of(cs, req.data.get("origin"), set(asked.get(req.data["changeset"], {})), reader)
            only_held = bool(cs.get("reviewed")) or still_reading
            if only_held:
                # Reviewed work has nothing more to look at but what still waits for the person's yes.
                outcome = {"held": outcome["held"]} if outcome.get("held") else {}
                shown = [o for o in shown if o.get("status") == "held"]
            elif not shown and not outcome.get("refused"):
                continue
            if not outcome:
                continue
            items += 1
            for word, n in outcome.items():
                total[word] = total.get(word, 0) + n
            made = batch_items(req, req.data["changeset"], cs, shown)
            if only_held:
                made = [row for row in made if row.kind == "held"]
            # An item an earlier attempt of this request left that this one made again is listed once, as the later one.
            from engine.dispatcher import earlier_attempts

            made_text = {(r.what, r.text) for r in made if r.what != "held"}
            for earlier_id in earlier_attempts(store, req.id):
                if earlier_id in rows_of:
                    rows_of[earlier_id] = [
                        r for r in rows_of[earlier_id] if r.what == "held" or (r.what, r.text) not in made_text
                    ]
            rows_of[req.id] = made
            cuts[req.id] = min((o["index"] for o in cs.get("ops", []) if o.get("status") == "undone"), default=0)
            if not still_reading and review_batches.dismissable(cs):
                to_dismiss.append(req.data["changeset"])
        # A request that redoes one the person sent back stands where the items sent back were, among the rows kept.
        for req_id in list(rows_of):
            home = next((e for e in earlier_attempts(store, req_id) if e in rows_of), None)
            if home is None:
                continue
            kept_rows = rows_of[home]
            mine = rows_of.pop(req_id)
            rows_of[home] = (
                [r for r in kept_rows if (r.op or 0) < cuts[home]]
                + mine
                + [r for r in kept_rows if (r.op or 0) >= cuts[home]]
            )
        rows = _one_row_each([r for group in rows_of.values() for r in group])
        rows, folded = held_copies.fold(rows)
        if folded:
            total = _less_held(total, len(folded))
        if items:
            lines.append(
                Line(
                    key=f"intake_review:{source_id}",
                    group="review",
                    kind="intake_review",
                    count=items,
                    source=source_id,
                    subject=short_source_name(
                        next((s.label or s.id for s in cfg.watch.sources if s.id == source_id), source_id)
                    ),
                    outcome=total,
                    items=rows,
                    changesets=to_dismiss,
                    since=min(str(r.data.get("created_at") or "") for r in found),
                )
            )

    # Review: the standing rules to look over, offered at most once a period.
    from engine.rule_review import due, last_acted, review

    found = None if held_only else review(reader, cfg.dispatch.knowledge, now)
    if found is not None and due(reader, cfg.dispatch.knowledge, now, found):
        acted = last_acted(reader)
        lines.append(
            Line(
                key="rule_review",
                group="review",
                kind="rule_review",
                count=len(found.flagged),
                rules=[f.id for f in found.flagged],
                stable_size=found.stable_chars,
                stable_budget=found.stable_budget,
                moved=found.moved,
                days=found.days,
                until=(now + timedelta(days=cfg.dispatch.knowledge.rule_review_every_days))
                .astimezone(zone(cfg))
                .isoformat(),
                since=acted.isoformat() if acted else "",
            )
        )

    to_add = people_to_add.rows(store, cfg, reader)
    # People the assistant offered to add are a line of their own, whenever a look made them (the first and each weekly
    # one), whatever the state of setup's People step; only a person still before that screen in an open walkthrough
    # waits, since setup shows them there first.
    # A person a message names is in the same list, one row with whoever offered them, and has nowhere else to be
    # answered.
    shown_people = [r for r in to_add if r.holds] if first_run.not_reached(ws, "people") else to_add
    if shown_people:
        lines.append(
            Line(
                key=PEOPLE_LINE,
                group="review",
                kind="people_offers",
                count=len(shown_people),
                since=min(r.since for r in shown_people if r.since) if any(r.since for r in shown_people) else "",
            )
        )

    # Review: what the assistant filed under no project, as one line while there is any.
    from engine import filing, likely_same, whose, whose_shown
    from engine.unfiled import unfiled

    # Decide: who something is from, or which side they are on, for what was made with its place left open: one line for
    # each sender, however many items wait on it (`engine/whose.py`). Every question that stands is a line at once
    # (`engine/whose_shown.py`), and stays one until it is answered, whatever else is being read; the screen puts more
    # than a few in one group.
    for ask in [] if held_only else whose_shown.standing(store, cfg, reader):
        if isinstance(ask, likely_same.Ask):
            held = reader.get("person", ask.person)
            other = reader.get("person", ask.other) if ask.other else None
            lines.append(
                Line(
                    key=f"same:{ask.key}",
                    group="decide",
                    kind="same_person",
                    state=ask.why,
                    subject=str(held.data["full_name"]),
                    person=ask.person,
                    other=str(other.data["full_name"]) if other else ask.name,
                    sender_address=ask.address or None,
                    text=ask.shared,
                    untrusted=ask.offer is not None,
                    since=ask.since,
                )
            )
            continue
        lines.append(
            Line(
                key=f"whose:{ask.key}",
                group="decide",
                kind="whose",
                state=ask.about,
                subject=ask.name or None,
                sender_address=ask.address or None,
                person=ask.person,
                count=len(ask.items),
                text=ask.items[0].text,
                names=[i.text for i in ask.items],
                replaces=[f"whose:{key}" for key in ask.replaces],
                reply_actions=[o.action for o in replies if o.action in {i.id for i in ask.items}],
                untrusted=any(i.trust == "untrusted" for i in ask.items),
                since=ask.since,
            )
        )
    # Review: what the assistant filed under Personal because it couldn't tell the side, as one grouped question that
    # opens the questions together (at most one per side a day).
    # This one waits while the first reading of the older mail is under way: more of that mail is still arriving, and
    # what looks unsure now often files itself before the person is asked. It never waits for reading that is held up,
    # which can take days.
    # (Read from the intakes' requests already gathered for the look-over lines, so no second read of the store.)
    reading = any(
        r.data.get("state") in ("queued", "running") and not r.data.get("previous") and r.id not in held_up
        for found in intake_unseen.values()
        for r in found
    )
    asked = None if reading else filing.summary(reader, cfg, now)
    if asked is not None:
        lines.append(
            Line(
                key="filing",
                group="review",
                kind="unfiled",
                state="which_side",
                subject=asked.subject,
                side=asked.side,
                count=asked.count,
                since=asked.since,
                assistant_settles=True,
            )
        )
    # What waits on who it is from is asked about above, never counted here as well.
    waits = whose.waiting(reader, cfg)
    loose = [i for i in unfiled(reader) if (i.kind, i.id) not in waits]
    if loose:
        mine = requests.pm_sources()
        if mine and any(_source_of(reader, i.kind, i.id) in mine for i in loose):
            at_once.add("unfiled")
        lines.append(
            Line(
                key="unfiled", group="review", kind="unfiled", count=len(loose), since=min(i.created_at for i in loose)
            )
        )

    # Review: the questions about words the assistant asked, as one line that opens them together.
    asked_words = new_terms.open_for(reader, people.pm)
    if asked_words:
        lines.append(
            Line(
                key="terms",
                group="review",
                kind="terms",
                count=len(asked_words),
                questions=[q.id for q in asked_words],
                since=min(_created(reader, "question", q.id) for q in asked_words),
            )
        )

    # An area of life the assistant offered for items under the personal project: one line each, a suggestion the person
    # keeps or puts off. It is on Personal's side, where its items are. It names the offer (`subject`), says why in
    # `reason` and lists what it would take in `names` and the messages that wait with it in `mail`, one row for one
    # thing (`names_told` and `mail_told` say of how many items or messages each row is). When its items say more than
    # one side, `choices` are those sides and it is started on the one the person picks.
    for offer in areas.offers(reader, cfg):
        on = areas.could_be_on(reader, cfg, offer, people)
        takes, waits_too = offer_mail.would_take(offer, cfg), offer_mail.waits_with(reader, cfg, offer.id)
        lines.append(
            Line(
                key=f"area:{offer.id}",
                group="review",
                kind="area",
                project=sides.personal_project(reader, cfg),
                text=offer.name,
                subject=offer.id,
                reason=said_to_you(offer.why),
                choices=list(on) if len(on) > 1 else [],
                count=len(offer.items),
                names=[told.text for told in takes],
                names_told=[told.count for told in takes],
                mail=[told.text for told in waits_too],
                mail_told=[told.count for told in waits_too],
                since=offer.id,
            )
        )

    # Send and follow up: who has something to send, then who hasn't answered for a while.
    for s in [] if held_only else sections(store, cfg, today):
        if s.is_pm:
            continue
        if s.to_send:
            lines.append(
                Line(
                    key=f"send:{s.person}",
                    group="send",
                    kind="send",
                    count=s.to_send,
                    person=s.person,
                    project=shared_project(
                        reader,
                        [q["id"] for q in s.questions if q["status"] == "open"],
                        [a["id"] for a in s.actions if a["to_send"]],
                    ),
                    questions=[q["id"] for q in s.questions if q["status"] == "open"],
                    actions=[a["id"] for a in s.actions if a["to_send"]],
                    ready_since=s.ready_since,
                    since=s.name.lower(),
                )
            )
        waiting = [q for q in s.questions if q["chase_due"]]

        # Nothing is chased for someone the person reports to or only watches (design 6.34), so no follow-up is drafted.
        def chased(action: dict[str, Any], person: str = s.person) -> bool:
            # What they are to the person is read for the item's side: "don't chase" taught on one side holds there.
            found = reader.get("action", action["id"])
            side = person_facts.side_of(reader, found.data) if found is not None else None
            return stance_of(reader, cfg.steward, person, side) not in ("report_to", "watch")

        told = [a for a in s.actions if a["chase_due"] and chased(a)]
        tired = _tired_of_waiting(cfg, s, waiting, told)
        if tired is not None:
            kind, item = tired
            lines.append(
                Line(
                    key=f"escalate:{s.person}:{item['id']}",
                    group="send",
                    kind="escalate",
                    count=item["chases"],
                    text=item["title"] if kind == "question" else item["text"],
                    person=s.person,
                    questions=[item["id"]] if kind == "question" else [],
                    actions=[item["id"]] if kind == "action" else [],
                    waiting_days=item["waiting_days"] if kind == "question" else item["told_days"],
                    since=s.name.lower(),
                )
            )
            waiting = [q for q in waiting if q is not item]
            told = [a for a in told if a is not item]
        if waiting or told:
            # In a side's view the line says and dates only what that side holds: a person may be asked things on two.
            asked_here = [q for q in waiting if _of_this_view(reader, in_scope, "question", q["id"])]
            told_here = [a for a in told if _of_this_view(reader, in_scope, "action", a["id"])]
            # A promise whose date is still ahead (`quiet` below zero) hasn't waited yet: the wait is never below zero.
            longest = max(
                [q["waiting_days"] or 0 for q in asked_here]
                + [a["told_days"] if a["told_days"] is not None else max(0, quiet.get(a["id"], 0)) for a in told_here],
                default=None,
            )
            late_on = sorted(
                date.fromisoformat(str(a["due"]))
                for a in told_here
                if a["due"] and not a["due_check"] and str(a["due"]) < today.isoformat()
            )
            window = cfg.ui.followups.action_due_within_days
            dated = sorted(
                (
                    (date.fromisoformat(str(a["due"])), a["text"], a["id"])
                    for a in told_here
                    if a["due"] and not a["due_check"] and (date.fromisoformat(str(a["due"])) - today).days <= window
                ),
                key=lambda x: (x[0], x[1]),
            )
            lines.append(
                Line(
                    key=f"nudge:{s.person}",
                    group="send",
                    kind="nudge",
                    count=len(waiting) + len(told),
                    person=s.person,
                    project=shared_project(reader, [q["id"] for q in waiting], [a["id"] for a in told]),
                    questions=[q["id"] for q in waiting],
                    actions=[a["id"] for a in told],
                    waiting_days=longest,
                    # What they were asked, the longest wait first, so the line says what to ask them about.
                    text=max(
                        [(q["waiting_days"] or 0, q["title"]) for q in asked_here]
                        + [(a["told_days"] or 0, a["text"]) for a in told_here],
                        default=(0, None),
                    )[1],
                    due=late_on[0].isoformat() if late_on else None,
                    overdue=len(late_on),
                    due_items=[
                        {"id": item, "text": text, "due": when.isoformat(), "overdue": when < today}
                        for when, text, item in dated
                    ],
                    replies=max((replied.get(a["id"], 0) for a in told), default=0),
                    since=s.name.lower(),
                )
            )

    if not held_only:
        lines += _day_lines(store, cfg, now)
        lines += _tie_lines(store, cfg)
        lines += _guest_lines(store, cfg, now)
        lines += _same_lines(store, cfg, now)
        lines += _attention_lines(store, cfg, now)

    for_today = todo_now.mine(reader, people, today, here, in_scope)
    if cfg.steward.hold_outside_hours:
        # What the assistant or a rule added on its own waits for the person's hours; what waited arrives under one row.
        caused = release_hours.causes(lines, reader, requests, by_changeset, sources, requests.pm_sources, at_once)
        asked_for = release_hours.asked_to_show(store)
        # A to-do shown because a message says it can't wait keeps the same hours as every other line of that message.
        # One that another line already asks about waits too, and isn't counted a second time.
        said = [one for one in for_today if one.state == todo_now.URGENT]
        alone = {one.action for one in todo_now.without_a_line(reader, said, lines, today)}
        urgent = [_todo_now_line(one) for one in said]
        lines = release_hours.keep_hours(lines, caused, cfg, now, held_out, reader, held_sides, asked_for)
        if urgent:
            came = release_hours.causes(urgent, reader, requests, by_changeset, sources, requests.pm_sources)
            counted = [line for line in urgent if alone & set(line.actions)]
            others = [line for line in urgent if not alone & set(line.actions)]
            kept = release_hours.keep_hours(counted, came, cfg, now, held_out, reader, held_sides, asked_for)
            kept += release_hours.keep_hours(others, came, cfg, now, None, reader, None, asked_for)
            waits = {line.key for line in urgent} - {line.key for line in kept}
            for_today = [one for one in for_today if f"{todo_now.KIND}:{one.action}" not in waits]
    if held_only:
        return []  # only what was held was asked for: it is in `held_out`, and what is shown is not wanted
    lines = once_each(lines)
    # What is for today has its lines last, when every line that may be about the same to-do is there to be seen.
    lines = _with_todos_now(lines, for_today, reader, today, cfg)
    lines = [line for line in lines if not review_batches.routine(line)]
    lines = review_batches.fold(lines, now, cfg.ui.today.fold_batches_after_days, Line)
    lines = _fold_sends(lines, cfg.ui.today.fold_sends_from)
    here = zone(cfg)
    # A day alone is the end of that day less a second, so the end of today itself is one second later.
    end_of_today = (_moment(now.astimezone(here).date().isoformat(), here) or 0.0) + 1
    ranked = sorted(lines, key=lambda line: _rank(line, here, end_of_today))
    undated_risk = (0, end_of_today, GROUPS.index("risk"), float("-inf"))
    for line in ranked:
        line.ahead_of_undated_risk = _rank(line, here, end_of_today) < undated_risk
    return _beside_their_question(ranked)


def _todo_now_line(one: todo_now.Now) -> Line:
    """The line of one of the person's own to-dos that is for today."""
    return Line(
        key=f"{todo_now.KIND}:{one.action}",
        group="risk",
        kind=todo_now.KIND,
        count=1,
        text=one.text,
        subject=one.text,
        project=one.project,
        actions=[one.action],
        state=one.state,
        at=one.at.isoformat() if one.at else None,
        person=one.by,
        sender=one.sender,
    )


def _with_todos_now(lines: list[Line], waiting: list[todo_now.Now], reader: Any, today: date, cfg: Any) -> list[Line]:
    """The lines with one for each of the person's own to-dos that are for today (`todo_now`): the first
    `ui.today.due_lines` of them each on a line of its own, and one line for the rest, whose `parts` are their lines.
    One nobody has touched for a while is asked about on this line alone."""
    made = [
        replace(
            _todo_now_line(one),
            due=today.isoformat() if one.state == todo_now.DUE else None,
            since=f"{place:06d}",  # they keep the order they were picked in
        )
        for place, one in enumerate(todo_now.without_a_line(reader, waiting, lines, today))
    ]
    if not made:
        return lines
    shown = {line.actions[0] for line in made}
    lines = [line for line in lines if not (line.kind == "stale" and set(line.actions) <= shown)]
    put_off = suggestions.off_now(reader, today)  # one put off leaves its place to the next, in the one line too
    made = [line for line in made if not put_off(line)]
    alone = cfg.ui.today.due_lines
    rest = made[alone:]
    if rest:
        states = {line.state for line in rest}
        folded = Line(
            key=todo_now.MORE,
            group="risk",
            kind=todo_now.KIND,
            count=len(rest),
            actions=[line.actions[0] for line in rest],
            state=states.pop() if len(states) == 1 else todo_now.MIXED,
            due=today.isoformat() if any(line.due for line in rest) else None,
            parts=rest,
            since=rest[0].since,
        )
        made = [*made[:alone], folded]
    return [*lines, *made]


def reply_line(owed: reply_lines.Owed) -> Line:
    """The line of one reply the person owes, wherever it is shown: on Today and on the to-do's own page."""
    return Line(
        key=f"reply:{owed.action}",
        group="send",
        kind="reply",
        text=owed.text,
        subject=owed.subject,
        person=owed.asker,
        sender=owed.sender,
        sender_address=owed.sender_address,
        sender_alike=owed.alike,
        reply_unread=owed.reply_unread,
        reply_from=[{"id": fact, "text": text} for fact, text in owed.facts],
        reply_needs=owed.needs,
        sender_unsaid=owed.unsaid or None,
        reply_address=owed.reply_address,
        reply_leaves_out=list(owed.read.unread) if owed.read is not None else [],
        project=owed.project,
        actions=[owed.action],
        reply=owed.reply,
        reply_reviewed=owed.reviewed,
        secret_left_out=owed.secret_left_out or None,
        reply_asks=owed.asks,
        reply_message=owed.message,
        origin=owed.origin,
        untrusted=owed.outside,
        since=owed.received.isoformat(),
    )


def _beside_their_question(ranked: list[Line]) -> list[Line]:
    """The lines with each reply whose sender is still asked about moved to stand right under that question."""
    replies = {line.actions[0]: line for line in ranked if line.kind == "reply"}
    under = {
        line.key: [replies[a] for a in line.reply_actions if a in replies]
        for line in ranked
        if line.kind == "whose" and line.reply_actions
    }
    moved = {id(reply) for found in under.values() for reply in found}
    out: list[Line] = []
    for line in ranked:
        if id(line) in moved:
            continue
        out.append(line)
        for reply in under.get(line.key, []):
            reply.ahead_of_undated_risk = line.ahead_of_undated_risk  # it stands where its question does
            out.append(reply)
    return out


def once_each(lines: list[Line]) -> list[Line]:
    """Each key once: a line that would fall in two groups stays in the higher one only (`GROUPS` is in order, the first
    highest); of two in the same group the one found first stays."""
    best: dict[str, Line] = {}
    for line in lines:
        held = best.get(line.key)
        if held is None or GROUPS.index(line.group) < GROUPS.index(held.group):
            best[line.key] = line
    return [line for line in lines if best[line.key] is line]


def _day_lines(store: Any, cfg: Any, now: datetime) -> list[Line]:
    """The lines about the days ahead: the to-dos that don't fit what is left of today, and the meetings that clash from
    today onward. Each is a risk to the person's own time."""
    lines: list[Line] = []
    held = day_capacity.check(store, cfg, now)
    if held is not None:
        lines.append(
            Line(
                key="capacity",
                group="risk",
                kind="capacity",
                count=len(held.moves),
                actions=[m.action for m in held.moves],
                minutes=held.free_minutes,
                needed_minutes=held.needed_minutes,
                due=held.next_day.isoformat(),
                since=now.astimezone(zone(cfg)).date().isoformat(),
            )
        )
    fine = suggestions.fine_clashes(store.read())
    labels = {s.id: s.label or s.id for s in cfg.watch.sources}
    here = zone(cfg)
    # A run of clashes that share meetings is one line, never one for each pair; `count` is how many meetings are in it.
    for group in day_clashes.groups(day_clashes.upcoming(store, cfg, now), fine):
        clash = group.lead
        link = clash.link
        other_link = clash.other_link
        members = [e.item for pair in group.pairs for e in (pair.first, pair.second)]
        lines.append(
            Line(
                key=group.key,
                group="risk",
                kind="clash",
                count=group.members,
                text=clash.first.item.title,
                other=clash.second.item.title,
                state=clash.state,
                minutes=clash.minutes,
                due=clash.day.isoformat(),
                at=clash.at.isoformat(),
                entry=link[1] if link else None,
                other_entry=other_link[1] if other_link else None,
                occurrence=clash.first.item.occurrence,
                other_occurrence=clash.second.item.occurrence,
                event_page=None if link else f"{clash.first.item.snapshot}@{clash.first.item.start}",
                other_event_page=None if other_link else f"{clash.second.item.snapshot}@{clash.second.item.start}",
                calendar_link=clash.first.item.link,
                other_calendar_link=clash.second.item.link,
                travel_minutes=clash.travel if clash.state == "travel" else None,
                place=clash.first.item.where if clash.state == "travel" else None,
                other_place=clash.second.item.where if clash.state == "travel" else None,
                source_name=_clash_source(clash.first, labels),
                other_source_name=_clash_source(clash.second, labels),
                starts=clash.first.start.astimezone(here).isoformat(),
                ends=clash.first.end.astimezone(here).isoformat(),
                other_starts=clash.second.start.astimezone(here).isoformat(),
                other_ends=clash.second.end.astimezone(here).isoformat(),
                since=clash.at.isoformat(),
                # Every meeting of the group counts for its side: a run that reaches into two sides shows under each.
                side=sides.side_of_entries(store.read(), cfg, members),
                sides=sides.sides_of_entries(store.read(), cfg, members),
                holds=group.pair_keys,
                items=_other_meetings(group, labels, here),
            )
        )
    return lines


def _other_meetings(group: Any, labels: dict[str, str], here: Any) -> list[Line]:
    """For a group of more than two clashing meetings, the ones beyond the first pair, each as a part of the line that
    names it (its calendar, entry and when it is on), so the line's details can list every meeting of the group."""
    seen = {day_clashes.entry_id(group.lead.first), day_clashes.entry_id(group.lead.second)}
    more: list[Line] = []
    for pair in group.pairs:
        for entry in (pair.first, pair.second):
            if day_clashes.entry_id(entry) in seen:
                continue
            seen.add(day_clashes.entry_id(entry))
            link = day_clashes.entry_link(entry)
            more.append(
                Line(
                    key=f"{group.key}#{entry.item.snapshot}",
                    group="risk",
                    kind="clash",
                    text=entry.item.title,
                    entry=link[1] if link else None,
                    event_page=None if link else f"{entry.item.snapshot}@{entry.item.start}",
                    occurrence=entry.item.occurrence,
                    calendar_link=entry.item.link,
                    source_name=_clash_source(entry, labels),
                    starts=entry.start.astimezone(here).isoformat(),
                    ends=entry.end.astimezone(here).isoformat(),
                    since=group.at.isoformat(),
                )
            )
    return sorted(more, key=lambda m: m.starts or "")


def _tie_lines(store: Any, cfg: Any) -> list[Line]:
    """One line for each calendar entry proposed for an open to-do, for the person to say whether it is the one."""
    from engine import entry_ties

    return [
        Line(
            key=f"tie:{action.id}",
            group="decide",
            kind="tie",
            text=str(action.data["text"]),
            subject=str(action.data["text"]),
            other=str(entry.data["title"]),
            entry=entry.id,
            actions=[action.id],
            due=day_text(entry.data["start"], zone(cfg)),
            project=action.data.get("project"),
            since=day_text(entry.data["start"], zone(cfg)),
        )
        for action, entry in entry_ties.proposals(store.read(), zone(cfg))
    ]


def _same_lines(store: Any, cfg: Any, now: datetime) -> list[Line]:
    """One line for each entry made from an input that looks like a calendar event at the same moment, asking whether
    they are the same (`engine.entry_same`); until it is answered the pair never counts as a clash."""
    from engine import entry_same

    here = zone(cfg)
    view = store.read()
    labels = {s.id: s.label or s.id for s in cfg.watch.sources}
    return [
        Line(
            key=f"same:{pair.own.item.snapshot}",
            group="decide",
            kind="same",
            text=pair.own.item.title,
            other=pair.other.item.title,
            other_source_name=_clash_source(pair.other, labels),
            **_made_from(view, pair.own.item.snapshot),
            entry=pair.own.item.snapshot,
            starts=pair.own.start.astimezone(here).isoformat(),
            due=day_text(pair.own.item.start, here),
            since=day_text(pair.own.item.start, here),
        )
        for pair in entry_same.proposals(store, cfg, now)
    ]


def _made_from(view: Any, event_id: str) -> dict[str, Any]:
    """What the app's own entry was made from, for the question whether it is a calendar's event: the kind of saved
    input (`state`) and its title (`subject`). Nothing when the input isn't there to name."""
    from engine.titles import source_kind

    event = view.get("event", event_id)
    source = view.get("source", event.data["source"]) if event is not None and event.data.get("source") else None
    if source is None or not source.data.get("title"):
        return {}
    watched = source.data.get("watched") or {}
    kind = source_kind(source.data, watched_kind=watched_kind(view, watched.get("source"), watched.get("key")))
    return {
        "state": {"email": "mail", "note": "note", "pasted": "handed"}.get(kind, "read"),
        "subject": str(source.data["title"]),
    }


def _guest_lines(store: Any, cfg: Any, now: datetime) -> list[Line]:
    """One line for each plain calendar entry that has known people proposed as on it, for the person to say whether
    they are (`engine.entry_guests`)."""
    from engine import entry_guests

    reader = store.read()
    today = now.astimezone(zone(cfg)).date()
    return [
        Line(
            key=f"guests:{entry.id}",
            group="decide",
            kind="guests",
            text=str(entry.data["title"]),
            subject=str(entry.data["title"]),
            names=[str(reader.get("person", p).data["full_name"]) for p in people],
            entry=entry.id,
            due=day_text(entry.data["start"], zone(cfg)),
            project=entry.data.get("project"),
            since=day_text(entry.data["start"], zone(cfg)),
        )
        for entry, people in entry_guests.proposals(reader, today, zone(cfg))
    ]


def _attention_lines(store: Any, cfg: Any, now: datetime) -> list[Line]:
    """One line for each kind of suggestion the person's own dismissals reached a threshold for, asking whether to quiet
    it into the brief (or stop offering it). Nothing is quieted until they say yes (`engine.attention_learning`)."""
    reader = store.read()
    today = now.astimezone(zone(cfg)).date()
    found = attention_learning.proposals(reader, cfg, now, suggestions.KINDS, suggestions.snoozed(reader, today))
    return [
        Line(
            key=attention_learning.line_key(p.kind),
            group="decide",
            kind="attention",
            count=p.count,
            text=p.kind,
            state=p.state,
            since=now.date().isoformat(),
        )
        for p in found
    ]


def _clash_source(entry: Any, labels: dict[str, str]) -> str | None:
    """The name of the calendar an entry comes from; none for the app's own entries."""
    item = entry.item
    if item.own or not item.source:
        return None
    return labels.get(item.source, item.source)


def _tired_of_waiting(
    cfg: Any, s: Any, waiting: list[dict[str, Any]], told: list[dict[str, Any]]
) -> tuple[str, Any] | None:
    """The one thing a person has had the most follow-ups about, when it has had `ui.followups.escalate_after_chases` of
    them and is due another, so Today suggests asking someone else. The most follow-ups first, then the longest wait,
    then the first id. None when the setting is zero or nothing has had that many."""
    after = cfg.ui.followups.escalate_after_chases
    if not after:
        return None
    found = [
        *(("question", q, q["chases"], q["waiting_days"] or 0) for q in waiting),
        *(("action", a, a["chases"], a["told_days"] or 0) for a in told),
    ]
    found = [f for f in found if f[2] >= after]
    if not found:
        return None
    kind, item, _chases, _days = min(found, key=lambda f: (-f[2], -f[3], f[1]["id"]))
    return kind, item


def _borrow_questions(ws: Any, store: Any, cfg: Any, now: datetime, requests: Any) -> list[Line]:
    """One question per tier whose work waits on paused accounts while an account of another tier is free to take it
    and the person has not answered for this pause: which account, how many waiting items it would take, what they
    would cost together there and when the paused account's limit resets."""
    import os

    from engine.ai.borrow import Borrowed, borrowed_path, lendable
    from engine.ai.checked import cannot_stand_in
    from engine.ai.pauses import Pauses, pauses_path
    from engine.ai.router import Router
    from engine.dispatcher import _data_level, estimate_request

    paused = Pauses(pauses_path(store), lambda: now).active()
    waiting: dict[str, list[Any]] = {}
    for req in requests.values():
        cause = req.data.get("cause") or {}
        if (
            req.data.get("state") == "queued"
            and not req.data.get("dismissed")
            and cause.get("kind") == "paused"
            and cause.get("tier")
            and cause.get("account") in paused
        ):
            waiting.setdefault(cause["tier"], []).append(req)
    if not waiting:
        return []
    answers = Borrowed(borrowed_path(store), lambda: now)
    unchecked = {(s.tier, s.ref) for s in cannot_stand_in(ws, cfg)}
    router = Router(cfg, store, env=os.environ, now=lambda: now)
    found: list[Line] = []
    for tier, reqs in sorted(waiting.items()):
        if answers.get(tier) is not None or tier not in cfg.ai.tiers:
            continue
        offered = lendable(cfg, tier, [_data_level(store, r.data) for r in reqs], set(paused), unchecked)
        if offered is None:
            continue
        ref, _ = offered
        provider, _, model = ref.partition("/")
        takes = [r for r in reqs if _fits(cfg, provider, _data_level(store, r.data))]
        if not takes:
            continue  # nothing the account could take, so nothing to ask about
        priced: list[float] = []
        # An estimate builds the request's packet, so it is kept with the store for as long as the request, its
        # price and the account stay as they are.
        kept: dict[tuple[str, int, str, str], float | None] = store.__dict__.setdefault("_borrow_estimates", {})
        for req in takes:
            key = (req.id, req.version, ref, repr(cfg.ai.prices.get(ref)))
            if key not in kept:
                if len(kept) > 2000:
                    kept.clear()
                try:
                    kept[key] = estimate_request(ws, store, cfg, router, req.id, now, use=ref)
                except Exception:
                    kept[key] = None
            if kept[key] is not None:
                priced.append(kept[key])
        first = min(reqs, key=lambda r: (r.data.get("cause") or {}).get("until") or "")
        cause = first.data.get("cause") or {}
        found.append(
            Line(
                key=f"borrow:{tier}",
                group="decide",
                kind="borrow",
                count=len(takes),
                text=cause.get("account"),
                account=provider,
                model=model,
                tier=tier,
                until=paused[cause["account"]].isoformat(),
                estimate_usd=round(sum(priced), 4) if priced else None,
                unpriced=len(takes) - len(priced),
                since=paused[cause["account"]].isoformat(),
            )
        )
    return found


def _fits(cfg: Any, provider: str, level: str) -> bool:
    """Whether an account may see material at a data level."""
    from engine.ai.router import LEVELS

    return LEVELS.index(level) <= max(LEVELS.index(lv) for lv in cfg.ai.providers[provider].allowed_data)


@dataclass(frozen=True)
class KindRow:
    """How one kind of line is put in order: its `place` in its group, and `time`, the parts of the line that say when
    it needs the person (the earliest counts), empty for a kind that has no time of its own. `among` is the group it is
    ordered with when that isn't the one it is labeled as. A `suggested` kind asks for nothing: it comes after every
    line that does, whatever its day, and isn't counted among the things that need the person."""

    place: float
    time: tuple[str, ...]
    among: str | None = None
    suggested: bool = False


#: Every kind of line, with its place and its time. A kind is added here in the change that adds it: a kind with no row
#: can't be put in order (`tests/test_needed_by.py`).
KINDS: dict[str, KindRow] = {
    "borrow": KindRow(1, ()),
    "stuck": KindRow(-4, ("needed_by", "due", "blocks")),
    "failing_step": KindRow(-1, ()),
    "handover": KindRow(-3, ("needed_by", "due", "blocks")),
    "restart": KindRow(-2, ("needed_by", "due", "blocks")),
    "first_go": KindRow(-1, ()),
    "decision": KindRow(0, ("needed_by", "due", "blocks")),
    "who_is": KindRow(1, ("needed_by", "due", "blocks")),
    "owner": KindRow(2, ("needed_by", "due", "blocks")),
    "held": KindRow(3, ()),
    "endings": KindRow(3, ()),
    "go": KindRow(4, ()),
    "catch_up_go": KindRow(4, ()),
    "intake_go": KindRow(4, ()),
    "older_read": KindRow(1, ()),
    "source_older_copy": KindRow(1, ()),
    "source_gone": KindRow(0, ()),
    "side_needed": KindRow(0, ()),
    "whose": KindRow(0.5, ()),
    "same_person": KindRow(0.55, ()),
    "draft_offer": KindRow(3.8, (), among="review"),  # a suggestion, whatever its label
    "person_side": KindRow(0, ()),
    "refused": KindRow(5, ()),
    "no_effect": KindRow(5.5, ()),
    "question": KindRow(6, ("needed_by", "due", "blocks")),
    "invitation": KindRow(7, ("at",)),
    "failed": KindRow(0, ()),
    "paused": KindRow(1, ()),
    "limit": KindRow(1, ()),
    "offline": KindRow(1, ()),
    "overdue": KindRow(2, ("needed_by", "due", "blocks")),
    # After what stops the assistant and what has a clock time today; the time of one due at a meeting only orders it
    # among the others.
    "todo_now": KindRow(1.5, ()),
    "capacity": KindRow(2, ()),
    "clash": KindRow(3, ("at", "due", "blocks")),
    "tie": KindRow(3.5, ()),
    "guests": KindRow(3.55, ()),
    "same": KindRow(3.55, ()),
    "attention": KindRow(3.6, ()),
    "promise": KindRow(2, ("due",)),
    "reminder": KindRow(0, ("at",)),
    "reminder_digest": KindRow(1, ("reminders",)),
    "date_reminder": KindRow(1, ("needed_by", "due", "blocks")),
    "reply": KindRow(-2, (), among="review"),  # someone waits for it, so it stands above everything only suggested
    "sent_check": KindRow(2, ()),
    "since_yesterday": KindRow(3, ()),
    "account_check": KindRow(1, ()),
    "switch_failed": KindRow(1, ()),
    "account_move": KindRow(2, ()),
    "sent_folder": KindRow(2, ()),
    "folder_rename": KindRow(3, ()),
    "restore": KindRow(-1.5, ()),
    "update": KindRow(3.2, ()),
    "updated": KindRow(-1.5, ()),
    "addon_update": KindRow(3.2, ()),
    "model_watch": KindRow(2, ()),
    "model_moved": KindRow(2, ()),
    "cost_gap": KindRow(3, ()),
    "cost_read_failed": KindRow(1, ()),
    "identity": KindRow(0, ()),
    "work_access": KindRow(1, ()),
    "credential": KindRow(1, ()),
    "no_account": KindRow(0, ()),
    "pack_tier": KindRow(1, ()),
    "backup": KindRow(1, ()),
    "extractor": KindRow(1, ()),
    "slow_work": KindRow(1, ()),
    "ended": KindRow(1, ()),
    "addon_off": KindRow(1, ()),
    "forget_unfinished": KindRow(1, ()),
    "review": KindRow(0, ()),
    "intake_review": KindRow(0, ()),
    "batches": KindRow(0, ()),
    "rule_review": KindRow(1, ()),
    "people_offers": KindRow(2, ()),
    "unfiled": KindRow(4, ()),
    "area": KindRow(4.5, (), suggested=True),
    "answer": KindRow(0, ()),
    "stale": KindRow(5, ()),
    "needs_date": KindRow(4.8, ()),
    "work_draft": KindRow(0.5, ()),
    "pattern": KindRow(5.5, ()),
    "moved": KindRow(6, ()),
    "send": KindRow(0, ()),
    "sends": KindRow(0, ()),
    "nudge": KindRow(1, ()),
    "quiet_promise": KindRow(1.5, ()),
    "escalate": KindRow(2, ()),
    "meeting_prep": KindRow(0.5, ()),
    "meeting_capture": KindRow(0.6, ()),
    "called_off": KindRow(0.4, ()),
    "called_off_todos": KindRow(0.4, ()),
    "source_unread": KindRow(9, ()),
    "project_ending": KindRow(9, ()),
    "terms": KindRow(9, ()),
    "batch_item": KindRow(9, ()),
}


#: The statuses of a to-do or a question that mean it is no longer as the assistant made it, and the word for each.
_SETTLED_WORDS = {
    "action": {"dropped": "dropped", "done": "done"},
    "question": {"dropped": "dropped", "answered": "answered"},
}


def _less_held(outcome: dict[str, int], copies: int) -> dict[str, int]:
    """A count of what a batch holds, less the held steps shown as one row with another that does the same."""
    left = outcome.get("held", 0) - copies
    kept = {word: n for word, n in outcome.items() if word != "held"}
    return {**kept, "held": left} if left > 0 else kept


def _one_row_each(rows: list[Line]) -> list[Line]:
    """A look-over lists each thing once: rows about the same made record (one op's outcome told twice) are shown by
    the first. Two records with the same words are two rows, since each can be corrected, dropped or undone on its own;
    a row whose record isn't known is told apart by its words. Rows that wait for the person's yes or were refused each
    keep their own, as each is answered or explained on its own."""
    seen: set[tuple[str | None, str]] = set()
    kept: list[Line] = []
    for row in rows:
        if row.kind == "batch_item" and row.what in ("action", "question", "draft"):
            key = (row.what, row.made or " ".join((row.text or "").lower().split()))
            if key in seen:
                continue
            seen.add(key)
        kept.append(row)
    return kept


def _settled_since(
    view: Any, outcome: dict[str, Any], me: str | None
) -> tuple[str, bool, str | None, int | None] | None:
    """Where the to-do or question an applied op made stands now when it is no longer as made: its word (`dropped`,
    `done`, `answered`, or `gone` when the record is deleted), whether the person's own hand did it, the change that
    did it and the op in that change, so Undo takes back that op alone. None while it is as the assistant made it, and
    for an op that made neither."""
    made = next((r for r in outcome.get("records") or [] if r.get("kind") in _SETTLED_WORDS), None)
    if made is None:
        return None
    found = view.get(made["kind"], made["id"])
    if found is None:
        return "gone", False, None, None
    word = _SETTLED_WORDS[made["kind"]].get(str(found.data.get("status")))
    if word is None:
        return None
    last = next(
        (
            row
            for row in reversed(view.ledger(kind=made["kind"], record_id=made["id"], fields=["status"]))
            if row["after"] == found.data.get("status")
        ),
        None,
    )
    index = str((last or {}).get("op") or "").partition("#")[2]
    return (
        word,
        bool(last and last["actor"] == "pm"),
        (last or {}).get("changeset"),
        int(index) if index.isdigit() else None,
    )


def fresh_label(view: Any, outcome: dict[str, Any]) -> dict[str, Any]:
    """An op's outcome with the label of a draft worked out as it reads now, so a draft made before its wording changed
    reads the current way. Any other outcome, and a draft whose record is gone, is left as it was kept."""
    op = outcome.get("op") or {}
    if view is None or op.get("op") != "text.draft":
        return outcome
    from pydantic import ValidationError

    from engine.ops import TextDraftOp

    try:
        label = TextDraftOp(**op).describe(view)
    except (ValidationError, TypeError, KeyError):
        return outcome
    return {**outcome, "label": label} if label else outcome


def short_source_name(name: str) -> str:
    """A source named for a line: its label, and when the label is an address, the part before the @."""
    head, at, _ = name.partition("@")
    return head if at and head else name


def _comes_with_another(outcome: dict[str, Any], outcomes: list[dict[str, Any]]) -> bool:
    """Whether a held step only waits for an earlier one that waits itself: it asks nothing of its own, and the answer
    to that one settles it."""
    first = outcome.get("waits_for") if outcome.get("status") == "held" else None
    return first is not None and any(o.get("index") == first and o.get("status") == "held" for o in outcomes)


def _look_word(cs: dict[str, Any], outcome: dict[str, Any], origin: str | None) -> str | None:
    return review_batches.look_word(outcome, outside=review_batches.from_someone(cs, origin))


def _outcome_of(
    cs: dict[str, Any], origin: str | None, leave_out: set[int] | frozenset[int] = frozenset(), view: Any = None
) -> tuple[dict[str, int], list[dict[str, Any]]]:
    """What in a changeset needs a look (`engine/review_batches.py`), counted by the word the screen uses: a held or a
    refused op is counted as such and under that word alone, so the words add up to the rows. Also the ops that are
    shown: those applied that need a look and those held. The ops whose index is in `leave_out` (those asked on a line
    of their own) are counted nowhere, nor is a held op that comes in with another one that waits. What is filed quietly
    (a fact, a source, a note) and an answer, which changed nothing, are not here."""
    outcome: dict[str, int] = {}
    shown: list[dict[str, Any]] = []
    for o in cs.get("ops", []):
        word = _look_word(cs, o, origin)
        if o.get("index") in leave_out or word is None or _comes_with_another(o, cs.get("ops", [])):
            continue
        if review_batches.already_there(view, o):
            continue
        outcome[word] = outcome.get(word, 0) + 1
        if word == "refused":
            continue
        shown.append(fresh_label(view, o))
    return outcome, shown


#: The kinds of record an op's `id` names, by the op's name before the dot.
_OP_RECORD = {"action": "action", "question": "question", "event": "event"}


def _did(reader: Any, outcome: dict[str, Any], pm: str | None) -> dict[str, str | None] | None:
    """What one applied op did, as its name and the words of the item it is about, for a review line that covers it
    alone (the screen says it in the past tense)."""
    op = outcome.get("op") or {}
    name = str(op.get("op") or "")
    kind = _OP_RECORD.get(name.partition(".")[0])
    found = reader.get(kind, op["id"]) if kind and op.get("id") else None
    item = _op_text(found.data if found is not None else op)
    item = " ".join(item.split())
    if not name or not item:
        return None
    did = {"op": name, "item": item}
    if name == "question.add" and (made := reader.get("question", _made_id(outcome))) is not None:
        did["unsent"] = question_sent.unsent(made.data, pm)
    return did


def _made_id(outcome: dict[str, Any]) -> str:
    """The id of the record an op made, or an empty text when it made none."""
    return next((str(r["id"]) for r in outcome.get("records") or [] if r.get("id")), "")


def _aware(stamp: str) -> datetime:
    """A stored time as a moment with a zone."""
    at = datetime.fromisoformat(stamp)
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def _fold_sends(lines: list[Line], from_count: int) -> list[Line]:
    """Messages to send, one line for each person, become one line when there are `from_count` or more of them (`sends`:
    `parts` the person lines, `count` the items in all, `ready_since` the oldest day any became ready). Zero turns
    folding off. Follow-up lines are never folded: each is about one person's wait."""
    sending = [line for line in lines if line.kind == "send"]
    if from_count <= 0 or len(sending) < from_count:
        return lines
    dated = [line.ready_since for line in sending if line.ready_since]
    folded = Line(
        key="sends",
        group="send",
        kind="sends",
        count=sum(line.count for line in sending),
        parts=sending,
        questions=[q for line in sending for q in line.questions],
        actions=[a for line in sending for a in line.actions],
        ready_since=min(dated) if dated else None,
        since=min(line.since for line in sending),
    )
    out: list[Line] = []
    placed = False
    for line in lines:
        if line.kind == "send":
            if not placed:
                out.append(folded)
                placed = True
            continue
        out.append(line)
    return out


def _earliest(times: list[str], here: Any) -> str | None:
    """The earliest of some day or day-with-time texts, as the text given; None when none can be read."""
    read = [(m, t) for t in times if (m := _moment(t, here)) is not None]
    return min(read)[1] if read else None


def _moment(text: str | None, here: Any) -> float | None:
    """A day or a day with a time as a point in time on the person's own clock; a day alone is the end of that day, so
    work with a time that day comes first. None when there is none or it can't be read."""
    if not text:
        return None
    try:
        if "T" in text:
            when = datetime.fromisoformat(text)
            return (when if when.tzinfo is not None else when.replace(tzinfo=here)).timestamp()
        return (
            datetime.combine(date.fromisoformat(text) + timedelta(days=1), datetime.min.time(), tzinfo=here).timestamp()
            - 1
        )
    except ValueError:
        return None


def needs_person_at(line: Line, here: Any) -> float | None:
    """When a line needs the person, as a point in time, or None when it has no time: a question's Needed by, a clash's
    or an invitation's start, the moment of a reminder, an overdue, due or promised day (`KINDS`). A decision that open
    work waits on takes the earliest of its own time and that work's day. A line with none is untimed (`blocks` names
    the work it holds up)."""
    said: list[str | None] = []
    for part in KINDS[line.kind].time:
        if part == "blocks":
            said += [b.get("due") for b in line.blocks]
        elif part == "reminders":
            said += [r["at"] for r in line.reminders]
        else:
            said.append(getattr(line, part))
    found = [m for text in said if (m := _moment(text, here)) is not None]
    return min(found) if found else None


def _rank(line: Line, here: Any = None, end_of_today: float | None = None) -> tuple[Any, ...]:
    """What setup has not finished is last, and what is only suggested comes just before it. Then when the line needs
    the person, earliest first. A stopped line (stuck, held for a restart, the folder's handover) has the earliest time
    of the time-bound work it is known to stall (`blocks`); when none is known it has no time. A line with no time ranks
    as the end of today (`end_of_today`), as a sort fallback only: what is timed earlier today comes before it and what
    is timed later after it. Equal times keep the group (the one the kind is ordered with, `KindRow.among`), then the
    kind's place in it, then oldest (or longest waiting) first."""
    after = 2 if line.group == "setup" else 1 if KINDS[line.kind].suggested else 0
    place = KINDS[line.kind].place
    group = GROUPS.index(KINDS[line.kind].among or line.group)
    when = needs_person_at(line, here) if here is not None else None
    if when is None:
        when = end_of_today if end_of_today is not None else 0.0
    if line.kind == "nudge":
        return (
            after,
            when,
            group,
            place,
            -(line.waiting_days or 0),
            line.since,
        )
    if line.kind == "whose":  # the questions that settle the most items come first
        return (after, when, group, place, -line.count, line.since, line.key)
    return (after, when, group, place, line.since, line.key)


def watched_kind(reader: Any, source: str | None, key: str | None) -> str | None:
    """What a watched item said it was (email or calendar), by its source and key, from the one snapshot kept for it
    (found through an index, never by going over every snapshot)."""
    if not source or not key:
        return None
    return kind_of_snapshots(reader.find("snapshot", {"source": source, "key": key}))


def kind_of_snapshots(snapshots: Any) -> str | None:
    """What a watched item said it was (email or calendar), from the snapshots kept for its source and key, oldest
    first (the latest that says wins)."""
    found = None
    for snap in snapshots:
        if snap.data.get("message"):
            found = "email"
        elif snap.data.get("event"):
            found = "calendar"
    return found


def _op_text(op: dict[str, Any]) -> str:
    for key in ("text", "title", "name", "full_name", "answer"):
        if op.get(key):
            return str(op[key])
    return ""


def _one_text(reader: Any, action_id: str) -> str | None:
    action = reader.get("action", action_id)
    return str(action.data["text"]) if action is not None and action.data.get("text") else None


def request_project(
    reader: Any, req: Any, changeset: dict[str, Any], source: dict[str, Any] | None = None
) -> str | None:
    """The one project a request's work is about, for its line's tag: the project the person named for it, else the
    project of what it is about, else the source's only one, else the one project every change it made names. None when
    it is about none or several. `source` is the request's input when the caller has it (as the record's data)."""
    d = req.data
    if d.get("project"):
        return str(d["project"])
    about = d.get("about") or {}
    found = reader.get(about["kind"], about["id"]) if about.get("kind") and about.get("id") else None
    if found is not None:
        project = found.id if found.kind == "project" else found.data.get("project")
        if project:
            return str(project)
    if source is None and d.get("source"):
        stored = reader.get("source", d["source"])
        source = stored.data if stored is not None else None
    projects = (source.get("projects") if source is not None else None) or []
    if len(projects) == 1:
        return str(projects[0])
    named = {
        (outcome.get("op") or {}).get("project")
        for outcome in changeset.get("ops", [])
        if (outcome.get("op") or {}).get("project")
    }
    return str(next(iter(named))) if len(named) == 1 else None


def _all_in(reader: Any, project: str | None, outcomes: list[dict[str, Any]]) -> bool:
    """Whether every to-do and question these changes make or are about is in the project, so the one line for them may
    name it. A change to anything else says nothing either way."""
    for outcome in outcomes:
        op = outcome.get("op") or {}
        refs = [(r.get("kind"), r.get("id")) for r in outcome.get("records") or []]
        found = [r for kind, i in refs if kind in ("action", "question") and i and (r := reader.get(kind, i))]
        if not found and op.get("op") in ("action.add", "question.add"):
            if op.get("project") != project:
                return False  # one still waiting for a yes, so there is no record of it yet
        elif any(project not in sides.projects_of(r.data) for r in found):
            return False
    return True


def shared_project(reader: Any, questions: list[str], actions: list[str]) -> str | None:
    """The project a line's questions and actions all belong to, for its tag; None when any of them has none or they
    belong to different ones, so the tag never claims more than the line holds."""
    found: set[str | None] = set()
    for kind, ids in (("question", questions), ("action", actions)):
        for record_id in ids:
            record = reader.get(kind, record_id)
            if record is None:
                continue
            data = record.data
            found.add((data.get("projects") or [None])[0] if kind == "question" else data.get("project"))
    return next(iter(found)) if len(found) == 1 and None not in found else None


def _created(reader: Any, kind: str, record_id: str) -> str:
    entries = reader.ledger(kind=kind, record_id=record_id)
    return str(entries[0]["at"]) if entries else ""


def _sorting_account(cfg: Any) -> str | None:
    """The account the assistant's sorting of mail runs on first: its tier's main account."""
    from engine.mail_sorting import KIND
    from engine.tasks import settings, task_kind

    try:
        tier = cfg.ai.tiers.get(settings(cfg, task_kind(KIND)).tier)
    except (KeyError, AttributeError):
        return None
    return tier.use.split("/", 1)[0] if tier is not None and tier.use else None
