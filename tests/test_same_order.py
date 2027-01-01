"""What the assistant knows reads as the person's own where they told it, and one order's facts stay together (design
6.19, 6.32): a fact from the person's own mail says "You said" and never their name, an order's later mails file their
facts on the side its first fact is on, and one message that says a thing twice makes one fact. Names and ids come from
the fixtures; the shop and the order are made up."""

from __future__ import annotations

import pytest

from engine import project_knows, same_order
from engine.applier import JUDGMENT_LINTS, Context, Inputs, apply_as_person, apply_changeset, check, undo
from engine.names import People
from engine.ops import CHANGESET
from engine.secrets_readable import Cover
from engine.sides import word
from engine.storage import WriteContext
from engine.storage.export import export_data
from tests import test_sides as shared
from tests.test_sides import _PM, BUSINESS_ID, NOW, PERSONAL_ID

base, env = shared.base, shared.env

ORDER = "48213977"
SHOP = "orders@bookshop.example.com"


def mail(subject: str, body: str, sender: str = SHOP) -> str:
    return f"From: Bookshop <{sender}>\nTo: me@example.com\nSubject: {subject}\n\n{body}"


def a_fact(text: str, project: str | None = None, quote: str | None = None, **more) -> dict:
    return {
        "op": "fact",
        "text": text,
        "evidence": {"quote": quote or text},
        **({"project": project} if project else {}),
        **more,
    }


def read(
    env,
    raw: str,
    ops: list[dict],
    *,
    by_you: bool = False,
    mail_kind: str | None = None,
    key: str = "m",
    source: str = "mail",
) -> str:
    """Apply what the assistant made of one message, as its run does. Returns the change's id."""
    _, cfg, store = env
    with store.transaction() as tx:
        made = tx.create(
            "source",
            {
                "received_at": NOW.isoformat(),
                "kind": "watched:mailbox",
                "title": raw.split("Subject: ")[1].split("\n")[0],
                "content_hash": "0" * 64,
                "trust": "untrusted",
                "watched": {
                    "source": source,
                    "key": f"<{key}@example.com>",
                    "change": "new",
                    "by_you": by_you,
                    "by_us": False,
                },
            },
            _PM,
        ).id
        fields = {"task": "notes", "origin": "input", "state": "done", "created_at": NOW.isoformat(), "source": made}
        request = tx.create("request", {**fields, **({"mail_kind": mail_kind} if mail_kind else {})}, _PM).id
    ctx = Context(store, cfg, People(store, cfg), tuple(store.plugins.ops), Inputs(request, made, raw, "", "untrusted"))
    changeset = CHANGESET.validate_python({"ops": ops}, context={"op_models": store.plugins.ops})
    return apply_changeset(changeset, [], ctx, run=None, now=NOW)


def facts(env, changeset: str) -> list:
    view = env[2].read()
    refs = [o["records"] for o in view.get("changeset", changeset).data["ops"]]
    assert all(refs), [o.get("reason") for o in view.get("changeset", changeset).data["ops"]]
    return [view.get("fact", r[0]["id"]) for r in refs]


# ---- what the person told ----


def test_a_fact_from_the_persons_own_message_is_theirs_and_is_said_back_to_them(env):
    _, cfg, store = env
    me = store.read().get("person", cfg.workspace.user.person).data["full_name"]
    first = me.split()[0]
    said = f"Robin, {first}'s daughter, plays the cello on Thursdays."
    (fact,) = facts(
        env, read(env, mail("About Robin", said, "me@example.com"), [a_fact(said, PERSONAL_ID)], by_you=True)
    )
    assert (fact.data["basis"], fact.data["said_by"]) == ("said", cfg.workspace.user.person)
    (row,) = [r for r in project_knows.knows(store.read(), PERSONAL_ID, cfg)["facts"] if r["id"] == fact.id]
    assert row["source"]["by_you"] is True and row["source"]["from_you"] is True
    assert row["text"] == "Robin, your daughter, plays the cello on Thursdays."
    assert row["source"]["origin"]  # the line links to their own message
    assert fact.data["text"] == said  # the record keeps its own words


