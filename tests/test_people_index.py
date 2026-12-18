"""The people index built once per read scope (S-1099): it answers name and address questions as the rebuild-per-call
code did, `mentions` is `in mentioned_in`, and nothing built for one request reaches another."""

import re
from itertools import product

import pytest

from engine.contacts import all_values
from engine.names import People, _parts, header_entries
from engine.storage import Store, WriteContext, frozen
from engine.workspace import init_workspace

_PM = WriteContext(actor="pm", trust="trusted", op="test")
_ID_WORDS = re.compile(r"[A-Z]+-\d+")

RECORDS = {
    "PER-1": {
        "full_name": "Ada Lovelace",
        "aliases": ["Countess Ada", "Ada L"],
        "how_to_reach": {"email": ["ada@example.com"]},
    },
    "PER-2": {
        "full_name": "Zoë Müller",
        "aliases": ["Zoe Mueller"],
        "how_to_reach": {"email": ["Zoe@Example.com", " zoe.m@example.org "]},
    },
    "PER-3": {"full_name": "Alan Brown", "aliases": ["Pat Lee"], "how_to_reach": {}},
    "PER-4": {"full_name": "Sam Smith", "aliases": ["Pat Lee"], "how_to_reach": {"phone": ["555-0100"]}},
    "PER-5": {"full_name": "İsmail Kaya", "aliases": ["ISMAIL"], "how_to_reach": {"email": ["ismail@example.net"]}},
    "PER-6": {"full_name": "Ada Lovelace-Smith", "aliases": [], "how_to_reach": {"email": ["als@example.com"]}},
    "PER-7": {"full_name": "李 小龍", "aliases": ["小龍"], "how_to_reach": {}},
    "PER-8": {"full_name": "Zoe Bell", "aliases": [], "first_name": "Bee"},
}
TEXTS = [
    "Thanks, Ada Lovelace, and zoë müller too.",
    "ada lovelace-smith will call; ADA LOVELACE did not.",
    "Ask Pat Lee about it.",
    "ismail kaya and İSMAIL KAYA were there; also ISMAIL.",
    "PER-3 and PER-99 and PER-7 were named.",
    "From: Zoe Mueller <zoe@example.com>\nTo: Alan Brown <alan@other.example.com>, ada@example.com\n\nBody.",
    "From: Alan Brown <alan@other.example.com>\n\nplain",
    "To: 李 小龍\nCc: sam@example.com\n\n小龍 said hello, 李 小龍x did not",
    "countess ada! (Ada L) Bee and Zoe Bell",
    "Nothing here",
    "",
]
ENTRIES = [
    "Ada Lovelace <ada@example.com>",
    "zoe@example.com",
    "Zoe Mueller <new@example.com>",
    "Alan Brown <alan@other.example.com>",
    "Alan Brown",
    "Pat Lee",
    "Sam Smith <sam@example.com>",
    "Sam Smith",
    "ZOE.M@EXAMPLE.ORG",
    "İsmail Kaya",
    "李 小龍",
    "Bee",
    "Zoe",
    "nobody@example.com",
]


def _old_match_entries(people: People, entries, lenient=False):
    """`match_entries` as it was written before the index: the address map rebuilt from every person on each call."""
    found: set[str] = set()
    addresses = {
        value.strip().lower(): pid
        for pid, data in people.records.items()
        for value in all_values(data.get("how_to_reach"))
        if "@" in value
    }
    for entry in entries:
        label, address = _parts(entry)
        if address.strip().lower() in addresses:
            found.add(addresses[address.strip().lower()])
            continue
        for written in (label, address):
            pids = people._named.get(" ".join(written.split()).lower(), set())
            if len(pids) != 1:
                continue
            (named,) = pids
            other = any("@" in v for v in all_values(people.records[named].get("how_to_reach")))
            if address.strip() and (not lenient or other):
                break
            if people._on_another_side(named):
                break
            found |= pids
            break
    return found


