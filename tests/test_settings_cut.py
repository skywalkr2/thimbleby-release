"""The Settings cut (design 7.9): few settings on screen, each on a page or under a topic, labelled in plain words; the
rest kept in files with their key, schema and default; merged settings follow the one the screen shows; what the app can
work out it works out; a value setup wrote reads as set up."""

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine import settings
from engine.config import levels, load_config
from engine.config.schema import FILES
from engine.config.yaml_edit import set_key
from engine.own_accounts import own_names
from engine.workspace import init_workspace
from tests.test_setup import client, make

WORDING = json.loads((Path(__file__).resolve().parents[1] / "web" / "src" / "wording" / "en.json").read_text("utf-8"))
#: What a label or a heading never names: a code prefix, an id, a key or a word of the files.
FILE_WORDS = re.compile(r"^Ui |^Watch |^Steward |PRJ-|PER-|tasks\.|json|tier")
MOST_LABEL = 60
#: A code-like id in a hint: a word, a colon, then what it means ("ai: ...", "env:NAME"); a time or an address is not.
CODE_ID = re.compile(r"\b[A-Za-z_]+:(?!//)")
#: Words a "Just me" person never sees on a screen, in any case and in compounds such as the one for the data's home.
JUST_ME_WORDS = re.compile(r"\b(work|project|stage|organization|owner|template)s?\b", re.I)
PAGES = {"you", "ai", "today", "backups", "appearance", "business"}


@pytest.fixture
def chosen(tmp_path):
    """The settings of a workspace as `init_workspace` makes it, once these values are chosen in its files."""
    ws = init_workspace(tmp_path / "ws", git=False)
    fresh = {path: path.read_text("utf-8") for path in ws.config_dir.glob("*.yaml")}

    def read(**values):
        for path, text in fresh.items():
            path.write_text(text, "utf-8")
        for key, value in values.items():
            name, *path = key.split("__")
            file = ws.config_dir / f"{name}.yaml"
            file.write_text(set_key(file.read_text("utf-8"), path, value), "utf-8")
        return load_config(ws.config_dir, env={})

    return read


def _shown():
    """Every setting the forms are given, in the order the app sends them."""
    return settings.describe(load_config(None, env={}))


# ---- the walk: how many, and where ---------------------------------------------------------------


def _rows(items, page, more=False):
    """What a person counts on a page: one row for each setting, except that the settings of one merged row (working
    hours, the brief's times) are one, plus the rows that edit a record instead of a setting. `more` counts the settings
    in the page's closed "More settings" fold (the advanced ones) instead of the ones shown at once."""
    keys = [s.key for s in items if s.page == page and s.advanced == more]
    merged = {key for row in levels.MERGED_ROWS.values() for key in row}
    return (
        len([k for k in keys if k not in merged])
        + len([first for first, row in levels.MERGED_ROWS.items() if set(row) <= set(keys)])
        + (len(levels.RECORD_ROWS.get(page, ())) if not more else 0)
    )


#: The most settings a Settings page shows at first; the rest are under its folded "More settings" (S-0538).
MOST_SHOWN_PER_PAGE = 7

#: Where the settings of a feature live, by the front of their key: the pages or topics of Advanced they may sit on.
#: A setting that changes only one feature lives where that feature lives, so a feature's own
#: settings never crowd another page: a setting with one of these fronts anywhere else fails.
FEATURE_HOMES: dict[str, set[str]] = {
    "watch.": {"mail"},
    "steward.meetings.": {"meetings"},
    "steward.capacity.": {"meetings"},
    "steward.clashes.": {"meetings"},
    "steward.dates.": {"meetings"},
    "dispatch.knowledge.": {"learns"},
    "storage.backups.": {"backups"},
    "storage.sync.": {"backups"},
    "ai.": {"ai"},
}


def _home(s) -> str:
    """The page of a setting, or its topic when it is in a fold or under Advanced."""
    return s.topic or s.page


