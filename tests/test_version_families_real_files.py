"""Versions of one document on the files people keep (design 6.2): a choice on a Word or PDF file names that file only,
stored under the hash of its text as read, never the empty text the listing gives it (S-1768, records#0); only files
side by side are versions of one document, files of one name with different dates are each their own document whatever
word they carry (S-2002), and the question names each copy's folder (S-1769, records#1). Names are fictional; documents
come from the extract fixtures' own builders."""

from __future__ import annotations

import os
from datetime import timedelta

import pytest

from engine import version_choices, versions
from engine.config import load_config
from engine.config.schema import VersionFamilies
from engine.extract import fixtures
from engine.versions import EMPTY_DIGEST, Families, Listed
from engine.watch import VERSION_RULE, refresh
from tests.test_watch import NOW, make


class Item:
    def __init__(self, key, changed_at=None):
        self.key, self.changed_at = key, changed_at


def families(*keys):
    return Families([Item(k, f"2030-01-{i + 1:02d}") for i, k in enumerate(keys)], VersionFamilies())


# ---- S-1769: the auditor's paths (fam2.py) --------------------------------------------------------------------------


def test_same_named_contracts_of_two_clients_are_two_documents():
    f = families("Clients/Acme/Contract v2.docx", "Clients/Globex/Contract v3.docx")
    assert f.by_key["Clients/Acme/Contract v2.docx"].family != f.by_key["Clients/Globex/Contract v3.docx"].family
    assert f.older_than_current("Clients/Acme/Contract v2.docx") is None
    assert f.older_than_current("Clients/Globex/Contract v3.docx") is None


def test_returns_of_two_years_are_two_documents():
    f = families("Taxes/2025/Return v2.pdf", "Taxes/2026/Return v1.pdf")
    assert f.older_than_current("Taxes/2025/Return v2.pdf") is None
    assert f.older_than_current("Taxes/2026/Return v1.pdf") is None


def test_unmarked_twins_in_three_project_folders_are_three_documents_and_nothing_is_asked():
    keys = ("Projects/Kitchen/Budget.xlsx", "Projects/Garden/Budget.xlsx", "Projects/Roof/Budget.xlsx")
    f = families(*keys)
    assert len({c.family for c in f.copies}) == 3
    assert all(f.unclear(k) is None and f.older_than_current(k) is None for k in keys)


def test_weekly_minutes_are_a_series_never_closed_as_older():
    keys = ("Minutes/Minutes 2026-11-03.docx", "Minutes/Minutes 2026-11-10.docx", "Minutes/Minutes 2026-11-17.docx")
    f = families(*keys)
    assert len({c.family for c in f.copies}) == 3
    assert all(f.older_than_current(k) is None and f.unclear(k) is None for k in keys)


def test_monthly_statements_are_a_series_never_closed_as_older():
    f = families("Statement 2026-10-31.pdf", "Statement 2026-11-30.pdf")
    assert f.older_than_current("Statement 2026-10-31.pdf") is None
    assert f.older_than_current("Statement 2026-11-30.pdf") is None


# ---- S-1835: a dated series whose files all carry the same word ----------------------------------------------------


def test_weekly_minutes_all_named_final_are_a_series_never_closed_as_older():
    keys = (
        "Minutes/Minutes 2026-11-03 FINAL.docx",
        "Minutes/Minutes 2026-11-10 FINAL.docx",
        "Minutes/Minutes 2026-11-17 Final.docx",
    )
    f = families(*keys)
    assert len({c.family for c in f.copies}) == 3
    assert all(f.older_than_current(k) is None and f.unclear(k) is None for k in keys)


def test_an_offer_draft_under_a_later_final_still_closes():
    """Until S-2002 it closed as an older version. Now it is read, and named as one that may be the final one's draft;
    with version numbers in the names it still closes."""
    f = families("Offer DRAFT 2026-11-01.docx", "Offer FINAL 2026-11-05.docx")
    assert f.older_than_current("Offer DRAFT 2026-11-01.docx") is None
    assert f.older_than_current("Offer FINAL 2026-11-05.docx") is None
    assert f.replaces("Offer FINAL 2026-11-05.docx") is None
    assert f.drafts_before("Offer FINAL 2026-11-05.docx") == ["Offer DRAFT 2026-11-01.docx"]
    numbered = families("Offer v1 DRAFT 2026-11-01.docx", "Offer v2 FINAL 2026-11-05.docx")
    assert numbered.older_than_current("Offer v1 DRAFT 2026-11-01.docx") == (
        "an older version; the current one is Offer v2 FINAL 2026-11-05.docx"
    )
    assert numbered.drafts_before("Offer v2 FINAL 2026-11-05.docx") == []


