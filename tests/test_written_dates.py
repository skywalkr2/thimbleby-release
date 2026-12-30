"""A message to someone else says dates as the date format writes them, with no zero before the day and never as
year-month-day, in the to-do's own words too."""

from datetime import UTC, date, datetime

from engine.written_dates import day_words, plain_dates

FORMAT = "%a, %b %d"


def test_a_day_has_no_zero_before_the_day_of_the_month():
    assert day_words(date(2026, 11, 7), FORMAT) == "Sat, Nov 7"
    assert day_words(date(2026, 11, 17), FORMAT) == "Tue, Nov 17"
    assert day_words(date(2026, 11, 3), "%d/%m/%Y") == "3/11/2026"
    assert day_words(date(2026, 11, 3), "100%% on %b %d") == "100% on Nov 3"


def test_every_year_month_day_in_a_text_is_written_in_the_format():
    text = "Lend us the trailer on 2026-11-07 and send the list by 2026-11-02."
    assert plain_dates(text, FORMAT) == "Lend us the trailer on Sat, Nov 7 and send the list by Mon, Nov 2."


def test_what_is_not_a_date_is_left_as_written():
    assert (
        plain_dates("Version 12026-11-072 and 2026-13-45 and 2026-11", FORMAT)
        == "Version 12026-11-072 and 2026-13-45 and 2026-11"
    )


def test_a_message_built_from_followups_names_dates_in_words(tmp_path):
    from engine import followups, secrets_kept
    from engine.config.schema import LanguageFile, UiFile
    from engine.storage import Store

    class Words:
        greeting = "Hi {first_name},"
        actions_heading = "To-dos with you:"
        closing = "Thanks!"
        date_format = FORMAT

    class Cfg:
        ui = UiFile()

        class language:
            messages = Words()
            secrets = LanguageFile().secrets
            due_number_words = LanguageFile().due_number_words

    class People:
        @staticmethod
        def first_name(_person):
            return "Sam"

    section = followups.Section(
        person="p",
        name="Sam",
        is_pm=False,
        actions=[
            {
                "to_send": True,
                "text": "Lend us the trailer on 2026-11-07.",
                "to_them": "Lend us the trailer on 2026-11-07.",
                "project_name": None,
                "due": "2026-11-07",
                "links": [],
            }
        ],
    )
    store = Store(tmp_path / "s.db")
    message = followups.compose(section, Cfg(), People(), secrets_kept.door(store, Cfg()))
    store.close()
    assert "- Lend us the trailer on Sat, Nov 7. (due Sat, Nov 7)" in message
    assert "2026-" not in message and "Action items" not in message


def test_every_engine_line_that_names_a_day_of_another_year_says_the_year(monkeypatch):
    """A message, a pause and a day off name a day by the one rule: its year is said when it isn't this one."""
    from types import SimpleNamespace

    from engine import days_off, written_dates
    from engine.ai.pauses import when_text

    cfg = SimpleNamespace(
        workspace=SimpleNamespace(timezone="UTC", user=SimpleNamespace(timezone="UTC")),
        language=SimpleNamespace(messages=SimpleNamespace(date_format=FORMAT)),
    )
    monkeypatch.setattr("engine.ai.pauses.zone", lambda _cfg: UTC)
    now = datetime(2026, 12, 31, 20, tzinfo=UTC)
    assert when_text(cfg, datetime(2027, 1, 1, 9, tzinfo=UTC), now) == "Fri, Jan 01, 2027 at 9:00 am"
    assert when_text(cfg, datetime(2026, 12, 30, 9, tzinfo=UTC), now) == "Wed, Dec 30 at 9:00 am"

    monkeypatch.setattr(written_dates, "present_day", lambda: now.date())
    assert plain_dates("Return it by 2027-01-05", FORMAT) == "Return it by Tue, Jan 5, 2027"
    monkeypatch.setattr(days_off, "kinds", lambda *_a: [("2027-01-04", "own", "vacation")])
    assert "Mon 1/4/2027" in days_off.off_on(None, cfg, "p", date(2027, 1, 4), "Sam")
    monkeypatch.setattr(days_off, "kinds", lambda *_a: [("2026-12-28", "own", "vacation")])
    assert "Mon 12/28 " in days_off.off_on(None, cfg, "p", date(2026, 12, 28), "Sam")