def test_each_settings_page_shows_at_most_seven_at_first_and_the_rest_wait_under_more_settings():
    """The per-page guard that replaces the total cap: what a person counts on one page, not across Settings."""
    shown = _shown()
    counts = {page: _rows(shown, page) for page in PAGES}
    assert {page: n for page, n in counts.items() if n > MOST_SHOWN_PER_PAGE} == {}, counts
    # Each page's rarely changed settings are in its own "More settings" fold, which has a topic; Advanced holds the
    # topics with no page, and nothing there is shown at first.
    assert {s.topic for s in shown if s.advanced and s.page} == set(levels.TOPICS)
    assert all(s.topic is None for s in shown if s.page in PAGES and not s.advanced)
    assert all(s.topic for s in shown if s.advanced and s.page)
    # A topic with a page of its own sits on that page, and only a topic with none is listed under Advanced.
    assert {s.topic for s in shown if s.page == "advanced"} == set(levels.TOPICS) - set(levels.TOPIC_PAGES)
    for topic, page in levels.TOPIC_PAGES.items():
        assert {s.page for s in shown if s.topic == topic} == {page}, topic


def test_a_setting_that_changes_only_one_feature_lives_where_that_feature_lives():
    """The first rule: a feature's settings are with the feature, never on a page of another one (reading mail is not a
    notice, so how often it is read is under Mail and not on Today)."""
    misplaced = {
        s.key: _home(s)
        for s in _shown()
        for front, homes in FEATURE_HOMES.items()
        if s.key.startswith(front) and s.page is not None and _home(s) not in homes and s.key not in levels.OWN_PART
    }
    assert misplaced == {}
    shown = {s.key: s for s in _shown()}
    for key in ("watch.mail_read_minutes", "watch.calendar_read_minutes"):
        assert shown[key].page != "today" and shown[key].topic == "mail", key


def test_search_lists_every_shown_setting_wherever_it_lives_with_its_page_and_topic():
    """The third rule's server side: every setting a person can reach is in the list the screen searches, with the
    page and the topic that tell it where to open; the screen's search is tested in `Settings.test.tsx`."""
    shown = _shown()
    keys = [s.key for s in shown if s.page is not None]
    assert len(keys) == len(set(keys))
    for s in shown:
        if s.page is None:
            continue
        assert s.description.strip(), s.key
        assert s.page in PAGES | {"advanced"}, s.key
        assert (s.topic is not None) == s.advanced, s.key


def test_working_hours_the_brief_times_quiet_hours_and_where_reminders_go_are_one_row_each_and_keep_their_keys():
    shown = {s.key: s for s in _shown()}
    assert levels.MERGED_ROWS == {
        "steward.reminders.working_first_day": (
            "steward.reminders.working_first_day",
            "steward.reminders.working_last_day",
            "steward.reminders.working_start",
            "steward.reminders.working_end",
        ),
        "steward.brief.morning_from": (
            "steward.brief.morning_from",
            "steward.brief.evening_from",
            "steward.brief.weekly_day",
        ),
        "steward.reminders.where": ("steward.reminders.where", "steward.reminders.where_account"),
        "steward.reminders.quiet_start": ("steward.reminders.quiet_start", "steward.reminders.quiet_end"),
        "watch.mail_read_minutes": ("watch.mail_read_minutes", "watch.calendar_read_minutes"),
    }
    for first, row in levels.MERGED_ROWS.items():
        # The settings of a row sit together, in order, on one page or topic, and each is still a setting of its own.
        places = {(shown[k].page, shown[k].topic) for k in row}
        assert len(places) == 1, first
        order = [s.key for s in _shown() if s.key in row]
        assert order == list(row)
        assert all(shown[k].editable for k in row)


def test_one_notices_switch_stands_for_the_notice_and_the_browser_and_both_stay_settable_in_files():
    shown = {s.key: s for s in _shown()}
    assert "ui.notifications.enabled" in shown and "ui.notifications.browser" not in shown
    assert "ui.notifications.browser" in levels.FILES_ONLY
    cfg = load_config(None, env={"COCKPIT__UI__NOTIFICATIONS__BROWSER": "false"})
    assert cfg.ui.notifications.browser is False and cfg.sources["ui.notifications.browser"] == "env"


def test_the_fields_that_have_a_home_now_are_listed_for_it_and_no_longer_only_in_files():
    shown = {s.key: s for s in _shown()}
    placed = (
        "workspace.plugins.catalog.enabled",
        "workspace.plugins.catalog.shipped_feed",
        "workspace.plugins.catalog.feeds",
        "workspace.plugins.catalog.release_tokens",
        "language.messages.greeting",
        "language.messages.closing",
        "language.known_terms",
    )
    for key in placed:
        assert key in levels.OWN_PART and key not in levels.FILES_ONLY, key
        # Listed for the screen that edits it, saved through the settings, and never a row of a page of its own.
        assert shown[key].page is None and shown[key].editable, key
    # The shipped word list is the program's, not the person's: it stays in files.
    assert "language.known_terms_shipped" in levels.FILES_ONLY