def test_two_dated_drafts_and_a_final_are_still_one_document():
    """Until S-2002 the names alone made them one document. Now each is read, and the final one names both drafts."""
    keys = ("Offer DRAFT 2026-11-01.docx", "Offer DRAFT 2026-11-03.docx", "Offer FINAL 2026-11-05.docx")
    f = families(*keys)
    assert len({c.family for c in f.copies}) == 3
    assert not any(f.older_than_current(k) or f.unclear(k) or f.replaces(k) for k in keys)
    assert f.drafts_before(keys[2]) == [keys[1], keys[0]]
    assert [f.final_after(k) for k in keys] == [keys[2], keys[2], None]


@pytest.mark.parametrize(
    ("keys", "closed"),
    [
        (("Proposal v1.docx", "Proposal v2.docx", "Proposal v3 FINAL.docx"), {"Proposal v1.docx", "Proposal v2.docx"}),
        (("Old/Report FINAL 2026-11-01.docx", "Report FINAL 2026-11-08.docx"), {"Old/Report FINAL 2026-11-01.docx"}),
        (("Archive/Plan v1.docx", "Plan v2.docx"), {"Archive/Plan v1.docx"}),
        (("Notes/Plan v1.docx", "notes/Plan v2.docx"), {"Notes/Plan v1.docx"}),
        (("Journal/2026-11-03 Standup.md", "Journal/2026-11-04 Standup.md"), set()),
        (("Pay/Payslip 20261031.pdf", "Pay/Payslip 20261130.pdf"), set()),
        (("Minutes/Minutes 2026-11-03.docx", "Minutes/Minutes 2026-11-10 DRAFT.docx"), set()),
        (("Scan_001.pdf", "Scan_002.pdf", "Invoice 1041.pdf", "Invoice-1042.pdf", "statement (1).pdf"), set()),
        (("Report 2025.docx", "Report 2026.docx", "Report Q1.docx", "Report Q2.docx"), set()),
        (("Budget March.xlsx", "Budget April.xlsx", "Chapter 1.docx", "Chapter 2.docx"), set()),
        (("Appendix A.pdf", "Appendix B.pdf"), set()),
        (("Minutes 03-11-2026.docx", "Minutes 10-11-2026.docx"), set()),
    ],
)
def test_the_auditors_other_right_cases_stay_right(keys, closed):
    f = families(*keys)
    assert {k for k in keys if f.older_than_current(k)} == closed


# ---- S-1949: this week's draft beside the final copies of earlier weeks ---------------------------------------------

THREE_FINAL = tuple(f"Minutes/Minutes 2026-01-{day} FINAL.md" for day in (12, 19, 26))


@pytest.mark.parametrize(
    "keys",
    [
        (*THREE_FINAL, "Minutes/Minutes 2026-02-02 DRAFT.md"),
        (*THREE_FINAL, "Minutes/Minutes 2026-02-02 FOR REVIEW.md"),
        (THREE_FINAL[0], "Minutes/Minutes 2026-01-19 DRAFT.md"),  # the second week of a series
        (THREE_FINAL[0], "Minutes/Minutes 2026-01-19 DRAFT.md", THREE_FINAL[2]),  # a week never finished
        (THREE_FINAL[0], "Minutes/Minutes 2026-01-19 DRAFT.md", "Minutes/Minutes 2026-01-26 FOR REVIEW.md"),
    ],
)
def test_minutes_dated_after_a_final_copy_are_their_own_document(keys):
    f = families(*keys)
    assert len({c.family for c in f.copies}) == len(keys)
    for key in keys:
        assert f.older_than_current(key) is None and f.unclear(key) is None and f.replaces(key) is None