@pytest.mark.parametrize(
    ("told", "back"),
    [
        ("Alex {first}'s birthday is on 4 May.", None),
        ("Meet next to St {first}'s Church.", None),
        ("Meet next to St. {first}'s Church.", None),
        ("The keys are with saint {first}'s office.", None),
        ("The date of {first}'s exam is 4 May.", "The date of your exam is 4 May."),
        ("{first}'s bike is blue.", "Your bike is blue."),
        ("The bell rang. {first}'s bike is blue.", "The bell rang. Your bike is blue."),
        ("On Monday {full}'s bike goes in.", "On Monday your bike goes in."),
    ],
)
def test_your_stands_for_the_persons_first_name_only_where_it_stands_alone(env, told, back):
    """ "Alex <first name>'s birthday" was read back as "Alex your birthday"."""
    from engine.facts import told_words

    _, cfg, store = env
    me = cfg.workspace.user.person
    full = store.read().get("person", me).data["full_name"]
    words = {"first": full.split()[0], "full": full}
    fact = {"text": told.format(**words), "basis": "said", "said_by": me}
    assert told_words(store.read(), cfg, fact, me) == (back or told).format(**words)


def test_a_fact_someone_else_said_is_never_the_persons(env):
    _, cfg, store = env
    text = "The bookshop is closed on Mondays."
    (fact,) = facts(env, read(env, mail("Hours", text), [a_fact(text, PERSONAL_ID)]))
    (row,) = [r for r in project_knows.knows(store.read(), PERSONAL_ID, cfg)["facts"] if r["id"] == fact.id]
    assert row["source"]["by_you"] is False and row["source"]["from_you"] is False


# ---- one order, one side ----

PLACED = f"Order {ORDER} was placed on October 2."
SHIPPED = "The atlas shipped on October 5."
REFUNDED = f"The bookshop refunded $12.40 for order {ORDER}."


def three_mails(env, second=BUSINESS_ID, third=BUSINESS_ID) -> list:
    one = read(env, mail(f"Your order {ORDER}", PLACED), [a_fact(PLACED, PERSONAL_ID)], key="a")
    two = read(env, mail(f"Order {ORDER} is on its way", SHIPPED), [a_fact(SHIPPED, second)], key="b")
    three = read(env, mail("Your refund", REFUNDED), [a_fact(REFUNDED, third)], key="c")
    return [facts(env, cs)[0] for cs in (one, two, three)]


def test_three_mails_about_one_order_file_all_their_facts_on_the_first_ones_side(env):
    assert [f.data["project"] for f in three_mails(env)] == [PERSONAL_ID] * 3
    # Another order is another thing: it goes where it was put.
    other = "Order 77120455 was placed for the office."
    (fact,) = facts(env, read(env, mail("Your order 77120455", other), [a_fact(other, BUSINESS_ID)], key="d"))
    assert fact.data["project"] == BUSINESS_ID


def test_an_order_the_person_moved_takes_its_later_facts_along(env):
    _, cfg, store = env
    first, *_ = three_mails(env)
    edit = {"op": "record.edit", "record": {"kind": "fact", "id": first.id}, "fields": {"project": BUSINESS_ID}}
    apply_as_person(store, cfg, [{**edit, "read_version": first.version}], "Moved")
    text = f"Order {ORDER} arrived."
    (fact,) = facts(env, read(env, mail("Delivered", text), [a_fact(text, PERSONAL_ID)], key="e"))
    assert fact.data["project"] == BUSINESS_ID


def test_one_order_mails_facts_stay_together_with_no_number_in_reach(env):
    body = "Your atlas shipped. The invoice total is $31.00."
    made = facts(
        env,
        read(
            env,
            mail("Good news", body),
            [a_fact("Your atlas shipped.", PERSONAL_ID), a_fact("The invoice total is $31.00.", BUSINESS_ID)],
            mail_kind="order",
        ),
    )
    assert [f.data["project"] for f in made] == [PERSONAL_ID, PERSONAL_ID]


def test_a_fact_never_moves_to_a_side_its_source_does_not_serve(env):
    _, cfg, store = env
    facts(env, read(env, mail(f"Your order {ORDER}", PLACED), [a_fact(PLACED, BUSINESS_ID)], key="a"))
    (watch,) = [w for w in cfg.watch.sources if w.sides == [PERSONAL_ID]][:1]
    text = f"Order {ORDER} arrived."
    (fact,) = facts(env, read(env, mail("Delivered", text), [a_fact(text, PERSONAL_ID)], key="f", source=watch.id))
    assert fact.data["project"] == PERSONAL_ID


def test_a_mail_that_lists_many_orders_is_about_none_of_them(env):
    _, cfg, store = env
    body = "Order 11111111, order 22222222 and order 33333333 were sent."
    assert same_order.numbers_of("The atlas was sent.", None, mail("Your orders", body), cfg, store.read()) == []


