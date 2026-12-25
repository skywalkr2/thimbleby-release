"""Where the free text a person types goes (design 6.5): the one place every route that takes it is declared.

Anything the person types that could change the work is an input, so a route that takes free text either hands it to
the assistant or says why it stays local. The self-check (`engine/selfcheck/free_text.py`) lists the routes whose
request has free text, by the rule written there, and fails for any route not declared here, or declared here and gone.

A route key is the method and the path as the API's schema writes it. A declaration is one of:
- `to_assistant`: the text becomes an input the assistant reads, either through `engine.intake.note_as_input` (a note
  on an action or question) or because the route itself queues the work with the text.
- `local_only`: the text is a name, a label, an address or a setting kept as the person's own record, or a choice among
  items; nothing the assistant should read as a note.
"""

from __future__ import annotations

from dataclasses import dataclass

TO_ASSISTANT = "to_assistant"
LOCAL_ONLY = "local_only"


@dataclass(frozen=True)
class Declared:
    kind: str
    reason: str


def _to(reason: str) -> Declared:
    return Declared(TO_ASSISTANT, reason)


def _local(reason: str) -> Declared:
    return Declared(LOCAL_ONLY, reason)


_ACCOUNT = "an AI account's settings: names, addresses and options kept as the person's configuration"
_SETTING = "settings kept as the person's configuration"
_DETAILS = "details of a record the person keeps for reading"