def test_a_setting_is_basic_or_advanced_or_a_part_of_a_screen_or_kept_in_files():
    shown = {s.key: s for s in _shown()}
    assert {s.page for s in shown.values() if s.page} <= PAGES | {"advanced"}
    for key in levels.OWN_PART:
        assert shown[key].page is None, key
    # What is kept only in files is not listed, whatever its kind.
    assert not set(levels.FILES_ONLY) & set(shown)
    assert all(s.basic == (s.key in levels.BASIC) for s in shown.values())


def _name_of(s):
    """What a row is called on screen: the wording sheet's label, else the first sentence of its description."""
    label = WORDING.get(f"settings.key.{s.key}")
    return (label or s.description.split(". ")[0]).strip().rstrip(".").lower()


def test_no_setting_name_appears_twice_anywhere_in_settings():
    """Every page, its More settings fold and Advanced together: a setting is on one of them, under one name. The
    settings of one merged row (the working hours, the brief's times) are named once, by the row."""
    merged = {key: first for first, row in levels.MERGED_ROWS.items() for key in row}
    names: dict[str, list[str]] = {}
    for s in _shown():
        if s.page is None or s.key in levels.OWN_PART:
            continue
        if s.key in merged and merged[s.key] != s.key:
            continue  # the row sits where its first setting sits, and is named once
        names.setdefault(_name_of(s), []).append(s.key)
    twice = {name: keys for name, keys in names.items() if len(keys) > 1}
    assert twice == {}
    # Each setting is listed once in the whole of Settings: on its page (or its page's fold), or under Advanced.
    keys = [s.key for s in _shown() if s.page is not None]
    assert len(keys) == len(set(keys))


def test_a_topic_that_has_a_page_is_not_a_topic_of_advanced_and_the_words_for_each_side_are_filing():
    assert set(levels.TOPIC_PAGES) <= set(levels.TOPICS)
    advanced = {s.topic for s in _shown() if s.page == "advanced"}
    assert advanced == set(levels.TOPICS) - set(levels.TOPIC_PAGES)
    # The words that mean each side leave the business page for Advanced, Filing.
    placed = {s.key: (s.page, s.topic, s.advanced) for s in _shown()}
    for side in ("personal", "business"):
        assert placed[f"workspace.project.side_words.{side}"] == ("advanced", "filing", True)
    assert WORDING["settings.topic.filing"] == "Filing"


def test_no_setting_on_a_page_names_a_browser():
    """The app opens in its own window: no hint, label or heading that a person reads says "browser"."""
    words = {k: v for k, v in WORDING.items() if k.startswith(("settings.", "notices.", "notify."))}
    shown = {s.key: s.description for s in _shown() if s.page is not None}
    found = {k: v for k, v in {**words, **shown}.items() if re.search(r"\bbrowsers?\b", v, re.I)}
    assert found == {}


def test_you_lists_its_settings_in_the_reviewers_order_after_your_name():
    # Your name (the person's record), then time zone, English spelling, the assistant's name, the workspace's name.
    assert [s.key for s in _shown() if s.page == "you"] == [
        "workspace.user.timezone",
        "workspace.language",
        "workspace.assistant_name",
        "workspace.name",
        "updates.check",
        "updates.include_prereleases",
    ]
    assert levels.RECORD_ROWS["you"] == ("person.full_name",)


def test_the_pages_list_their_settings_in_the_order_the_pages_do():
    shown = [s.key for s in _shown() if s.page in PAGES and not s.advanced]
    assert shown == [k for k in levels.BASIC if k in shown]
    notices = [s.key for s in _shown() if s.page == "today" and not s.advanced]
    assert notices[0] == "ui.notifications.enabled" and notices[-1] == "steward.reminders.where_account"


# ---- labels --------------------------------------------------------------------------------------