# ---- one message, one fact ----


@pytest.mark.parametrize(
    ("one", "two", "kept"),
    [
        (REFUNDED, f"Order {ORDER} was refunded $12.40 by the bookshop.", 0),
        (f"Order {ORDER} was refunded.", f"Order {ORDER} was cancelled and refunded $12.40.", 1),
    ],
)
def test_one_mails_two_near_identical_facts_are_one_and_the_fuller_one_is_shown(env, one, two, kept):
    _, cfg, store = env
    changeset = read(env, mail("Your refund", f"{one} {two}"), [a_fact(one, PERSONAL_ID), a_fact(two, PERSONAL_ID)])
    shown = [r["text"] for r in project_knows.knows(store.read(), PERSONAL_ID, cfg)["facts"] if ORDER in r["text"]]
    assert shown == [[one, two][kept]]
    undo(store, changeset, None)
    assert not [r for r in project_knows.knows(store.read(), PERSONAL_ID, cfg)["facts"] if ORDER in r["text"]]


@pytest.mark.parametrize(
    "two",
    [
        f"The bookshop refunded $21.40 for order {ORDER}.",
        f"The bookshop received $12.40 for order {ORDER}.",
        f"The bookshop has not refunded $12.40 for order {ORDER}.",
    ],
)
def test_two_facts_that_say_different_things_are_both_kept(env, two):
    _, cfg, store = env
    read(env, mail("Your refund", f"{REFUNDED} {two}"), [a_fact(REFUNDED, PERSONAL_ID), a_fact(two, PERSONAL_ID)])
    shown = [r["text"] for r in project_knows.knows(store.read(), PERSONAL_ID, cfg)["facts"] if ORDER in r["text"]]
    assert sorted(shown) == sorted([REFUNDED, two])


@pytest.mark.parametrize(
    ("body", "text", "values"),
    [
        ("Your password is KQ7731XZ", "Your password is KQ7731XZ", ["KQ7731XZ"]),
        ("Recovery codes:\nK7QX2MPL\nABCDWXYZ\nM4NP7RST", "The recovery codes came", ["K7QX2MPL", "M4NP7RST"]),
    ],
)
def test_no_field_of_a_fact_keeps_the_password_or_code_its_message_holds(env, body, text, values):
    """Its words leave the value out, and so do the order numbers worked out from the message, which nobody sees."""
    quote = body.split("\n")[0]
    read(env, mail("Your account", body), [a_fact(text, quote=quote)])
    (fact,) = env[2].read().list("fact")
    for value in values:
        assert value not in str(fact.data), fact.data
    read(
        env,
        mail("Order QX7731KZ", "Your order QX7731KZ is on its way"),
        [a_fact("Your order QX7731KZ is on its way")],
        key="n",
    )
    assert [f.data["numbers"] for f in env[2].read().list("fact") if f.id != fact.id] == [["QX7731KZ"]]


@pytest.mark.parametrize(
    ("subject", "body"),
    [
        ("QX7K2P is your Acme code", "Your Acme code is QX7K2P. It expires in 10 minutes."),
        ("[QX7K2P] Acme verification", "Your sign-in code is QX7K2P."),
        ("KQ7731XZ", "Your password is KQ7731XZ"),
        ("Confirmation code 48213977", "Use the code 48213977 to sign in. It expires in 10 minutes."),
    ],
)
def test_a_code_the_subject_repeats_is_in_no_field_either(env, subject, body):
    """Nothing beside it in the subject says that it is a code: only the message does."""
    read(env, mail(subject, body), [a_fact("Acme sent a code to sign in with", quote=body.split(". ")[0])])
    (fact,) = env[2].read().list("fact")
    assert subject.split()[0].strip("[]") not in str(fact.data) and not fact.data.get("numbers"), fact.data


def test_the_export_leaves_out_the_number_a_fact_kept_before(env, tmp_path):
    _, cfg, store = env
    kept = {"text": f"Your password is {word(cfg, 'secrets.in_message')}", "numbers": ["KQ7731XZ"]}
    with store.transaction() as tx:
        made = tx.create("fact", {**kept, "numbers": []}, _PM)
        tx.update("fact", made.id, {"numbers": ["KQ7731XZ"]}, _PM, read_version=made.version)
    export_data(store, tmp_path / "out")
    held = [
        p.name for p in (tmp_path / "out").rglob("*") if p.is_file() and "KQ7731XZ" in p.read_text(encoding="utf-8")
    ]
    assert held == []