def _old_mentioned_in(people: People, text: str) -> frozenset[str]:
    found = set(_old_match_entries(people, header_entries(text)))
    found |= set(_ID_WORDS.findall(text)) & set(people.records)
    for name, pids in people._named.items():
        if len(pids) == 1 and re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.IGNORECASE):
            found |= pids
    return frozenset(found)


def _built(**kwargs) -> People:
    return People.from_records(RECORDS, "PER-1", self_words=["me", "myself"], **kwargs)


@pytest.mark.parametrize("lenient", [False, True])
@pytest.mark.parametrize("sided", [False, True])
def test_entries_match_the_people_the_rebuild_per_call_code_found(lenient, sided):
    people = _built()
    if sided:
        people.input_sides = frozenset({"PRJ-1"})
        people._sides_of_person = {
            pid: frozenset({"PRJ-1" if pid in ("PER-1", "PER-2") else "PRJ-2"}) for pid in RECORDS
        }
    for entry in ENTRIES:
        assert people.match_entries([entry], lenient) == _old_match_entries(people, [entry], lenient), entry
    assert people.match_entries(ENTRIES, lenient) == _old_match_entries(people, ENTRIES, lenient)


def test_a_text_mentions_the_people_the_rebuild_per_call_code_found():
    people = _built()
    for text in TEXTS:
        assert people.mentioned_in(text) == _old_mentioned_in(people, text), text


def test_mentions_is_a_person_being_in_mentioned_in():
    people = _built()
    names = [n for d in RECORDS.values() for n in (d["full_name"], *d["aliases"])]
    texts = [
        *TEXTS,
        *names,
        *(f"{a} met {b}" for a, b in product(names[:6], names[-6:])),
        *(f"{n}s and x{n}" for n in names),
    ]
    for text in texts:
        mentioned = people.mentioned_in(text)
        for person in [*RECORDS, "PER-404"]:
            assert people.mentions(text, person) == (person in mentioned), (text, person)


def test_mentions_after_a_person_is_added_is_still_mentioned_in():
    people = _built()
    people.add(
        "PER-9",
        {"full_name": "Grace Hopper", "aliases": ["Amazing Grace"], "how_to_reach": {"email": ["g@example.com"]}},
    )
    for text in [*TEXTS, "grace hopper and amazing grace", "From: g@example.com\n\nx"]:
        for person in people.records:
            assert people.mentions(text, person) == (person in people.mentioned_in(text)), (text, person)
        assert people.mentioned_in(text) == _old_mentioned_in(people, text)
    assert people.match_entries(["Grace Hopper <g@example.com>"]) == {"PER-9"}


def test_a_name_beside_an_address_nobody_has_matches_only_when_lenient():
    people = _built()
    entry = "Alan Brown <alan@other.example.com>"
    assert people.match_entries([entry]) == set()
    assert people.match_entries([entry], lenient=True) == {"PER-3"}
    assert people.match_entries(["Pat Lee"]) == set()  # two people share the name
    assert people.match_entries(["ZOE@example.COM"]) == {"PER-2"}
    assert people.match_entries(["Zoë Müller"]) == {"PER-2"} and people.match_entries(["Zoe Mueller"]) == {"PER-2"}


def test_resolving_a_name_is_as_it_was():
    people = _built()
    assert people.resolve("zoë müller").person == "PER-2"
    assert people.resolve("Zoe Bell").person == "PER-8"
    assert people.resolve("Zoe").status in ("ambiguous", "ok")
    assert people.resolve("Pat Lee").status == "ambiguous"
    assert people.resolve("me").person == "PER-1"
    assert people.resolve("Nobody Here").status == "unknown"
    assert people.resolve("zoe.m@example.org").person == "PER-2"