def test_every_setting_on_a_page_has_a_short_label_in_plain_words():
    for s in _shown():
        if s.page is None or s.key in levels.OWN_PART:
            continue
        label = WORDING.get(f"settings.key.{s.key}")
        assert label, f"{s.key} has no label in the wording sheet"
        assert len(label) <= MOST_LABEL, label
        assert not FILE_WORDS.search(label), label
        # The label is not the schema's description: the description is the hint.
        assert label != s.description


def test_no_page_or_topic_heading_names_a_code_prefix_or_a_word_of_the_files():
    headings = {key: text for key, text in WORDING.items() if key.startswith(("settings.section.", "settings.topic."))}
    assert set(f"settings.topic.{t}" for t in levels.TOPICS) <= set(headings)
    for key, text in headings.items():
        assert len(text) <= MOST_LABEL and not FILE_WORDS.search(text), (key, text)
    # Each page and topic the app names has its heading.
    for page in PAGES:
        assert f"settings.section.{page}" in WORDING


def test_what_a_choice_offers_has_no_code_word_either():
    for s in _shown():
        if s.page is None or s.type != "choice" or s.choices:
            continue
        for option in s.options:
            text = WORDING.get(f"settings.option.{s.key}.{option}")
            if text is not None:
                assert not FILE_WORDS.search(text), text


def _hints():
    """The settings a person reads a hint for: a row of a page or a topic, other than a secret reference (its own box
    explains the forms a reference takes, and the wording check exempts it) and the business page (shown only to a
    person with a business)."""
    return [s for s in _shown() if s.page and s.page != "business" and not s.secret and s.key not in levels.OWN_PART]


def test_a_hint_names_no_code_like_id_and_no_word_of_the_files():
    for s in _hints():
        assert not CODE_ID.search(s.description), f"{s.key}: {s.description}"
        assert not FILE_WORDS.search(s.description), f"{s.key}: {s.description}"


def test_a_hint_never_says_work_project_stage_organization_owner_or_template():
    for s in _hints():
        found = JUST_ME_WORDS.search(s.description)
        assert not found, f"{s.key} says {found.group(0)!r}: {s.description}"


# ---- what leaves the screen keeps its key, schema and default ------------------------------------


def _model_field(key):
    model = FILES[key.split(".")[0]]
    for part in key.split(".")[1:-1]:
        model = settings._model_of(model.model_fields[part].annotation)
    return model.model_fields[key.split(".")[-1]]


def test_a_setting_kept_in_files_keeps_its_key_a_description_and_a_default():
    for key in levels.FILES_ONLY:
        field = _model_field(key)
        assert field.description, f"{key} has no description"
        assert field.default is not None or field.default_factory is not None or field.is_required() is False, key


def test_a_setting_kept_in_files_is_still_set_by_a_flag_and_read_back():
    cfg = load_config(None, env={}, flags={"ui.followups.undated_after_days": 30, "language.holiday_calendar": "en-GB"})
    assert cfg.ui.followups.undated_after_days == 30
    assert cfg.sources["ui.followups.undated_after_days"] == "flag"
    assert cfg.language.holiday_calendar == "en-GB"


# ---- merged settings follow the one the screen shows ---------------------------------------------


def test_quiet_hours_are_asked_once_and_the_notices_follow_them_unless_a_file_sets_them(chosen):
    shown = {s.key for s in _shown()}
    assert "steward.reminders.quiet_start" in shown and "ui.notifications.quiet_hours.start" not in shown
    cfg = chosen(steward__reminders__quiet_start="22:30", steward__reminders__quiet_end="06:15")
    assert (cfg.ui.notifications.quiet_hours.start, cfg.ui.notifications.quiet_hours.end) == ("22:30", "06:15")
    # A notice's own quiet hours, set by a file or a flag, are left as set.
    own = chosen(steward__reminders__quiet_start="22:30", ui__notifications__quiet_hours__start="23:45")
    assert own.ui.notifications.quiet_hours.start == "23:45" and own.steward.reminders.quiet_start == "22:30"
    # Until the one on screen is set, each keeps its own default.
    plain = chosen()
    assert plain.ui.notifications.quiet_hours.start == FILES["ui"]().notifications.quiet_hours.start