@pytest.mark.parametrize(
    ("keys", "closed", "asked"),
    [
        # Different dates: each is read, since a draft and its final copy look just like the minutes of two weeks.
        (("Offer DRAFT 2026-11-01.docx", "Offer FINAL 2026-11-05.docx"), set(), set()),
        (
            ("Offer DRAFT 2026-11-01.docx", "Offer FOR REVIEW 2026-11-03.docx", "Offer FINAL 2026-11-05.docx"),
            set(),
            (),
        ),
        (("Offer FINAL DRAFT 2026-11-01.docx", "Offer FINAL 2026-11-05.docx"), set(), set()),
        (tuple(f"Minutes 2026-01-{day}.md" for day in ("12 DRAFT", "19 DRAFT", "26 FINAL")), set(), set()),
        (("Offer DRAFT v1.docx", "Offer FINAL v2.docx"), {0}, set()),
        (("Offer v1 DRAFT 2026-11-01.docx", "Offer v2 FINAL 2026-11-05.docx"), {0}, set()),
        # The same date, or none: nothing in the names says which is current, so the person is asked.
        (("Minutes 2026-01-12 DRAFT.md", "Minutes 2026-01-12 FINAL.md"), set(), {0, 1}),
        (("Budget DRAFT.xlsx", "Budget FINAL.xlsx"), set(), {0, 1}),
        (("Offer DRAFT 2026-11-01.docx", "Offer FINAL.docx"), set(), {0, 1}),
        # Each week's final beside its own draft: all four are asked about, each week on its own.
        (
            tuple(f"Minutes 2026-01-{day} {word}.md" for day in (12, 19) for word in ("DRAFT", "FINAL")),
            set(),
            {0, 1, 2, 3},
        ),
        # Only the week that has both is asked about, not the weeks before it.
        ((*THREE_FINAL, "Minutes/Minutes 2026-01-26 DRAFT.md"), set(), {2, 3}),
        # The auditor's series and versions with one word or none, as they were.
        (tuple(f"Report 2026-0{m}-01 FOR REVIEW.pdf" for m in (1, 2, 3)), set(), set()),
        (("Contract v1.docx", "Contract v2.docx", "Contract v3.docx"), {0, 1}, set()),
        (("Proposal 2026-01-12.docx", "Proposal 2026-01-14.docx"), set(), set()),
        (("Proposal 2026-01-12 FINAL.docx", "Proposal 2026-01-14 FINAL.docx"), set(), set()),
        (("Offer DRAFT 2026-11-01.docx", "Offer DRAFT 2026-11-03.docx"), set(), set()),
    ],
)
def test_a_document_and_its_drafts_stay_one(keys, closed, asked):
    """One date, or version numbers: one document, as before. Different dates: until S-2002 the drafts dated before the
    finished copy were its versions and closed unread; now each date is a document, and none closes."""
    f = families(*keys)
    assert {i for i, k in enumerate(keys) if f.older_than_current(k)} == closed
    assert {i for i, k in enumerate(keys) if f.unclear(k)} == set(asked)


def test_the_word_that_says_a_document_is_finished_is_a_setting():
    keys = ("Protokoll 2026-01-12 SIGNED.md", "Protokoll 2026-01-19 SIGNED.md", "Protokoll 2026-01-26 DRAFT.md")
    items = [Item(k) for k in keys]
    unsaid = Families(items, VersionFamilies(ignore_words=["SIGNED", "DRAFT"]))
    said = Families(items, VersionFamilies(ignore_words=["SIGNED", "DRAFT"], final_words=["Signed"]))
    assert not any(f.older_than_current(k) for f in (unsaid, said) for k in keys)
    draft, signed = Item("Protokoll 2026-01-12 DRAFT.md"), Item("Protokoll 2026-01-19 SIGNED.md")
    words = {"ignore_words": ["SIGNED", "DRAFT"]}
    assert Families([draft, signed], VersionFamilies(**words)).drafts_before(signed.key) == []
    said = Families([draft, signed], VersionFamilies(**words, final_words=["Signed"]))
    assert said.drafts_before(signed.key) == [draft.key] and said.final_after(draft.key) == signed.key


