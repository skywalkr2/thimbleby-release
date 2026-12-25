"""The day or the repeat at the end of a to-do's title (design 7.5): the engine says where it starts and what it means,
and the add box shows and saves only that. One list of ordinary words (`tests/shared/ordinary_words.json`) runs through
every reader and writer of words here, and through the screens' own (`web/src/lib/ordinary-words.test.ts`)."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime, time
from pathlib import Path

from engine import add_todo
from engine.clock import clock_time, is_clock_12
from engine.id_words import ids_in, prefixes, reword
from engine.moments import localize
from engine.today import zone
from engine.todo_title import read_title
from engine.written_dates import day_words, plain_dates
from tests.test_add_todo import api, data, pm_of, undo_all  # noqa: F401

SHARED = Path(__file__).parent / "shared"
FORMAT = "%a, %b %d"


def shared(name: str) -> list[dict]:
    return json.loads((SHARED / name).read_text(encoding="utf-8"))


WORDS = shared("ordinary_words.json")


def settings(cfg, **files: dict):
    """The same settings with these values changed, by file."""
    return replace(cfg, files={**cfg.files, **{n: cfg.files[n].model_copy(update=v) for n, v in files.items()}})


def at(store, cfg, day: date) -> None:
    stamp = datetime(day.year, day.month, day.day, 12, tzinfo=zone(cfg)).astimezone(UTC).isoformat()
    store.clock = lambda: stamp


def test_ordinary_titles_are_read_as_they_are_meant(api):  # noqa: F811
    """On Monday 2026-11-02: the title to save, the day and the repeat of each; words that say no day of their own are
    left as typed, and words that clearly mean a day nobody can read are named."""
    client, _, _ = api
    wrong = []
    for row in WORDS:
        got = client.post("/api/todos/title", json={"text": row["text"]}).json()
        want = {"title": row.get("title", row["text"]), "day": row.get("day"), "repeat": row.get("repeat", "")}
        want["status"] = "ok" if row.get("day") else "unread" if row.get("unread") else "none"
        if row.get("unread"):
            want["phrase"] = row["unread"]
        if {k: got[k] for k in want} != want:
            wrong.append((row["text"], got, want))
        # Nothing typed is lost: what isn't in the title is the phrase that was read.
        assert got["title"] == row["text"] or f"{got['title']} {got['phrase']}" == row["text"]
    assert wrong == []


def test_a_repeat_in_a_title_makes_the_repeat_the_form_makes(api):  # noqa: F811
    client, store, cfg = api
    for text in ("Clean the house every Friday", "Pay rent each 1st"):
        read = client.post("/api/todos/title", json={"text": text}).json()
        body = {"text": read["title"], "owners": [pm_of(cfg)], "repeat": read["repeat"]}
        made = client.post("/api/todos", json=body).json()
        kept = data(store, made["action"])
        assert kept["text"] == read["title"]
        assert kept["due"] == read["day"]
        assert kept["repeat"]["phrase"] == read["repeat"]
        undo_all(client, made)


def test_a_day_with_no_year_is_the_one_a_reader_takes(api):  # noqa: F811
    """The same table the date box is read with (`web/src/lib/date-input.test.ts`)."""
    _, store, cfg = api
    for language in ("en-US", "en-GB"):
        spoken = settings(cfg, workspace={"language": language})
        for row in shared("days_without_a_year.json"):
            at(store, cfg, date.fromisoformat(row["today"]))
            for text in row[language]:
                read = add_todo.read_day(store, spoken, text)
                assert (read.status, str(read.day)) == ("ok", row["day"]), (language, row["today"], text)


def test_a_time_typed_with_no_am_or_pm_follows_the_persons_clock(api):  # noqa: F811
    """The same table the time box is read with; the title keeps the time, since a due day can't."""
    client, store, cfg = api
    as_text = lambda found: found.strftime("%H:%M") if found else None  # noqa: E731
    for row in shared("typed_times.json"):
        assert as_text(clock_time(row["typed"], True)) == row["clock_12"], row
        assert as_text(clock_time(row["typed"], False)) == row["clock_24"], row

    def on(clock: str, language: str = "en-US"):
        return settings(cfg, ui={"time_format": clock}, workspace={"language": language})

    assert is_clock_12(on("12h")) and is_clock_12(on("auto"))
    assert not is_clock_12(on("24h")) and not is_clock_12(on("auto", "en-GB"))
    title = "Call Sam on Friday at 3"
    assert read_title(store, on("12h"), title).time == time(15)
    assert read_title(store, on("24h"), title).time == time(3)
    assert read_title(store, on("12h"), title).title == title