def test_one_snooze_list_is_shown_and_the_snooze_of_a_suggestion_follows_it(chosen):
    shown = {s.key for s in _shown()}
    assert "steward.people.snooze_days" in shown and "steward.patterns.snooze_days" not in shown
    cfg = chosen(steward__people__snooze_days=[2, 5, 30])
    assert cfg.steward.patterns.snooze_days == 5
    short = chosen(steward__people__snooze_days=[10, 20])
    assert short.steward.patterns.snooze_days == 10
    own = chosen(steward__people__snooze_days=[2, 5], steward__patterns__snooze_days=3)
    assert own.steward.patterns.snooze_days == 3
    assert chosen().steward.patterns.snooze_days == FILES["steward"]().patterns.snooze_days


def test_one_chase_after_n_days_is_shown_and_the_other_waits_with_no_answer_follow_it_unless_a_file_sets_them(chosen):
    shown = {s.key for s in _shown()}
    assert "ui.followups.question_after_days" in shown
    for follower in (
        "ui.followups.action_due_within_days",
        "ui.followups.undated_after_days",
        "steward.people.quiet_promise_days",
    ):
        assert follower not in shown
    cfg = chosen(ui__followups__question_after_days=3)
    assert cfg.ui.followups.undated_after_days == 3
    assert cfg.steward.people.quiet_promise_days == 3
    # How near its due date something is chased counts days before a day, not days with no answer: it stays as it is.
    assert cfg.ui.followups.action_due_within_days == FILES["ui"]().followups.action_due_within_days
    own = chosen(ui__followups__question_after_days=3, ui__followups__undated_after_days=21)
    assert own.ui.followups.undated_after_days == 21 and own.steward.people.quiet_promise_days == 3
    # Until the one on screen is set, each chase keeps its own default.
    plain = chosen()
    assert plain.ui.followups.undated_after_days == FILES["ui"]().followups.undated_after_days


# ---- what the app works out ----------------------------------------------------------------------


def test_dates_are_written_the_way_the_language_writes_them_unless_a_file_says_otherwise(chosen):
    us = chosen()
    assert us.language.messages.date_format == FILES["language"]().messages.date_format
    gb = chosen(workspace__language="en-GB")
    assert gb.language.messages.date_format == "%a, %d %b"
    assert gb.language.messages.date_time_format == "%a, %d %b %Y, %H:%M"
    own = chosen(workspace__language="en-GB", language__messages__date_format="%d.%m.%y")
    assert own.language.messages.date_format == "%d.%m.%y"


def test_the_holiday_calendar_follows_the_time_zone_unless_a_file_names_one(chosen):
    london = chosen(workspace__user__timezone="Europe/London")
    assert london.language.holiday_calendar == "en-GB"
    chicago = chosen(workspace__user__timezone="America/Chicago")
    assert chicago.language.holiday_calendar == "en-US"
    indiana = chosen(workspace__user__timezone="America/Indiana/Knox")
    assert indiana.language.holiday_calendar == "en-US"
    # A zone the shipped calendars don't cover leaves the language's own calendar.
    other = chosen(workspace__user__timezone="Asia/Tokyo")
    assert other.language.holiday_calendar is None
    own = chosen(workspace__user__timezone="Europe/London", language__holiday_calendar="en-US")
    assert own.language.holiday_calendar == "en-US"


def test_the_persons_own_addresses_are_learned_from_the_accounts_they_signed_in_with():
    def cfg(accounts, sources):
        return SimpleNamespace(
            workspace=SimpleNamespace(user=SimpleNamespace(accounts=accounts)),
            watch=SimpleNamespace(sources=[SimpleNamespace(account=a) for a in sources]),
        )

    assert own_names(cfg([], ["ada@example.com", None, "work@example.com"])) == ["ada@example.com", "work@example.com"]
    # What a person set stays, and the same address from both is one.
    assert own_names(cfg(["Ada L", "Ada@Example.com"], ["ada@example.com"])) == ["Ada L", "Ada@Example.com"]
    assert own_names(cfg([], [])) == []


# ---- a value setup wrote is set up, not changed --------------------------------------------------


def _item(c, api, key):
    return next(i for i in c.get(f"{api}/settings").json()["items"] if i["key"] == key)