@pytest.mark.parametrize(
    ("names", "drafts", "final"),
    [
        # Only what is dated after the finished one before it may be a draft of this one.
        (("12 DRAFT", "19 FINAL", "20 DRAFT", "26 FINAL"), {"19 FINAL": ["12 DRAFT"], "26 FINAL": ["20 DRAFT"]}, {}),
        # A week that has its own finished copy isn't a draft of the next.
        (("12 DRAFT", "12 FINAL", "19 FINAL"), {}, {"12 DRAFT": None}),
        # FOR REVIEW is no finished copy, nor is FINAL DRAFT; a file with no word says nothing of the kind.
        (("12 FOR REVIEW", "19 FINAL DRAFT", "26 FINAL"), {"26 FINAL": ["19 FINAL DRAFT", "12 FOR REVIEW"]}, {}),
        (("12", "19 FINAL"), {}, {"12": None}),
        (("12 DRAFT", "19 DRAFT"), {}, {"12 DRAFT": None}),
        # At most three are named, the latest first.
        (
            ("05 DRAFT", "12 DRAFT", "19 DRAFT", "20 DRAFT", "26 FINAL"),
            {"26 FINAL": ["20 DRAFT", "19 DRAFT", "12 DRAFT"]},
            {"05 DRAFT": "26 FINAL"},
        ),
    ],
)
def test_which_earlier_files_may_be_drafts_of_a_finished_one(names, drafts, final):
    def file(name):
        return f"Minutes 2026-01-{name}.md"

    f = families(*(file(n) for n in names))
    for name in names:
        assert f.drafts_before(file(name)) == [file(d) for d in drafts.get(name, [])], name
    for name, after in final.items():
        assert f.final_after(file(name)) == (file(after) if after else None)


def test_files_the_person_said_are_one_document_or_not_are_never_said_to_be_perhaps_drafts():
    keys = ("Offer DRAFT 2026-11-01.docx", "Offer FINAL 2026-11-05.docx")
    linked = VersionFamilies(same_document=[{"source": "s", "files": list(keys)}])
    f = Families([Item(k) for k in keys], linked, "s")
    assert f.older_than_current(keys[0]) and f.replaces(keys[1]) == keys[0]
    assert f.drafts_before(keys[1]) == [] and f.final_after(keys[0]) is None
    apart = Families([Item(k) for k in keys], VersionFamilies(not_same={"s": [keys[0]]}), "s")
    assert apart.drafts_before(keys[1]) == [] and apart.final_after(keys[0]) is None


def test_versions_side_by_side_and_one_moved_into_an_archive_beside_them_are_still_one_document():
    f = families(
        "Clients/Acme/Contract v2.docx", "Clients/Acme/Contract v3.docx", "Clients/Acme/Archive/Contract v1.docx"
    )
    assert len({c.family for c in f.copies}) == 1
    assert f.older_than_current("Clients/Acme/Contract v2.docx").endswith("Contract v3.docx")
    assert f.older_than_current("Clients/Acme/Archive/Contract v1.docx") is not None


def test_the_persons_own_same_document_link_still_joins_files_of_two_folders():
    settings = VersionFamilies(
        same_document=[{"source": "s", "files": ["Drafts/Plan v1.md", "Final/Plan v2.md"]}],
    )
    f = Families([Item("Drafts/Plan v1.md"), Item("Final/Plan v2.md")], settings, "s")
    assert f.older_than_current("Drafts/Plan v1.md").endswith("Plan v2.md")


# ---- S-1768: choices on Word and PDF files --------------------------------------------------------------------------


def test_the_hash_of_no_text_or_one_two_files_share_names_neither_and_is_never_followed():
    found = [
        Listed("Report.docx", None, "a" * 64),
        Listed("Copy.docx", None, "a" * 64),
        Listed("Notes.md", None, "c" * 64),
    ]
    before = {"Report.docx": "b" * 64, "Notes.md": EMPTY_DIGEST, "Copy.docx": "d" * 64}
    assert versions.edits_followed(found, before) == {}, "never to a hash two files share, never from no text"
    settings = VersionFamilies(current={"s": ["a" * 64]})
    f = Families(found, settings, "s")
    assert not any(c.named_in(f.choices.current) for c in f.copies)


