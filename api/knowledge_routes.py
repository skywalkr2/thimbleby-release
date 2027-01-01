"""API routes for what the assistant learned (design 6.22): the entries, and the person's own acts on them. What was
learned is in use at once; "That's wrong" takes it out, Stop using retires it and Use again brings it back. Each acts at
once, with Undo through the change it makes, and records a signal (6.20)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any, Literal

from fastapi import APIRouter, HTTPException

from api.schemas import (
    Applied,
    CatchUpStarted,
    CorrectionAsk,
    CorrectionTold,
    KnowledgeGuesses,
    KnowledgeNarrow,
    KnowledgeRight,
    KnowledgeRightAnswer,
    KnowledgeTermAdd,
    KnowledgeView,
    LearnedLine,
    LearnedTodayView,
    LearnedView,
    Ok,
    PeopleOffersView,
    PersonHoldRef,
    PersonOfferView,
    ReadVersion,
    RecordRef,
    RuleReviewPutOff,
    RuleReviewRule,
    RuleReviewView,
    RuleView,
)
from api.scoped import read_scoped
from engine import (
    catch_up,
    change_account,
    correction_told,
    knowledge,
    knowledge_use,
    learn,
    people_to_add,
    person_look,
    plain_wording,
    proposals,
    right_instead,
    sides,
    to_you,
)
from engine import learned as card_learning
from engine.applier import apply_as_person
from engine.config import Config
from engine.contacts import all_values
from engine.dispatcher import SAY_WHO_FIRST, shown_waiting, signal
from engine.id_words import title_of
from engine.names import People
from engine.origin import origins, whose_words
from engine.records import Rule, Scope
from engine.route_words import refusal_words, said
from engine.rule_review import due, review, take_back_not_now
from engine.storage import Store, StoreError
from engine.storage.store import CONFLICT_WORDS
from engine.today import local_day, zone
from engine.worker import Events, Worker

Kind = Literal["lesson", "glossary_entry", "routing_entry", "style_note"]
Status = Literal["proposed", "active", "discarded", "expired", "retired"]


def _use(uses: dict[str, knowledge_use.Use], entry_id: str) -> dict[str, Any]:
    found = uses.get(entry_id, knowledge_use.Use())
    return {"used": found.used, "given": found.given, "last_used": found.last_used}


def _view(
    view: Any, cfg: Config, stored: Any, origin: dict[str, Any] | None, uses: dict[str, knowledge_use.Use]
) -> KnowledgeView:
    data = dict(stored.data)
    side = knowledge.default_reach(view, cfg, stored)
    shown = KnowledgeView.model_fields
    own = {name: data.get(name) for names in knowledge.OWN_FIELDS.values() for name in names if name in shown}
    source_id = (data.get("evidence") or {}).get("source")
    cited = view.get("source", source_id) if source_id else None
    # What the person wrote keeps their own words; what the assistant learned is said to them.
    to_them = str if data["origin"] == "person" else to_you.speaker(view, cfg)
    return KnowledgeView(
        id=stored.id,
        kind=stored.kind,
        version=stored.version,
        text=to_them(data["text"]),
        status=data["status"],
        learned_from=data["origin"],
        pack=data.get("pack"),
        trust=data["trust"],
        words=whose_words(cited.data if cited is not None else None),
        learned_at=data["learned_at"],
        kept_by=data.get("kept_by"),
        kept_at=data.get("kept_at"),
        discard_reason=data.get("discard_reason"),
        applies_to=data["applies_to"],
        evidence=data.get("evidence"),
        quotes_you=learn.quotes_the_person(view, data),
        origin=origin,
        activated=data.get("activated"),
        messages=proposals.corroboration(view, data, cfg),
        reach_side=side,
        reach_side_name=sides.side_name_of(view, cfg, side),
        handling=_handling(view, stored),
        **_whose(view, data.get("mail")),
        **_use(uses, stored.id),
        **{
            name: value
            for name, value in own.items()
            if name in knowledge.OWN_FIELDS[stored.kind] and (value is not None or name == "negative")
        },
    )


def _handling(view: Any, stored: Any) -> bool:
    """Whether a lesson says what to do with things (which mail is work, what to make of it) rather than what is so."""
    if stored.kind != "lesson":
        return False
    if stored.data.get("mail") or plain_wording.says_what_to_do(stored.data["text"]):
        return True
    signal = view.get("signal", stored.data["signal"]) if stored.data.get("signal") else None
    return signal is not None and learn.says_work(view, signal.data) is not None


def _whose(view: Any, mail: dict[str, Any] | None) -> dict[str, Any]:
    """Whose mail an entry is only for: the sender by the name on file, else by their address."""
    sender = (mail or {}).get("sender")
    if not sender:
        return {"only_conversation": True} if mail else {}
    named = (
        p for p in view.list("person") if sender in {str(a).lower() for a in all_values(p.data.get("how_to_reach"))}
    )
    person = next(named, None)
    return {"only_mail_from": person.data["full_name"] if person is not None else sender}


def _told(store: Store, cfg: Config, corrections: list[correction_told.Told]) -> list[CorrectionTold]:
    """What came of each correction, its steps as the history of changes names them."""
    from api.routes import _op_view  # the routes of the changes, which name every step one way

    view = store.read()
    people, projects = People(store, cfg), sides.project_names(view, cfg)
    to_them = to_you.speaker(view, cfg)
    return [
        CorrectionTold(
            id=c.id,
            about=RecordRef(kind=c.about[0], id=c.about[1]),
            said=c.said,
            pasted=c.pasted,
            at=c.at,
            request=c.request.id,
            state=c.state,
            waiting=shown_waiting(c.request.data, cfg) if c.waiting else None,
            why=change_account.account(cfg, c.changeset.data, to_them) or None
            if c.state == correction_told.NOTHING and c.changeset is not None
            else None,
            changeset=c.changeset.id if c.changeset is not None else None,
            ops=[
                _op_view(o, store, people, projects, cfg, request=c.request.id)
                for o in correction_told.steps(c.changeset)
            ],
            asks=[CorrectionAsk(id=q.id, title=str(q.data["title"])) for q in c.asks],
        )
        for c in corrections
    ]


def _rule(stored: Any, origin: dict[str, Any] | None, uses: dict[str, knowledge_use.Use]) -> RuleView:
    data = dict(stored.data)
    return RuleView(
        id=stored.id,
        version=stored.version,
        name=data["name"],
        text=data.get("text") or "",
        status=data["status"],
        learned_from=data["origin"],
        trust=data.get("trust", "trusted"),
        learned_at=data.get("learned_at"),
        kept_by=data.get("kept_by"),
        kept_at=data.get("kept_at"),
        discard_reason=data.get("discard_reason"),
        applies_to=Scope.model_validate(data.get("applies_to") or {}),
        constrains=list(data.get("constrains") or []),
        enforced=bool(data.get("check")),
        evidence=data.get("evidence"),
        origin=origin,
        **_use(uses, stored.id),
    )


def build_knowledge_router(cfg: Config, store: Store, events: Events, worker: Worker) -> APIRouter:
    r = APIRouter(prefix="/api", route_class=read_scoped(store))

    def entry(entry_id: str, read_version: int, *, rules: bool = True) -> Any:
        kind = knowledge.kind_of(entry_id) or ("rule" if rules and entry_id.startswith(f"{Rule.prefix}-") else None)
        found = store.read().get(kind, entry_id) if kind else None
        if found is None:
            raise HTTPException(status_code=404, detail=said("routes.entryid_doesnt_exist", entry_id=entry_id))
        if found.version != read_version:
            raise HTTPException(status_code=409, detail=CONFLICT_WORDS)
        return found

    def act(
        found: Any,
        op: dict[str, Any],
        summary: str,
        kind: str,
        first: list[dict[str, Any]] | None = None,
        *,
        wrong: bool = False,
    ) -> Applied:
        """One change with one Undo: what has to go `first`, then the op itself. The correction "That's wrong"
        (`wrong`) names the change, so its Undo takes back what the person said is right instead too."""
        try:
            changeset = apply_as_person(store, cfg, [*(first or []), op], summary)
        except (StoreError, ValueError) as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        signal(store, kind, [found.id], changeset=changeset if wrong else None)
        events.wrote()
        return Applied(changeset=changeset)

    def named_of(found: Any) -> str:
        """An entry by its own words (a term, else the start of its text, at most six words)."""
        words = " ".join(str(title_of(found.data) or "").split()).split(" ")
        return " ".join(words[:6]) + ("…" if len(words) > 6 else "") if words != [""] else ""

    def titled(what: Literal["wrong", "stopped", "used_again"], found: Any) -> str:
        """What the person did with an entry, as its row in What changed says it, naming the entry when it has a
        name."""
        name = named_of(found)
        if what == "wrong":
            return said("routes.wrong_named", name=name) if name else said("routes.wrong_unnamed")
        if what == "stopped":
            return said("routes.stopped_named", name=name) if name else said("routes.stopped_unnamed")
        return said("routes.used_again_named", name=name) if name else said("routes.used_again_unnamed")

    def edit(found: Any, fields: dict[str, Any]) -> dict[str, Any]:
        return {
            "op": "record.edit",
            "record": {"kind": found.kind, "id": found.id},
            "fields": fields,
            "read_version": found.version,
        }

    @r.get("/knowledge")
    def entries(kind: Kind | None = None, status: Status | None = None) -> list[KnowledgeView]:
        """What the assistant learned, newest first, with where each piece came from; filter by kind and by status."""
        view = store.read()
        found = []
        for name in [kind] if kind else knowledge.KINDS:
            records = view.list(name)
            links = origins(view, name, [s.id for s in records])
            found += [(s, links.get(s.id)) for s in records if status is None or s.data["status"] == status]
        found.sort(key=lambda pair: (pair[0].data["learned_at"], pair[0].id), reverse=True)
        uses = knowledge_use.use_of(view) if found else {}
        return [_view(view, cfg, stored, link, uses) for stored, link in found]

    @r.get("/knowledge/rules")
    def rules(status: Status | None = None) -> list[RuleView]:
        """The standing rules, newest first, each with where it came from, what it applies to and constrains, and how
        much the runs used it; filter by status."""
        view = store.read()
        found = [s for s in view.list("rule") if status is None or s.data["status"] == status]
        # What the runs show of a rule's use is counted over every run, so it is read only when there is a rule to show.
        uses = knowledge_use.use_of(view) if found else {}
        found.sort(key=lambda s: (str(s.data.get("learned_at") or ""), s.id), reverse=True)
        links = origins(view, "rule", [s.id for s in found])
        return [_rule(stored, links.get(stored.id), uses) for stored in found]

    @r.post("/knowledge/terms")
    def add_term(body: KnowledgeTermAdd) -> Applied:
        """Add a word of the person's own with its meaning: an active glossary entry in their words, with Undo."""
        term = " ".join(body.term.split())
        meaning = " ".join(body.meaning.split())
        if not term or not meaning:
            raise HTTPException(status_code=422, detail=said("routes.a_word_needs_its_meaning"))
        op = {
            "op": "glossary.add",
            "text": f"{term}: {meaning}",
            "term": term,
            "meaning": meaning,
            "confidence": "confirmed",
        }
        try:
            changeset = apply_as_person(store, cfg, [op], "Added a word to the glossary")
        except (StoreError, ValueError) as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.wrote()
        return Applied(changeset=changeset)

    @r.get("/knowledge/{entry_id}/guesses")
    def guesses(entry_id: str) -> KnowledgeGuesses:
        """How many open to-dos still carry a guess this entry made, for "Take back its guesses"."""
        with store.read_scope():
            return KnowledgeGuesses(entry=entry_id, count=len(knowledge.guessed_by(store.read(), entry_id)))

    @r.post("/knowledge/{entry_id}/take-back-guesses")
    def take_back_guesses(entry_id: str) -> Applied:
        """Take back every guess the entry made at once: each open to-do it marked gets the owners it would have had
        and loses the mark, as one change with one Undo. It teaches nothing new."""
        with store.read_scope():
            marked = knowledge.guessed_by(store.read(), entry_id)
        if not marked:
            raise HTTPException(status_code=409, detail=said("routes.there_are_no_guesses_of_this_entry"))
        ops = [{"op": "action.owners", "id": a.id, "owners": a.data["by_kind"]["owners_before"]} for a in marked]
        try:
            done = apply_as_person(
                store, cfg, ops, "Took back what was guessed", all_or_nothing=True, corrections=False
            )
        except (StoreError, ValueError) as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        events.wrote()
        return Applied(changeset=done)

    @r.post("/knowledge/{entry_id}/reuse")
    def reuse(entry_id: str, body: ReadVersion) -> Applied:
        """Bring a retired, set-aside or never-used entry or standing rule back into use, as the person's own.
        Undo puts it back as it was."""
        found = entry(entry_id, body.read_version, rules=True)
        person = cfg.workspace.user.person
        if person is None:
            raise HTTPException(status_code=409, detail=SAY_WHO_FIRST)
        try:
            fields = knowledge.reuse_fields(found, person, store.clock())
        except StoreError as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        # One word has one meaning: what is in use for it makes way for the one the person chose.
        other = proposals.duplicate_of(store.read(), found.kind, found.data, own_id=found.id, cfg=cfg)
        first = (
            [{"op": "knowledge.retire", "id": other.id}]
            if found.kind == "glossary_entry" and other is not None and other.data["status"] == "active"
            else []
        )
        return act(found, edit(found, fields), titled("used_again", found), "kept", first)

    @r.post("/knowledge/{entry_id}/retire")
    def retire(entry_id: str, body: ReadVersion) -> Applied:
        """Retire an active entry or standing rule: it stops guiding runs and stays on record, with the same `retired`
        signal for both. Undo makes it active again."""
        found = entry(entry_id, body.read_version, rules=True)
        op = "rule.retire" if found.kind == "rule" else "knowledge.retire"
        return act(found, {"op": op, "id": found.id}, titled("stopped", found), "retired")

    def person_offers() -> list[PersonOfferView]:
        to_them = to_you.speaker(store.read(), cfg)
        return [
            PersonOfferView(
                id=row.id,
                version=row.version,
                name=row.name,
                address=row.address,
                why=to_them(row.why),
                relation=row.relation,
                sides=row.sides,
                count=row.count,
                offered=row.offer is not None,
                hold=PersonHoldRef(changeset=row.holds[0].changeset, op=row.holds[0].index) if row.holds else None,
                copies=len(row.holds),
                messages=row.messages,
                group=row.group,
                business=row.business,
            )
            for row in people_to_add.rows(store, cfg)
        ]

    @r.post("/knowledge/people/{offer_id}/keep")
    def keep_person(offer_id: str) -> Applied:
        """Keep someone the assistant offered: they are added to the people on file with the relation the offer gave and
        the sides of the accounts their mail came from, and the offer is settled, in one change that Undo takes back."""
        try:
            changeset = person_look.keep(store, cfg, offer_id)
        except (StoreError, ValueError) as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        # Messages that name the same person are answered with it: none is left waiting.
        people_to_add.settle_named(
            store,
            cfg,
            store.read().get("person_offer", offer_id).data["name"],
            made=people_to_add.person_made(store.read(), changeset),
            address=store.read().get("person_offer", offer_id).data["address"],
        )
        events.wrote()
        return Applied(changeset=changeset)

    @r.post("/knowledge/people/{offer_id}/not-this-one")
    def leave_person_out(offer_id: str) -> Applied:
        """ "Not this one": the offer is left out, never made again, and a signal records it; Undo puts it back."""
        offer = store.read().get("person_offer", offer_id)
        changeset = person_look.dismiss(store, cfg, offer_id)
        if changeset is None:
            raise HTTPException(status_code=409, detail=said("routes.that_offer_no_longer_stands"))
        people_to_add.settle_named(store, cfg, offer.data["name"], made=None, address=offer.data["address"])
        events.wrote()
        return Applied(changeset=changeset)

    @r.get("/knowledge/people")
    def people_offers() -> PeopleOffersView:
        """The people the assistant offers to add to the people on file."""
        return PeopleOffersView(people=person_offers())

    @r.get("/knowledge/learned-today")
    def learned_today() -> LearnedTodayView:
        """What the assistant learned on its own today: entries in use since today, from the person's typed words, a
        correction or something that came in, newest first, with what each means and how many messages said it."""
        view = store.read()
        today = local_day(worker.now(), zone(cfg))
        found = []
        for name in knowledge.KINDS:
            for s in view.list(name):
                kept = s.data.get("kept_at")
                if (
                    s.data["status"] == "active"
                    and s.data.get("activated")
                    and kept
                    and local_day(proposals.at_of(kept), zone(cfg)) == today
                ):
                    found.append(s)
        found.sort(key=lambda s: (str(s.data["kept_at"]), s.id), reverse=True)
        uses = knowledge_use.use_of(view) if found else {}
        out = []
        for s in found:
            links = origins(view, s.kind, [s.id])
            out.append(_view(view, cfg, s, links.get(s.id), uses))
        return LearnedTodayView(count=len(out), items=out)

    @r.post("/knowledge/{entry_id}/wrong")
    def wrong(entry_id: str, body: ReadVersion) -> Applied:
        """ "That's wrong" on something the assistant uses: it stops at once, is kept as set aside with that reason so a
        close suggestion is not made again, and a `discarded` signal records the correction. Undo makes it active
        again. A standing rule is retired the way Stop using does it."""
        found = entry(entry_id, body.read_version, rules=True)
        if found.data["status"] != "active":
            raise HTTPException(status_code=409, detail=said("routes.that_isnt_in_use"))
        if found.kind == "rule":
            return act(found, {"op": "rule.retire", "id": found.id}, titled("wrong", found), "retired", wrong=True)
        fields = {"status": "discarded", "discard_reason": right_instead.WRONG_REASON}
        return act(found, edit(found, fields), titled("wrong", found), "discarded", wrong=True)

    @r.post("/knowledge/{entry_id}/right")
    def right(entry_id: str, body: KnowledgeRight) -> KnowledgeRightAnswer:
        """What is right instead, after "That's wrong": the person's words are kept as theirs in the entry's place, for
        the sender, project or side they name, else for the entry's own. Words that would give power come back with why
        and where they would apply, and are used once sent again with `confirmed`. Undoing "That's wrong" takes them
        back too."""
        try:
            done = right_instead.say(store, cfg, entry_id, body.words, confirmed=body.confirmed)
        except (StoreError, ValueError) as err:
            raise HTTPException(status_code=409, detail=refusal_words(err)) from None
        view = store.read()
        made = view.get(knowledge.kind_of(done.entry) or "", done.entry) if done.entry else None
        if made is not None:
            events.wrote()
        return KnowledgeRightAnswer(
            changeset=done.changeset,
            entry=_view(view, cfg, made, None, {}) if made is not None else None,
            why=done.why,
            applies_to=Scope.model_validate(done.reach.applies_to),
            **_whose(view, done.reach.mail),
        )

    @r.get("/knowledge/learned")
    def learned_lines() -> LearnedView:
        """What came of each correction that has something to show, for the lines under the item it is about: what it
        changed, asks or waits for, and what the assistant is learning or has learned from it."""
        view = store.read()
        told = correction_told.corrections(store, cfg, worker.now())
        out: list[LearnedLine] = []
        for one in correction_told.beside(view, card_learning.lines(view), told):
            line, signal_data = one.line, view.get("signal", one.line.signal).data
            out.append(
                LearnedLine(
                    signal=line.signal,
                    kind=signal_data["kind"],
                    changeset=signal_data.get("changeset"),
                    refs=list(signal_data.get("refs") or []),
                    state=line.state,
                    waiting=line.waiting,
                    entry=_view(view, cfg, line.entry, None, {}) if line.entry is not None else None,
                    at=str(signal_data["at"]),
                    under=one.under,
                    earlier=one.earlier,
                    still_changed=one.changed,
                )
            )
        return LearnedView(lines=out, corrections=_told(store, cfg, told))

    @r.post("/knowledge/catch-up/go")
    def catch_up_go() -> CatchUpStarted:
        """The person's go for the learning runs held for the catch-up list: every one starts, and what each learns
        is in use as it finishes."""
        started = catch_up.grant_go(store)
        if started:
            worker.poke()
            events.wrote()
        return CatchUpStarted(started=started)

    @r.get("/knowledge/rules/review")
    def rule_review() -> RuleReviewView:
        """The standing rules to look over: active rules given to runs over the review window and never shown to apply,
        most present first, with the size of what every run is sent and how many rules the latest run had moved out of
        it. A rule a code check enforces is never in the list."""
        view = store.read()
        now = worker.now()
        settings = cfg.dispatch.knowledge
        found = review(view, settings, now)
        return RuleReviewView(
            days=found.days,
            flagged=[
                RuleReviewRule(
                    id=f.id,
                    version=f.version,
                    name=f.name,
                    text=f.text,
                    applies_to=Scope.model_validate(f.applies_to),
                    present=f.present,
                    applied=f.applied,
                )
                for f in found.flagged
            ],
            stable_chars=found.stable_chars,
            stable_budget=found.stable_budget,
            moved=found.moved,
            due=due(view, settings, now, found),
        )

    @r.post("/knowledge/rules/review/not-now")
    def rule_review_not_now() -> RuleReviewPutOff:
        """ "Not now" on the rules review line: the line leaves Today for `knowledge.rule_review_every_days`, as it does
        when the person keeps, narrows or retires a rule, so the person never has to decide something to make it go
        away. It records a `not_now` signal naming the rules flagged, and changes no rule."""
        now = worker.now()
        settings = cfg.dispatch.knowledge
        flagged = review(store.read(), settings, now).flagged
        made = signal(store, "not_now", [f.id for f in flagged], now=now)
        events.wrote()
        return RuleReviewPutOff(until=now + timedelta(days=settings.rule_review_every_days), signal=made)

    @r.post("/knowledge/rules/review/not-now/{signal_id}/undo")
    def rule_review_not_now_undo(signal_id: str) -> Ok:
        """Undo "Not now": the line is back on Today at once."""
        if not take_back_not_now(store, signal_id):
            raise HTTPException(status_code=404, detail=said("routes.there_is_no_not_now_to_take"))
        events.wrote()
        return Ok(ok=signal_id)

    @r.post("/knowledge/{entry_id}/narrow")
    def narrow(entry_id: str, body: KnowledgeNarrow) -> Applied:
        """Change what an active rule or entry applies to: some projects, or every side for one learned on one side. It
        is the person's own change of its scope, so Undo puts the old scope back."""
        found = entry(entry_id, body.read_version, rules=True)
        if found.data["status"] != "active":
            raise HTTPException(status_code=409, detail=said("routes.entryid_isnt_active", entry_id=entry_id))
        scope = body.applies_to.model_dump(mode="json", by_alias=True)
        fields: dict[str, Any] = {"applies_to": scope}
        if body.every_side is not None:
            fields["every_side"] = body.every_side
        return act(found, edit(found, fields), "Changed where what was learned applies", "narrowed")

    return r