def test_a_value_setup_wrote_reads_as_set_up_until_the_person_changes_it(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    fp = c.get(f"{api}/settings").json()["fingerprint"]
    done = c.post(
        f"{api}/settings", json={"changes": {"workspace.name": "Orchard Press"}, "fingerprint": fp, "by_setup": True}
    )
    assert done.status_code == 200, done.text
    item = _item(c, api, "workspace.name")
    assert item["value"] == "Orchard Press" and item["by_setup"] is True
    # The person's own save of another value is theirs.
    own = c.post(
        f"{api}/settings",
        json={"changes": {"workspace.name": "Orchard Studio"}, "fingerprint": done.json()["fingerprint"]},
    )
    assert own.status_code == 200, own.text
    assert _item(c, api, "workspace.name")["by_setup"] is False
    # A value the person saved without setup was never set up.
    other = c.post(
        f"{api}/settings", json={"changes": {"workspace.language": "en-GB"}, "fingerprint": own.json()["fingerprint"]}
    )
    assert other.status_code == 200, other.text
    assert _item(c, api, "workspace.language")["by_setup"] is False


def test_a_value_setup_wrote_stops_reading_as_set_up_when_the_file_changes_underneath(tmp_path):
    from engine.config.yaml_edit import set_key

    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    fp = c.get(f"{api}/settings").json()["fingerprint"]
    done = c.post(
        f"{api}/settings", json={"changes": {"workspace.name": "Orchard Press"}, "fingerprint": fp, "by_setup": True}
    )
    assert done.status_code == 200, done.text
    target = ws.config_dir / "workspace.yaml"
    target.write_text(set_key(target.read_text("utf-8"), ["name"], "Edited in the file"), encoding="utf-8")
    assert _item(c, api, "workspace.name")["by_setup"] is False


def test_putting_a_value_setup_wrote_back_to_its_default_is_no_longer_set_up(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    fp = c.get(f"{api}/settings").json()["fingerprint"]
    done = c.post(
        f"{api}/settings", json={"changes": {"workspace.name": "Orchard Press"}, "fingerprint": fp, "by_setup": True}
    )
    reset = c.post(f"{api}/settings", json={"reset": ["workspace.name"], "fingerprint": done.json()["fingerprint"]})
    assert reset.status_code == 200, reset.text
    assert _item(c, api, "workspace.name")["by_setup"] is False


# ---- the fields that moved to a screen are saved from it -------------------------------------------


def test_the_message_style_the_glossary_and_the_catalog_fields_are_saved_through_the_settings(tmp_path):
    ws, cfg, store = make(tmp_path)
    c, api = client(ws, cfg, store)
    fp = c.get(f"{api}/settings").json()["fingerprint"]
    changes = {
        "language.messages.greeting": "Hello {first_name},",
        "language.messages.closing": "Best,",
        "language.known_terms": ["acme", "zed"],
        "workspace.plugins.catalog.enabled": False,
        "workspace.plugins.catalog.shipped_feed": False,
        "workspace.plugins.catalog.feeds": ["https" + "://catalog.example.com/packs.yaml"],
        "workspace.plugins.catalog.release_tokens": {"packs.example.com": "env:PACK_READ_TOKEN"},
    }
    done = c.post(f"{api}/settings", json={"changes": changes, "fingerprint": fp})
    assert done.status_code == 200, done.text
    now = {i["key"]: i["value"] for i in c.get(f"{api}/settings").json()["items"]}
    for key, value in changes.items():
        assert now[key] == value, key
    # A token is only ever a reference to where it is kept.
    fp = done.json()["fingerprint"]
    refused = c.post(
        f"{api}/settings",
        json={
            "changes": {"workspace.plugins.catalog.release_tokens": {"packs.example.com": "abc123"}},
            "fingerprint": fp,
        },
    )
    assert refused.status_code in (400, 422), refused.text


def test_the_time_zones_offered_are_places_a_person_knows_with_no_aliases_or_legacy_names():
    from engine.settings import _time_zones

    zones = _time_zones()
    # One name for each place: the aliases and legacy names the data also carries are not offered.
    for wanted in ("America/Los_Angeles", "Asia/Kolkata", "Europe/London", "Australia/Sydney", "UTC"):
        assert wanted in zones
    for alias in ("US/Pacific", "Asia/Calcutta", "Canada/Eastern", "Etc/GMT+8", "EST5EDT", "Zulu", "localtime"):
        assert alias not in zones
    assert zones == sorted(set(zones))
    assert 300 < len(zones) < 500
