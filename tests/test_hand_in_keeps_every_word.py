"""A hand-in with files from any computer keeps every word (S-2421): line endings are settled once when it is handed in,
and a picture's words take the place of that picture's own line, however the text around it is written. One that was
waiting before the update is finished right too. The readings are given here in place of an AI's."""

from __future__ import annotations

import hashlib

import pytest

from engine import submission
from engine.storage import WriteContext
from tests.test_submission import NOW, given, handed, opened, text_of  # noqa: F401  (the fixture)

T = WriteContext("engine", "trusted", "test")
TERMS = "The deposit is 4,500 pounds and it is refundable until 1 March."
WAITING = "(not read: not read yet)"


def lines(ending: str, count: int = 60) -> bytes:
    return ending.join(f"Step {n}: move the chairs." for n in range(count)).encode()


def settle_all(opened, request: str, *readings: str) -> str:  # noqa: F811
    ws, cfg, store = opened
    waits = [i for i, p in enumerate(store.read().get("request", request).data["parts"]) if p["state"] == "waiting"]
    for index, reading in zip(waits, readings, strict=True):
        submission.settle(ws, store, cfg, request, index, reading, "" if reading else "it didn't work")
    return text_of(opened, store.read().get("request", request).data["source"])


@pytest.mark.parametrize("ending", ["\r\n", "\r", "\n"])
def test_a_document_after_a_picture_loses_nothing_whatever_ends_the_lines_before_it(opened, ending):  # noqa: F811
    files = [given("plan.txt", lines(ending)), given("photo.png"), given("terms.txt", TERMS.encode())]
    found = settle_all(opened, handed(opened, note="For the hall.", files=files).request, "WHITEBOARD WORDS")
    assert f"Attached file: terms.txt\n{TERMS}\nEnd of attached file: terms.txt" in found
    assert "Attached picture: photo.png\nWHITEBOARD WORDS\nEnd of attached picture: photo.png" in found
    assert WAITING not in found and "\r" not in found
    assert found.count("Step ") == 60 and "Step 59: move the chairs.\nEnd of attached file: plan.txt" in found


def test_pasted_text_with_windows_line_endings_is_settled_before_anything_is_measured(opened):  # noqa: F811
    pasted = "From the hall.\r\nThe key is with Ana.\r\n\r\nBring the lamp."
    files = [given("one.png"), given("terms.txt", TERMS.encode())]
    found = settle_all(opened, handed(opened, pasted=pasted, files=files).request, "FIRST")
    assert found.startswith(
        "From the hall.\nThe key is with Ana.\n\nBring the lamp.\n\nAttached picture: one.png\nFIRST"
    )
    assert TERMS in found


def test_two_pictures_with_one_name_each_get_their_own_words_in_any_order(opened):  # noqa: F811
    ws, cfg, store = opened
    request = handed(opened, files=[given("scan.png"), given("terms.txt", TERMS.encode()), given("scan.png")]).request
    submission.settle(ws, store, cfg, request, 2, "SECOND", "")
    submission.settle(ws, store, cfg, request, 0, "FIRST", "")
    found = text_of(opened, store.read().get("request", request).data["source"])
    assert found.index("FIRST") < found.index(TERMS) < found.index("SECOND")
    assert WAITING not in found


def test_a_picture_whose_waiting_line_is_also_in_what_was_pasted_takes_its_own_place(opened):  # noqa: F811
    line = f"Attached picture: scan.png {WAITING}"
    found = settle_all(
        opened, handed(opened, pasted=f"They wrote:\n{line}\nBye.", files=[given("scan.png")]).request, "NEW"
    )
    assert found.startswith(f"They wrote:\n{line}\nBye.\n\nAttached picture: scan.png\nNEW")


def test_a_picture_that_could_not_be_read_leaves_its_name_and_why_and_no_mark(opened):  # noqa: F811
    request = handed(opened, note="See this.", files=[given("scan.png"), given("terms.txt", TERMS.encode())]).request
    assert settle_all(opened, request, "").startswith(
        "Attached picture: scan.png (not read: it didn't work)\n\nAttached"
    )


def test_the_mark_of_a_waiting_picture_is_never_shown(opened):  # noqa: F811
    ws, cfg, store = opened
    request = handed(opened, note="See this.", files=[given("scan.png")]).request
    data = store.read().get("request", request).data
    assert data["parts"][0]["mark"] and text_of(opened, data["source"]) == f"Attached picture: scan.png {WAITING}"


# ---- one that was waiting before the update --------------------------------------------------------------------------


def as_before(opened, request: str, text: str, spans: dict[int, list[int]]) -> None:  # noqa: F811
    """Make a waiting hand-in the way the app kept it before: its text as it came, each picture by its position."""
    ws, _, store = opened
    from engine.state_file import write_whole

    digest = hashlib.sha256(text.encode()).hexdigest()
    write_whole(ws.sources_dir / f"{digest}.txt", text)
    with store.transaction() as tx:
        kept = tx.get("request", request)
        parts = [{**p, "at": spans.get(i), "mark": None} for i, p in enumerate(kept.data["parts"])]
        tx.update("request", request, {"parts": parts}, T, read_version=kept.version)
        source = tx.get("source", kept.data["source"])
        tx.update("source", source.id, {"content_hash": digest}, T, read_version=source.version)


def test_a_hand_in_that_was_waiting_before_the_update_loses_nothing_either(opened):  # noqa: F811
    files = [given("plan.txt", lines("\r\n")), given("a.png"), given("b.png"), given("terms.txt", TERMS.encode())]
    request = handed(opened, files=files).request
    plan = lines("\r\n").decode()
    head = f"Attached file: plan.txt\n{plan}\nEnd of attached file: plan.txt\n\n"
    first, second = (f"Attached picture: {n}.png {WAITING}" for n in "ab")
    rest = f"\n\nAttached file: terms.txt\n{TERMS}\nEnd of attached file: terms.txt"
    text = f"{head}{first}\n\n{second}{rest}"
    at = {1: [len(head), len(head) + len(first)]}
    at[2] = [at[1][1] + 2, at[1][1] + 2 + len(second)]
    as_before(opened, request, text, at)
    found = settle_all(opened, request, "WORDS OF A", "WORDS OF B")
    assert TERMS in found and "Attached file: terms.txt\n" in found and WAITING not in found
    assert found.index("WORDS OF A") < found.index("WORDS OF B") < found.index(TERMS)


def test_one_that_was_waiting_and_had_its_places_moved_is_put_at_its_own_line_and_overwrites_nothing(opened):  # noqa: F811
    request = handed(opened, files=[given("a.png"), given("terms.txt", TERMS.encode())]).request
    line = f"Attached picture: a.png {WAITING}"
    as_before(
        opened, request, f"{line}\n\nAttached file: terms.txt\n{TERMS}\nEnd of attached file: terms.txt", {0: [40, 90]}
    )
    assert settle_all(opened, request, "WORDS").startswith(
        "Attached picture: a.png\nWORDS\nEnd of attached picture: a.png\n\n"
    )
    # and when its line is nowhere to be found, its words are added at the end
    again = handed(opened, files=[given("a.png"), given("terms.txt", TERMS.encode())]).request
    as_before(opened, again, f"Attached file: terms.txt\n{TERMS}\nEnd of attached file: terms.txt", {0: [5, 30]})
    found = settle_all(opened, again, "WORDS")
    assert TERMS in found and found.endswith("\n\nAttached picture: a.png\nWORDS\nEnd of attached picture: a.png")