def test_the_readable_files_leave_out_the_number_a_fact_kept_before(env):
    cover = Cover(env[1])
    kept = {"text": f"Your password is {word(env[1], 'secrets.in_message')}", "numbers": ["KQ7731XZ"]}
    assert cover.value(kept) == {**kept, "numbers": []}
    assert cover.value({"text": "The order is late", "numbers": ["QX7731KZ"]})["numbers"] == ["QX7731KZ"]


# ---- one fact, wherever it was said again ----

OUT = "The atlas came out on December 1 as a hardback."
OUT_AGAIN = "The atlas came out on December 1."


def findings(env, op: dict) -> list:
    _, cfg, store = env
    ctx = Context(
        store, cfg, People(store, cfg), tuple(store.plugins.ops), Inputs(None, None, op["text"], "", "untrusted")
    )
    changeset = CHANGESET.validate_python({"ops": [op]}, context={"op_models": store.plugins.ops})
    return [p for p in check(changeset, ctx) if p.check == "fact-repeated"]


def test_a_fact_another_message_says_again_is_put_to_the_assistant_once_with_the_one_on_file(env):
    (fact,) = facts(env, read(env, mail("Out now", OUT), [a_fact(OUT, PERSONAL_ID)], key="a"))
    (one,) = findings(env, a_fact(OUT_AGAIN, PERSONAL_ID))
    assert one.severity == "return" and fact.id in one.message and OUT in one.message
    assert "fact-repeated" in JUDGMENT_LINTS


@pytest.mark.parametrize(
    "other",
    [
        "The atlas did not come out on December 1 as a hardback.",
        "The bookshop is closed on Mondays.",
    ],
)
def test_a_fact_that_turns_it_around_or_is_about_something_else_is_not_taken_for_a_repeat(env, other):
    facts(env, read(env, mail("Out now", OUT), [a_fact(OUT, PERSONAL_ID)], key="a"))
    assert findings(env, a_fact(other, PERSONAL_ID)) == []


def test_a_fact_said_again_is_kept_once_with_one_more_source_until_undone(env):
    _, cfg, store = env
    (fact,) = facts(env, read(env, mail("Out now", OUT), [a_fact(OUT, PERSONAL_ID)], key="a"))
    again = read(env, mail("In the shops", OUT_AGAIN), [a_fact(OUT_AGAIN, PERSONAL_ID, repeats=fact.id)], key="b")
    (kept,) = facts(env, again)
    assert (kept.id, kept.data["text"]) == (fact.id, OUT)
    (more,) = kept.data["more_evidence"]
    assert more["quote"] == OUT_AGAIN and more["source"] != fact.data["source"]
    assert [r["id"] for r in project_knows.knows(store.read(), PERSONAL_ID, cfg)["facts"] if "atlas" in r["text"]] == [
        fact.id
    ]
    undo(store, again, None)
    assert store.read().get("fact", fact.id).data["more_evidence"] == []


def test_undo_of_either_message_leaves_what_the_other_says_and_of_both_nothing(env):
    """S-3274"""
    _, cfg, store = env
    first = read(env, mail("Out now", OUT), [a_fact(OUT, PERSONAL_ID)], key="a")
    (fact,) = facts(env, first)
    again = read(env, mail("In the shops", OUT_AGAIN), [a_fact(OUT_AGAIN, PERSONAL_ID, repeats=fact.id)], key="b")
    (other,) = store.read().get("fact", fact.id).data["more_evidence"]
    assert undo(store, first, None).skipped == []
    kept = store.read().get("fact", fact.id).data
    assert (kept["evidence"]["quote"], kept["source"], kept["more_evidence"]) == (OUT_AGAIN, other["source"], [])
    assert undo(store, again, None).skipped == [] and store.read().get("fact", fact.id) is None


def test_a_fact_the_person_reworded_stays_when_the_messages_that_said_it_are_undone(env):
    _, cfg, store = env
    first = read(env, mail("Out now", OUT), [a_fact(OUT, PERSONAL_ID)], key="a")
    (fact,) = facts(env, first)
    again = read(env, mail("In the shops", OUT_AGAIN), [a_fact(OUT_AGAIN, PERSONAL_ID, repeats=fact.id)], key="b")
    mine = "The atlas came out on December 1, in hardback only."
    version = store.read().get("fact", fact.id).version
    change = {"op": "record.edit", "record": {"kind": "fact", "id": fact.id}, "fields": {"text": mine}}
    apply_as_person(store, cfg, [{**change, "read_version": version}], "Reworded")
    undo(store, first, None)
    undo(store, again, None)
    assert store.read().get("fact", fact.id).data["text"] == mine