def test_a_language_the_rules_dont_read_leaves_the_title_as_typed(api):  # noqa: F811
    _, store, cfg = api
    other = settings(cfg, workspace={"language": "de-DE"})
    assert read_title(store, other, "Send the headcount by Friday").title == "Send the headcount by Friday"
    assert read_title(store, other, "Send the headcount by Friday").status == "none"


def test_the_engine_writes_a_persons_words_as_they_were_written(api):  # noqa: F811
    """No code, file name, minus sign or date inside a name is changed by what writes a message or a label."""
    _, store, cfg = api
    view = store.read()
    by_prefix = prefixes(store.plugins.records)
    for text in (row["text"] for row in WORDS if not row["text"].endswith("due 2026-11-12")):
        assert plain_dates(text, FORMAT) == text
        assert localize(text, cfg) == text
        assert ids_in(text, view, by_prefix) == [] and reword(text, view, by_prefix) == text


def test_a_day_in_another_year_says_its_year():
    now = date(2026, 12, 23)
    assert day_words(date(2026, 12, 30), FORMAT, now) == "Wed, Dec 30"
    assert day_words(date(2027, 1, 5), FORMAT, now) == "Tue, Jan 5, 2027"
    assert day_words(date(2024, 11, 2), FORMAT, now) == "Sat, Nov 2, 2024"
    assert day_words(date(2029, 6, 1), "%b %d, %Y", now) == "Jun 1, 2029"
    assert day_words(date(2029, 6, 1), "%m/%d", now) == "06/1/2029"
    assert plain_dates("Pay it by 2027-01-05.", FORMAT, now) == "Pay it by Tue, Jan 5, 2027."


def test_a_day_before_its_month_is_never_a_time_and_a_time_before_a_weekday_still_is(api):  # noqa: F811
    """ "By 5 Jan" says January 5, whatever the clock (S-2576)."""
    _, store, cfg = api
    at(store, cfg, date(2026, 11, 2))
    months = [
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ]
    twelve, day_clock = (settings(cfg, ui={"time_format": clock}) for clock in ("12h", "24h"))
    wrong = []
    for there in (twelve, day_clock):
        for number, month in enumerate(months, start=1):
            for name in (month, month[:3], month[:3].lower()):
                for lead in ("by", "before", "at", "around"):
                    for day in range(1, 13):
                        said = read_title(store, there, f"Renew the passport {lead} {day} {name}")
                        want = add_todo.resolve_day(store, there, f"{month} {day}").start  # with the year it means
                        assert (want.month, want.day) == (number, day)
                        if lead == "before":  # the day before it, in the year that day means
                            want = date.fromordinal(want.toordinal() - 1).replace(year=said.day.year)
                        if said.time is not None or said.day != want:
                            wrong.append((lead, day, name, said.day, said.time))
    assert wrong == []
    # A bare number before anything else is still the time it is said as, and so is one with its mark or its minutes.
    for words, hour, minute in (("by 5 Friday", 17, 0), ("at 5pm 6 Nov", 17, 0), ("at 2:30 Jan 5", 14, 30)):
        said = read_title(store, twelve, f"Call the bank {words}")
        assert (said.status, said.time) == ("ok", time(hour, minute)), words