def test_adding_a_person_changes_only_the_people_that_added_them():
    first, second = _built(), _built()
    shared = People.from_records(RECORDS, "PER-1")
    first.add("PER-9", {"full_name": "Grace Hopper", "aliases": [], "how_to_reach": {"email": ["g@example.com"]}})
    assert first.resolve("Grace Hopper").person == "PER-9"
    assert second.resolve("Grace Hopper").status == "unknown" and shared.resolve("Grace Hopper").status == "unknown"
    assert "PER-9" not in second.records and "PER-9" in first.records


# ---- one index for a read scope ----------------------------------------------------------------------------


@pytest.fixture
def scoped(tmp_path, demo):
    ws = init_workspace(tmp_path / "ws", template=demo, git=False)
    store = Store(ws.db_path)
    yield store, ws.config(env={}, flags={})
    store.close()


def test_the_people_of_one_read_scope_share_one_index_and_a_write_ends_it(scoped):
    store, cfg = scoped
    with store.read_scope():
        a, b = People(store, cfg), People(store, cfg)
        assert a._ix is b._ix and a.records is b.records
        assert a.own_life is b.own_life or a.own_life == b.own_life
        person = next(iter(a.records))
        with store.transaction() as tx:
            tx.update("person", person, {"role": "Changed"}, _PM, read_version=tx.get("person", person).version)
        c = People(store, cfg)
        assert c._ix is not a._ix
        assert c.records[person].get("role") == "Changed" and a.records[person].get("role") != "Changed"


def test_the_people_built_outside_a_scope_or_inside_a_transaction_are_never_shared(scoped):
    store, cfg = scoped
    assert People(store, cfg)._ix is not People(store, cfg)._ix
    with store.transaction():
        assert People(store, cfg)._ix is not People(store, cfg)._ix
    with store.read_scope(), store.transaction():
        assert People(store, cfg)._ix is not People(store, cfg)._ix


def test_a_person_added_to_one_of_the_people_of_a_scope_is_not_in_the_others(scoped):
    store, cfg = scoped
    with store.read_scope():
        a, b = People(store, cfg), People(store, cfg)
        a.add(
            "PER-9999", {"full_name": "Someone Added", "aliases": [], "how_to_reach": {"email": ["added@example.com"]}}
        )
        assert a.resolve("Someone Added").person == "PER-9999"
        assert b.resolve("Someone Added").status == "unknown"
        assert b.match_entries(["added@example.com"]) == set()
        assert People(store, cfg).match_entries(["added@example.com"]) == set()


def test_a_person_in_the_scope_is_read_only_in_the_tests(scoped):
    store, cfg = scoped
    assert frozen.FREEZE_SHARED
    with store.read_scope():
        people = People(store, cfg)
        person = next(iter(people.records))
        with pytest.raises(frozen.SharedRecordChanged):
            people.records[person]["full_name"] = "Changed"
        with pytest.raises(frozen.SharedRecordChanged):
            people._named.setdefault("x", set())


def test_the_real_people_answer_as_the_rebuild_per_call_code_did(scoped):
    store, cfg = scoped
    with store.read_scope():
        people = People(store, cfg)
        names = [n for d in people.records.values() for n in (d["full_name"], *d.get("aliases", []))]
        texts = [*names, *(f"{a} wrote to {b}" for a, b in zip(names, names[1:], strict=False)), *TEXTS]
        for text in texts:
            assert people.mentioned_in(text) == _old_mentioned_in(people, text), text
            for person in people.records:
                assert people.mentions(text, person) == (person in people.mentioned_in(text))
        for data in people.records.values():
            for address in (v for v in all_values(data.get("how_to_reach")) if "@" in v):
                for lenient in (False, True):
                    entry = f"{data['full_name']} <{address}>"
                    assert people.match_entries([entry], lenient) == _old_match_entries(people, [entry], lenient)
                    other = f"{data['full_name']} <unknown-{address}>"
                    assert people.match_entries([other], lenient) == _old_match_entries(people, [other], lenient)