@pytest.fixture
def office(tmp_path):
    root = tmp_path / "shared"
    root.mkdir()
    ws, cfg, store = make(
        tmp_path,
        [
            {
                "id": "s",
                "connector": "folder",
                "label": "Shared",
                "first_run": "baseline",
                "settings": {"path": str(root)},
            }
        ],
    )
    yield root, ws, store
    store.close()


def put(root, name: str, data: bytes, age: int) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    stamp = 1_900_000_000 + age
    os.utime(path, (stamp, stamp))


def read(ws, store, hours: float):
    return refresh(ws, store, load_config(ws.config_dir, env={}), "s", NOW + timedelta(hours=hours))


def snapshot_hash(store, key):
    return next(s.data["content_hash"] for s in store.read().list("snapshot") if s.data["key"] == key)


def closed(store, request_ids):
    return [(store.read().get("request", r).data.get("auto_closed") or {}).get("reason") for r in request_ids]


def version_questions(store):
    return [q for q in store.read().list("question") if (q.data.get("resolves") or {}).get("kind") == "version"]


def started(office):
    """A first read, then a read that finds a report as a Word file and a PDF, and two lease versions."""
    root, ws, store = office
    put(root, "First.md", b"x", 1)
    read(ws, store, 0)
    put(root, "Report.docx", fixtures.document("Report", "The draft body."), 2)
    put(root, "Report.pdf", fixtures.pdf("The printed report"), 3)
    put(root, "Lease v1.docx", fixtures.document("Lease", "First terms."), 4)
    put(root, "Lease v2.docx", fixtures.document("Lease", "Second terms."), 5)
    read(ws, store, 0.5)
    return root, ws, store


def test_picking_the_word_copy_as_current_names_that_file_only_and_follows_its_edits(office):
    root, ws, store = started(office)
    (asked,) = version_questions(store)
    cfg = load_config(ws.config_dir, env={})
    version_choices.keep_answer(ws, cfg, store, asked.id, "Report.docx")
    pinned = load_config(ws.config_dir, env={}).watch.versions.current["s"]
    assert pinned == [snapshot_hash(store, "Report.docx")] and EMPTY_DIGEST not in pinned
    # The person edits the Word copy: it is read, never closed as an older version of the PDF.
    put(root, "Report.docx", fixtures.document("Report", "The edited body."), 10)
    got = read(ws, store, 1)
    assert len(got.changed) == 1 and closed(store, got.changed) == [None]
    pinned = load_config(ws.config_dir, env={}).watch.versions.current["s"]
    assert pinned == [snapshot_hash(store, "Report.docx")] and EMPTY_DIGEST not in pinned
    # The PDF is the older copy now, and the leases are untouched by the pin.
    put(root, "Report.pdf", fixtures.pdf("The printed report, again"), 11)
    put(root, "Lease v2.docx", fixtures.document("Lease", "Second terms, edited."), 12)
    got = read(ws, store, 2)
    reasons = dict(zip(got.changed, closed(store, got.changed), strict=True))
    by_key = {store.read().get("request", r).data.get("key") or r: why for r, why in reasons.items()}
    assert sorted(why or "" for why in by_key.values()) == ["", "an older version; the current one is Report.docx"]


def test_saying_a_word_file_is_not_the_same_document_names_it_alone(office):
    root, ws, store = started(office)
    saved = next(s for s in store.read().list("source") if s.data["title"] == "Lease v1.docx")
    version_choices.split(ws, load_config(ws.config_dir, env={}), store, saved.id)
    apart = load_config(ws.config_dir, env={}).watch.versions.not_same["s"]
    assert apart == [snapshot_hash(store, "Lease v1.docx")] and EMPTY_DIGEST not in apart
    # The other office files stay in their own families: the report is still a question, the PDF closes nothing.
    put(root, "Report.pdf", fixtures.pdf("The printed report, again"), 11)
    put(root, "Lease v1.docx", fixtures.document("Lease", "First terms, edited."), 12)
    got = read(ws, store, 1)
    assert len(got.changed) == 2 and closed(store, got.changed) == [None, None]
    apart = load_config(ws.config_dir, env={}).watch.versions.not_same["s"]
    assert apart == [snapshot_hash(store, "Lease v1.docx")] and EMPTY_DIGEST not in apart
    assert all(set(q.data["resolves"]["files"]) <= {"Report.docx", "Report.pdf"} for q in version_questions(store))


