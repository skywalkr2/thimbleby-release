"""The words learned from messages, kept to those that earn their place (design 6.22). Plain functions, no AI, and only
for an entry that came from messages alone (`term_names.learned_alone`) and that the person never touched: their own
words, one they kept, corrected or brought back with Undo, and a weekly slot stay as they are.

- `tidy`, once per workspace: what an earlier version learned is held to what a message may teach now. A word everybody
  knows is taken out, a meaning that tells of something that happened says only what the thing is, and a name and its
  initials are one entry.
- `unused`, at most once a day: an entry that no run used and whose word no later message said for
  `dispatch.knowledge.unused_days` is taken out. Whether a message said it is noted as each one is saved (`met`), so
  nothing is read again for it. Since nothing can come in while the app is off, a long break starts the count again.

Each is one change with its line in Handled for you and Undo. An entry taken out may be learned again."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from engine import common_words, knowledge, knowledge_use, learning_effects, plain_wording, proposals, term_names
from engine.scan_limits import SCAN_MAX_CHARS, scanned
from engine.sides import word
from engine.storage import words_met

VIA = "words"
#: A break in the daily look longer than this starts the count again.
_BREAK = timedelta(days=14)


def _in_use(view: Any) -> list[Any]:
    """The entries in use that came from messages alone, whether or not the person touched them since."""
    return [
        s
        for s in view.shared_valued("glossary_entry", "status", ("active",))
        if s.data.get("status") == "active" and term_names.learned_alone(s.data)
    ]


def _touched(view: Any, stored: Any) -> bool:
    return any(row["actor"] == "pm" for row in view.ledger(kind=stored.kind, record_id=stored.id))


def _when(stamp: Any) -> datetime:
    at = stamp if isinstance(stamp, datetime) else datetime.fromisoformat(str(stamp))
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def _edit(stored: Any, fields: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "op": "record.edit",
        "record": {"kind": stored.kind, "id": stored.id},
        "fields": dict(fields),
        "read_version": stored.version,
    }


def met(tx: Any, text: str, at: datetime, cfg: Any = None) -> None:
    """Note which learned words something that just came in says, by either of their names."""
    waiting = _in_use(tx)
    if not waiting:
        return
    noted = words_met.met(tx)
    said = scanned(text, cfg.dispatch.scan_max_chars if cfg is not None else SCAN_MAX_CHARS)
    low = said.lower()
    words_met.keep(
        tx,
        [
            s.id
            for s in waiting
            if s.id not in noted
            and any(name.strip().lower() in low for name in term_names.names_of(s.data))
            and term_names.used_in(s.data, said)
        ],
        at,
    )


def tidy(store: Any, cfg: Any, now: datetime | None = None) -> str | None:
    """Hold what was learned before to what a message may teach now, once per workspace, and start noting which words
    come up. Returns the change's id, or None when it was done before or there was nothing to change."""
    from engine.applier import apply_as_engine

    now = now or datetime.now(UTC)
    view = store.read()
    if words_met.SINCE in words_met.met(view):
        return None
    reads = {"assistant": cfg.workspace.assistant_name, "postal": knowledge.postal_patterns(cfg)}
    fields: dict[str, dict[str, Any]] = {}
    known = shorter = joined = 0
    left = [s for s in _in_use(view) if not _touched(view, s)]
    kept = []
    for stored in left:
        data = stored.data
        if common_words.teaches_nothing(view, cfg, data):
            fields[stored.id] = {"status": "retired"}
            known += 1
            continue
        said = str(data["meaning"])
        if data.get("confidence") != "unknown" and plain_wording.without_what_happened(said) != " ".join(
            plain_wording.plain(said).split()
        ):
            part = learning_effects.what_it_is(data, **reads)
            if part is not None and part != said:
                fields[stored.id] = learning_effects.word_says(data["term"], part)
                shorter += 1
        kept.append((stored, {**data, **fields.get(stored.id, {})}))
    gone: set[str] = set()
    for short, data in kept:
        for long, names in kept:
            if (
                short.id != long.id
                and not {short.id, long.id} & gone
                and term_names.longer_first(names["term"], data["term"])
                and term_names.agree(names, data)
                and names.get("trust") == data.get("trust")
                and proposals.scopes_overlap(names.get("applies_to") or {}, data.get("applies_to") or {})
                and proposals.same_reach(view, cfg, names, data)
            ):
                says = term_names.with_initials(cfg, names, data["term"])
                fields.setdefault(long.id, {}).update(meaning=says["meaning"], text=says["text"])
                names.update(says)
                fields[short.id] = {"status": "retired"}
                gone.add(short.id)
                joined += 1
                break
    made = None
    if fields:
        parts = [
            word(cfg, f"learned.tidied.{key}").format(count=count)
            for key, count in (("known", known), ("shorter", shorter), ("joined", joined))
            if count
        ]
        ops = [_edit(s, fields[s.id]) for s in left if s.id in fields]
        summary = word(cfg, "learned.tidied").format(parts=", ".join(parts))
        made = apply_as_engine(store, cfg, ops, summary, via=VIA, topic=word(cfg, "learned.tidied_title"))
    with store.transaction() as tx:
        words_met.put(tx, words_met.SINCE, now)
        words_met.put(tx, words_met.LOOKED, now)
    return made


def unused(store: Any, cfg: Any, now: datetime | None = None) -> str | None:
    """Take out the learned words that never came up again. Returns the change's id, or None when there were none."""
    from engine.applier import apply_as_engine

    now = now or datetime.now(UTC)
    view = store.read()
    noted = words_met.met(view)
    since, looked = noted.get(words_met.SINCE), noted.get(words_met.LOOKED)
    if since is None or looked is None:
        return None  # nothing is noted yet (`tidy` starts it)
    if now - looked > _BREAK:
        since = now
    with store.transaction() as tx:
        words_met.put(tx, words_met.SINCE, since)
        words_met.put(tx, words_met.LOOKED, now)
    days = cfg.dispatch.knowledge.unused_days
    if days <= 0:
        return None
    before = now - timedelta(days=days)
    if since > before:
        return None
    waiting = [s for s in _in_use(view) if s.id not in noted and _when(s.data["kept_at"]) <= before]
    if not waiting:
        return None
    use = knowledge_use.use_of(view)
    out = [
        s
        for s in waiting
        if (s.id not in use or not use[s.id].used)
        and len(proposals.evidence_keys(view, s.data)) < 2
        and not _touched(view, s)
    ]
    if not out:
        return None
    summary = word(cfg, "learned.unused.one" if len(out) == 1 else "learned.unused.other").format(
        count=len(out), days=days, word=out[0].data["term"]
    )
    ops = [_edit(s, {"status": "retired"}) for s in out]
    return apply_as_engine(store, cfg, ops, summary, via=VIA, topic=word(cfg, "learned.unused_title"))