ROUTES: dict[str, Declared] = {
    # A note on an action or a question: handed in as the person's own words.
    "POST /api/actions/{action_id}/status": _to("the note typed with Mark done or reopen, through the note helper"),
    "POST /api/changesets/{cs_id}/ops/{index}/decline": _to(
        "the note typed with Keep it open, through the note helper"
    ),
    "POST /api/followups/{person}/actions/{action_id}/finished": _to(
        "the note typed with They finished it, through the note helper"
    ),
    "POST /api/followups/{person}/actions/{action_id}/followed-up": _to(
        "the note typed with Followed up, through the note helper"
    ),
    "POST /api/questions/{qid}/pick-owner": _to("the note typed with the owner's pick, through the note helper"),
    "POST /api/questions/{qid}/answer": _to("a written answer or a note with a pick, through the note helper"),
    "POST /api/records/edit": _to("text added to an action's notes goes through the note helper"),
    "POST /api/items/{kind}/{id}/change": _to(
        "the note asking for a change to an action, question, decision, calendar entry or fact is queued as an input "
        "about that item, through the note helper"
    ),
    # Routes that queue the assistant's work with the person's text.
    "POST /api/handin": _to("the person's note and pasted material become an input"),
    "POST /api/handled/{snapshot_id}/work": _to(
        "the person's line on why a set-aside message matters goes with the work it starts, as their own words"
    ),
    "POST /api/missed": _to("the sentence saying what the assistant missed is handed in as the person's own note"),
    "POST /api/asks/{request_id}/correction": _to(
        "what an answer got wrong is recorded as a correction, which the assistant learns from at once"
    ),
    "POST /api/ask": _to("a question to the assistant is queued as an ask"),
    "POST /api/records/{kind}/{record_id}/conversation": _to(
        "a message about a record is queued as an ask about it, read as the person's own words"
    ),
    "POST /api/records/{kind}/{record_id}/conversation/work": _to(
        "the instruction the person confirmed is queued as a note on one side, with only the originals they ticked"
    ),
    "POST /api/changesets/{cs_id}/send-back": _to("the note on the changes sent back is queued with the new run"),
    "POST /api/questions/{qid}/reply": _to("a pasted reply is handed in with a note saying which question it answers"),
    "POST /api/task-kinds/{name}/start": _to("the note on a started piece of work is queued with it"),
    "POST /api/actions/{action_id}/hand-over": _to(
        "what the person wants from the work is queued with the request, read as their own note"
    ),
    "POST /api/meetings/{event_id}/capture": _to(
        "what happened at a calendar entry is handed in as the person's own note typed on it, through the note helper"
    ),
    "POST /api/meetings/{event_id}/prep-note": _to(
        "what the person wants from the prep note is queued with the request"
    ),
    "POST /api/brief/message": _to("what the person wants from the week's message is queued with the request"),
    # Local: the text is the person's own record or setting.
    "POST /api/mail/{snapshot_id}/set-aside": _local(
        "the reason a message was set aside with, sent back unchanged by Undo of Bring it in so it returns as it was"
    ),
    "POST /api/events/{event_id}/drop": _local(
        "the reason a called-off calendar entry is dropped, kept on the entry as the person's own record of it"
    ),
    "POST /api/files/{file_id}/edit": _local("a file's new name or description, kept as the person's own record of it"),
    "POST /api/suggestions/choose": _local(
        "the wording of a choice on a suggestion line, taken from the wording sheet and kept as a to-do's reason, what "
        "it waits for or how it repeats; the person typed nothing"
    ),
    "POST /api/todos": _local(
        "the words of a to-do the person adds by hand, kept as its text with its day, owners and repeat; no assistant "
        "reads anything and it is not a note"
    ),
    "POST /api/todos/title": _local(
        "the title being typed for a to-do, read by rules for the day or the repeat it ends with; nothing is kept"
    ),
    "POST /api/followups/{person}/mark-sent": _local(
        "the message as sent, compared with the draft for a quality signal; not a note"
    ),
    "POST /api/followups/{person}/followed-up": _local(
        "the follow-up message as sent, compared with the draft for a quality signal; not a note"
    ),
    "POST /api/questions/{qid}/reword": _local(
        "the person's own new wording of a question, kept as the question's text and recorded as a correction; not a "
        "note"
    ),
    "POST /api/questions/{qid}/drop": _local(
        "the reason the person dropped a question, kept with it and with the correction; not a note"
    ),
    "POST /api/not-mine/{kind}/{item_id}": _local(
        "the person's own words for why a source's items aren't theirs to track, kept as the reason of each drop and "
        "with its correction; not a note"
    ),
    "POST /api/actions/{action_id}/drop": _local(
        "the reason the person dropped an action, kept with it and with the correction; not a note"
    ),
    "POST /api/replies/{action_id}/answered": _local(
        "the few words the person gives for how a reply they owed was answered, kept as the evidence of the close; "
        "not a note"
    ),
    "POST /api/actions/{action_id}/reply": _local(
        "the person's own wording of a reply the assistant drafted, kept with the action and recorded as a correction; "
        "not a note"
    ),
    "POST /api/texts/edit": _local("the person's own edit of a long text, kept as their version of it"),
    "POST /api/knowledge/{entry_id}/narrow": _local(
        "the person's own limit on what a rule or entry applies to, kept as its scope; not a note"
    ),
    "POST /api/changesets/{cs_id}/ops/{index}/release": _local(
        "a rule in the person's own words, saved as they wrote it in place of the assistant's wording of it"
    ),
    "POST /api/changesets/{cs_id}/ops/{index}/rule-answer": _local(
        "the person's choice of which rule wins, and the projects they limit the new rule to; not a note"
    ),
    "POST /api/organizations": _local(_DETAILS),
    "POST /api/organizations/{oid}": _local(_DETAILS),
    "POST /api/projects": _local(_DETAILS),
    "POST /api/projects/{prj}": _local(_DETAILS),
    "POST /api/settings": _local(_SETTING),
    "POST /api/ai/accounts": _local(_ACCOUNT),
    "POST /api/ai/account-check": _local(_ACCOUNT + ", checked before they are saved"),
    "POST /api/data-forms/{name}/file": _local("the values of a data file the person edits as configuration"),
    "POST /api/data-forms/{name}/remove": _local("the values of a data file the person edits as configuration"),
    "POST /api/setup/business": _local(
        "a side's description, kept on the side as its own record, never read as a note"
    ),
    "POST /api/setup/work": _local("a side's description, kept on the side as its own record, never read as a note"),
    "POST /api/sides/{side}/people": _local("what someone is on a side: their roles and notes, kept on their record"),
    "POST /api/sides/{side}/people/{pid}": _local("a change to what someone is on a side, kept on their record"),
    "POST /api/setup/people-paste": _local("a list of names the person types, each kept as a person record's name"),
    "POST /api/setup/people-paste/preview": _local("the same list, read to show what would be added; nothing is kept"),
    "POST /api/watch/sources": _local(_SETTING),
    "POST /api/watch/sources/{source_id}": _local(_SETTING),
}