def test_this_weeks_draft_leaves_last_weeks_final_minutes_open_and_their_edits_read(office):
    """The auditor's folder (fam_watch.py, parts B and C): the final copies, then this week's draft, then an edit to
    last week's while the draft is there."""
    root, ws, store = office
    put(root, "First.md", b"x", 1)
    read(ws, store, 0)
    for age, key in enumerate(THREE_FINAL, start=2):
        put(root, key, b"What was agreed\n" + key.encode(), age)
    first = read(ws, store, 0.5)
    put(root, "Minutes/Minutes 2026-02-02 DRAFT.md", b"This week so far\n", 10)
    draft = read(ws, store, 1)
    put(root, THREE_FINAL[2], b"What was agreed, and one more line\n", 20)
    edited = read(ws, store, 1.5)
    assert [len(first.new), len(draft.new), len(edited.changed)] == [3, 1, 1]
    assert closed(store, [*first.new, *draft.new, *edited.changed]) == [None] * 5
    told = store.read().get("source", store.read().get("request", draft.new[0]).data["source"])
    assert "replaces" not in (ws.sources_dir / f"{told.data['content_hash']}.txt").read_text(encoding="utf-8")
    assert version_questions(store) == []


def words_of(ws, store, request_id: str) -> str:
    """What the assistant is given for a request."""
    source = store.read().get("source", store.read().get("request", request_id).data["source"])
    return (ws.sources_dir / f"{source.data['content_hash']}.txt").read_text(encoding="utf-8")


DRAFT_12, DRAFT_19 = (f"Minutes/Minutes 2026-01-{day} DRAFT.md" for day in (12, 19))
FINAL_26 = "Minutes/Minutes 2026-01-26 FINAL.md"


def test_two_weeks_of_draft_minutes_and_a_final_one_are_each_read_and_so_is_a_line_added_later(office):
    root, ws, store = office
    put(root, "First.md", b"x", 1)
    read(ws, store, 0)
    for age, key in enumerate((DRAFT_12, DRAFT_19, FINAL_26), start=2):
        put(root, key, b"What was agreed in " + key.encode(), age)
    first = read(ws, store, 0.5)
    assert len(first.new) == 3 and closed(store, first.new) == [None] * 3
    put(root, DRAFT_19, b"What was agreed in " + DRAFT_19.encode() + b"\nAnd one more line", 20)
    edited = read(ws, store, 1)
    assert len(edited.changed) == 1 and closed(store, edited.changed) == [None]
    said = [words_of(ws, store, r) for r in [*first.new, *edited.changed]]
    assert not any("replaces" in text or "it wins" in text for text in said)
    (final,) = [text for text in said if "New in Shared: Minutes 2026-01-26 FINAL.md" in text]
    assert final.startswith(
        "New in Shared: Minutes 2026-01-26 FINAL.md\n"
        "Earlier files, Minutes 2026-01-19 DRAFT.md and Minutes 2026-01-12 DRAFT.md, may be drafts of this one, or "
        "documents of their own, as weekly minutes are. Judge by what each says.\n\n"
    )
    later = (
        "A later file, Minutes 2026-01-26 FINAL.md, is marked as finished. This one may be a draft of it, or a "
        "document of its own, as weekly minutes are. Judge by what each says.\n\n"
    )
    assert f"Changed in Shared: Minutes 2026-01-19 DRAFT.md\n{later}" in said[-1] and "one more line" in said[-1]
    assert version_questions(store) == []


def test_a_draft_that_is_deleted_is_not_said_to_be_an_older_version_of_another_dates_file(office):
    root, ws, store = office
    config = ws.config_dir / "watch.yaml"
    config.write_text(
        config.read_text(encoding="utf-8").replace(
            "first_run: baseline", "first_run: baseline\n  report_removed: true"
        ),
        encoding="utf-8",
    )
    others = [f"Other {n}.md" for n in range(4)]
    for age, key in enumerate((*others, DRAFT_12, FINAL_26), start=2):
        put(root, key, key.encode(), age)
    read(ws, store, 0)
    (root / DRAFT_12).unlink()
    gone = read(ws, store, 1)
    assert len(gone.removed) == 1 and closed(store, gone.removed) == [None]