def test_what_the_person_says_themselves_takes_the_place_of_the_same_from_somebody_else(env):
    _, cfg, store = env
    (fact,) = facts(env, read(env, mail("Out now", OUT), [a_fact(OUT, PERSONAL_ID)], key="a"))
    apply_as_person(store, cfg, [a_fact(OUT_AGAIN, PERSONAL_ID, repeats=fact.id)], "Said it", note=OUT_AGAIN)
    (shown,) = [f for f in store.read().find("fact", {"project": PERSONAL_ID}) if f.data["supersedes"] == fact.id]
    assert (shown.data["text"], shown.data["basis"]) == (OUT_AGAIN, "person")


def test_a_repeat_names_only_a_fact_of_the_same_project(env):
    """S-3274"""
    _, _, store = env
    with store.transaction() as tx:
        w = WriteContext(actor="engine", trust="trusted", op="test")
        one, other = (
            tx.create("project", {"name": name, "parent": PERSONAL_ID}, w).id for name in ("The atlas", "The garden")
        )
    (fact,) = facts(env, read(env, mail("Out now", OUT), [a_fact(OUT, one)], key="a"))
    read(env, mail("In the shops", OUT_AGAIN), [a_fact(OUT_AGAIN, other, repeats=fact.id)], key="b")
    assert not store.read().get("fact", fact.id).data["more_evidence"]


def test_a_repeat_never_keeps_words_with_another_sides_fact_or_a_fact_that_is_not_there(env):
    (fact,) = facts(env, read(env, mail("Out now", OUT), [a_fact(OUT, PERSONAL_ID)], key="a"))
    _, cfg, store = env
    for named in (fact.id, "FACT-999999"):
        changeset = read(
            env, mail("Shops", OUT_AGAIN), [a_fact(OUT_AGAIN, BUSINESS_ID, repeats=named)], key=f"x{named}"
        )
        (op,) = store.read().get("changeset", changeset).data["ops"]
        assert not op["records"], op
    assert not store.read().get("fact", fact.id).data["more_evidence"]


def test_looking_only_where_a_rare_word_is_shared_misses_no_likely_pair():
    """Held against every pair compared one by one, over made-up words with longer forms of them."""
    import random

    rng = random.Random(7)
    words = ["".join(rng.choices("abcde", k=5)) for _ in range(18)]
    words += [w + "ed" for w in words[:6]] + ["tea", "ink", "oar"]
    turns = [frozenset(), frozenset(), frozenset({"not"})]
    said = {f"F{n}": (frozenset(rng.sample(words, rng.randint(1, 7))), rng.choice(turns)) for n in range(300)}
    keys = list(said)
    each = {(a, b) for i, a in enumerate(keys) for b in keys[i + 1 :] if same_order.alike(said[a], said[b])}
    assert each and same_order.alike_pairs(said) == each


@pytest.mark.parametrize(
    "newer",
    ["The atlas came out on December 8 as a hardback.", "The atlas came out on December 1, 312 pages."],
)
def test_a_fact_with_another_day_or_number_is_never_kept_as_a_repeat(env, newer):
    """S-3273: a wrong "the same" would quietly keep the old day."""
    _, _, store = env
    (fact,) = facts(env, read(env, mail("Out now", OUT), [a_fact(OUT, PERSONAL_ID)], key="a"))
    changeset = read(env, mail("Shops", newer), [a_fact(newer, PERSONAL_ID, repeats=fact.id)], key="b")
    (op,) = store.read().get("changeset", changeset).data["ops"]
    assert not op["records"] and "in supersedes" in op["reason"], op
    assert not store.read().get("fact", fact.id).data["more_evidence"]


def test_a_fact_that_holds_a_marked_code_is_never_shown_to_the_run_of_another_mail(env):
    """S-3273: the line that points at a likely repeat carries the older fact's words."""
    _, _, store = env
    (fact,) = facts(env, read(env, mail("Out now", OUT), [a_fact(OUT, PERSONAL_ID)], key="a"))
    assert findings(env, a_fact(OUT_AGAIN, PERSONAL_ID))
    with store.transaction() as tx:
        tx.create("kept_secret", {"name": "Door", "value": "plum-harbor", "stands_in": fact.id}, _PM)
    assert findings(env, a_fact(OUT_AGAIN, PERSONAL_ID)) == []