def test_one_earlier_draft_is_named_alone_and_files_of_one_date_or_with_numbers_are_as_before(office):
    root, ws, store = office
    put(root, "First.md", b"x", 1)
    read(ws, store, 0)
    put(root, "Offer DRAFT 2026-11-01.md", b"One price", 2)
    read(ws, store, 0.5)
    put(root, "Offer FINAL 2026-11-05.md", b"Another price", 3)
    (final,) = read(ws, store, 1).new
    assert words_of(ws, store, final).startswith(
        "New in Shared: Offer FINAL 2026-11-05.md\n"
        "An earlier file, Offer DRAFT 2026-11-01.md, may be a draft of this one, or a document of its own, as weekly "
        "minutes are. Judge by what each says.\n\n"
    )
    put(root, "Lease v1 DRAFT.md", b"First terms", 4)
    put(root, "Lease v2 FINAL.md", b"Second terms", 5)
    got = read(ws, store, 1.5)
    assert sorted(why or "" for why in closed(store, got.new)) == [
        "",
        "an older version; the current one is Lease v2 FINAL.md",
    ]
    put(root, "Plan 2026-11-01 DRAFT.md", b"First plan", 6)
    put(root, "Plan 2026-11-01 FINAL.md", b"Second plan", 7)
    got = read(ws, store, 2)
    assert closed(store, got.new) == [None, None] and len(version_questions(store)) == 1


def test_choices_holding_the_hash_of_no_text_are_dropped_at_start_and_the_person_is_asked_again(office):
    root, ws, store = started(office)
    (asked,) = version_questions(store)
    version_choices.keep_answer(ws, load_config(ws.config_dir, env={}), store, asked.id, "Report.docx")
    # What an earlier version wrote: the pin followed onto the hash of no text, and a split and a link on it too.
    from engine.settings import fingerprint, save

    save(
        ws,
        load_config(ws.config_dir, env={}),
        store,
        changes={
            version_choices.CURRENT: {"s": [EMPTY_DIGEST]},
            version_choices.NOT_SAME: {"s": [EMPTY_DIGEST, "Gone.md"]},
            version_choices.SAME: [{"source": "s", "files": [EMPTY_DIGEST, "First.md"]}],
        },
        reset=[],
        read_fingerprint=fingerprint(ws.config_dir),
        env={},
        allow=version_choices.KEYS,
    )
    changed = version_choices.drop_empty_hashes(ws, load_config(ws.config_dir, env={}), store, env={})
    assert changed
    held = load_config(ws.config_dir, env={}).watch.versions
    assert held.current == {} and held.not_same == {"s": ["Gone.md"]} and held.same_document == []
    assert store.read().get("question", asked.id).data["status"] == "open", "asked again, never a wrong pin shown"
    assert version_choices.drop_empty_hashes(ws, load_config(ws.config_dir, env={}), store, env={}) == []


# ---- S-1769: the question names each copy's folder ------------------------------------------------------------------


def test_the_question_names_the_folder_of_each_copy(office):
    root, ws, store = office
    put(root, "First.md", b"x", 1)
    read(ws, store, 0)
    put(root, "Projects/Kitchen/Budget.md", b"Kitchen budget", 2)
    put(root, "Projects/Kitchen/Budget DRAFT.md", b"Kitchen budget draft", 3)
    put(root, "Projects/Garden/Budget.md", b"Garden budget", 4)
    read(ws, store, 0.5)
    (asked,) = version_questions(store)
    assert "Budget.md (in Projects/Kitchen)" in asked.data["text"]
    assert "Budget DRAFT.md (in Projects/Kitchen)" in asked.data["text"]
    assert "Garden" not in asked.data["text"]
    assert not [
        r for r in store.read().list("request") if (r.data.get("auto_closed") or {}).get("rule") == VERSION_RULE
    ]
