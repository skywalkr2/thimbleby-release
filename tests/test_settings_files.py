"""What a workspace's settings files hold (design 4.0): only what was chosen is a value, every other setting is shown
with its description and default as comments. Every test starts from a workspace made by `init_workspace`, as the
installed app makes it."""

from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import BaseModel

from api.app import create_app
from engine import days_off, settings
from engine.config import FILES, automatic, load_config
from engine.config.yaml_edit import comment_defaults, remove_key, set_key
from engine.storage import Store
from engine.worker import is_live
from engine.workspace import init_workspace


@pytest.fixture
def ws(tmp_path):
    return init_workspace(tmp_path / "ws", git=False)


def text_of(ws, name: str) -> str:
    return (ws.config_dir / f"{name}.yaml").read_text(encoding="utf-8")


def values_in(ws, name: str) -> dict:
    return yaml.safe_load(text_of(ws, name))


def save(ws, changes=None, reset=None, allow=()):
    store = Store(ws.db_path)
    try:
        return settings.save(
            ws,
            load_config(ws.config_dir, env={}),
            store,
            changes=changes or {},
            reset=reset or [],
            read_fingerprint=settings.fingerprint(ws.config_dir),
            env={},
            allow=allow,
        )
    finally:
        store.close()


def choose(ws, changes) -> None:
    """A choice no form lists, made by a step that may."""
    save(ws, changes, allow=tuple(changes))


def undo(ws, saved) -> None:
    """The Undo of a save, as the screen sends it (`undoBody` in web/src/lib/settings.ts)."""
    save(
        ws,
        {c["key"]: c["before"] for c in saved.changes if not c["was_default"]},
        [c["key"] for c in saved.changes if c["was_default"]],
    )


def with_every_default(name: str, values: BaseModel | None = None) -> str:
    """The file as an earlier version wrote it: every setting's default as a value."""

    def lines(instance: BaseModel, pad: str) -> list[str]:
        out = []
        plain = instance.model_dump(mode="json")
        for key, info in type(instance).model_fields.items():
            value = getattr(instance, key)
            if info.description:
                out.append(f"{pad}# {info.description}")
            if isinstance(value, BaseModel):
                out += [f"{pad}{key}:", *lines(value, pad + "  ")]
            elif isinstance(plain[key], (dict, list)) and plain[key]:
                dumped = yaml.safe_dump({key: plain[key]}, sort_keys=False, default_flow_style=None)
                out += [pad + line for line in dumped.rstrip("\n").splitlines()]
            else:
                out.append(f"{pad}{key}: {json.dumps(plain[key], ensure_ascii=False)}")
        return out

    first = f"# {name}.yaml: every key has a default; delete a key to go back to it."
    return "\n".join([first, *lines(values or FILES[name](), "")]) + "\n"


@pytest.fixture
def older(ws):
    """A workspace made before: the same choices, in files that hold every default as a value."""
    cfg = load_config(ws.config_dir, env={})
    for name in FILES:
        (ws.config_dir / f"{name}.yaml").write_text(with_every_default(name, cfg.files[name]), encoding="utf-8")
    return ws


def start(ws):
    """Start the app on the workspace as `thimbleby serve` does; returns the settings it runs with."""
    cfg = load_config(ws.config_dir, env={})
    with TestClient(create_app(ws, cfg, "t", start_worker=False)):
        pass
    return cfg


# ---- a new workspace -----------------------------------------------------------------------------------------------


def test_a_new_workspaces_files_hold_no_default_as_a_value(ws):
    cfg = load_config(ws.config_dir, env={})
    defaults = {k: v for k, v, _ in load_config(None, env={}).flat()}
    chosen = {k for k, _, layer in cfg.flat() if layer == "file" and not k.endswith(".version")}
    assert chosen  # the Personal project the app made
    assert [k for k in sorted(chosen) if k in defaults and cfg.value(k) == defaults[k]] == []
    assert set(chosen) == {"workspace.project.personal"}


@pytest.mark.parametrize("name", list(FILES))
def test_a_new_file_shows_every_setting_with_its_description_and_default(ws, name):
    text = text_of(ws, name)

    def described(model: BaseModel) -> None:
        for key, info in type(model).model_fields.items():
            assert re.search(rf"^ *#?{key}:", text, re.M), key
            assert not info.description or f"# {info.description}" in text
            if isinstance(inner := getattr(model, key), BaseModel):
                described(inner)

    described(FILES[name]())
    # Taking the # away from every default gives a file that reads as the defaults: what is shown is right.
    body = [line for line in text.splitlines() if not re.match(r" *# ", line) or re.match(r" *#  ", line)]
    names = [line for line in body if not re.match(r" *[a-z_]+: .*", line) or "version" in line]
    shown = yaml.safe_load("\n".join(re.sub(r"^( *)#", r"\1", line) for line in names))
    assert FILES[name].model_validate(shown) == FILES[name]()


def test_a_saved_value_stands_beside_its_comment_and_undo_leaves_the_file_as_it_was(ws):
    before = text_of(ws, "ui")
    saved = save(ws, {"ui.followups.question_after_days": 9, "ui.theme": "dark"})
    lines = text_of(ws, "ui").splitlines()
    at = lines.index("  question_after_days: 9")
    assert re.fullmatch(r"  #question_after_days: \d+", lines[at - 1]) and lines[at - 2].startswith("  # ")
    assert values_in(ws, "ui") == {"version": 1, "followups": {"question_after_days": 9}, "theme": "dark"}
    undo(ws, saved)
    assert text_of(ws, "ui") == before


def test_back_to_the_default_takes_the_value_away_and_keeps_what_the_file_says_about_it(ws):
    before = text_of(ws, "workspace")
    save(ws, {"workspace.user.timezone": "Europe/London"})
    save(ws, {"workspace.user.timezone": "Europe/Paris"})
    save(ws, reset=["workspace.user.timezone"])
    assert text_of(ws, "workspace") == before


def test_a_list_and_a_map_entry_are_set_and_taken_away_beside_their_defaults(ws):
    for name in ("ai", "language", "checks", "steward"):
        before = text_of(ws, name)
        path, value = {
            "ai": (["providers", "mine"], {"adapter": "stub", "models": {"default": "x"}}),
            "language": (["known_terms"], ["ETA", "SOW"]),
            "checks": (["lints", "summary-first-person"], "off"),
            "steward": (["people", "snooze_days"], [2, 5]),
        }[name]
        text = set_key(before, path, value)
        held = yaml.safe_load(text)
        for part in path:
            held = held[part]
        assert held == value
        assert [line for line in before.splitlines() if line.lstrip().startswith("# ")] == [
            line for line in text.splitlines() if line.lstrip().startswith("# ")
        ]
        assert remove_key(text, path) == before


def test_a_value_inside_a_one_line_mapping_changes_with_no_other_comment_lost():
    text = "# mine\nversion: 1\n# the limits\nlimits: {day: 1, month: 2}   # in dollars\n# the look\ntheme: dark\n"
    changed = set_key(text, ["limits", "day"], 3)
    assert yaml.safe_load(changed) == {"version": 1, "limits": {"day": 3, "month": 2}, "theme": "dark"}
    assert all(words in changed for words in ("# mine", "# the limits", "# in dollars", "# the look"))
    assert yaml.safe_load(remove_key(changed, ["limits", "day"]))["limits"] == {"month": 2}


# ---- following another setting -------------------------------------------------------------------------------------


def test_the_time_zone_brings_its_holidays_and_the_language_its_dates(ws):
    save(ws, {"workspace.user.timezone": "Europe/London", "workspace.language": "en-GB"})
    cfg = load_config(ws.config_dir, env={})
    assert cfg.language.holiday_calendar == "en-GB"
    christmas = days_off.holidays_off(cfg, None, date(2026, 12, 1), date(2026, 12, 31))
    assert (date(2026, 12, 26), "Boxing Day") in christmas
    assert cfg.language.messages.date_format == "%a, %d %b"
    choose(ws, {"language.holiday_calendar": "en-US"})
    assert load_config(ws.config_dir, env={}).language.holiday_calendar == "en-US"


def test_there_is_one_set_of_quiet_hours(ws):
    save(ws, {"steward.reminders.quiet_start": "22:30", "steward.reminders.quiet_end": "06:15"})
    quiet = load_config(ws.config_dir, env={}).ui.notifications.quiet_hours
    assert (quiet.start, quiet.end) == ("22:30", "06:15")


def test_chase_after_moves_the_waits_with_no_answer_and_never_the_days_before_a_due_date(ws):
    plain = load_config(ws.config_dir, env={})
    save(ws, {"ui.followups.question_after_days": 9})
    cfg = load_config(ws.config_dir, env={})
    assert cfg.ui.followups.undated_after_days == 9 and cfg.steward.people.quiet_promise_days == 9
    assert cfg.ui.followups.action_due_within_days == plain.ui.followups.action_due_within_days


def test_choosing_a_time_zone_or_a_language_asks_for_no_restart(ws):
    was = {k: v for k, v, _ in load_config(ws.config_dir, env={}).flat()}
    save(ws, {"workspace.user.timezone": "Europe/London", "workspace.language": "en-GB"})
    now = {k: v for k, v, _ in load_config(ws.config_dir, env={}).flat()}
    changed = {k for k in now if was.get(k) != now[k]}
    assert {"language.holiday_calendar", "language.messages.date_format"} <= changed
    assert [k for k in changed if not is_live(k)] == []


# ---- a workspace made before ---------------------------------------------------------------------------------------


def test_a_workspace_made_before_keeps_only_what_was_chosen_and_reads_the_same(older):
    save(older, {"ui.theme": "dark"})
    choose(older, {"steward.people.snooze_days": [2, 5]})
    before = load_config(older.config_dir, env={})
    texts = {name: text_of(older, name) for name in FILES}
    running = start(older)
    after = load_config(older.config_dir, env={})
    old, new = ({k: v for k, v, _ in cfg.flat()} for cfg in (before, after))
    assert {k for k in old.keys() | new.keys() if old.get(k) != new.get(k)} == {"steward.patterns.snooze_days"}
    assert {k: v for k, v, _ in running.flat()} == {k: v for k, v, _ in after.flat()}
    assert values_in(older, "ui") == {"version": 1, "theme": "dark"}
    assert values_in(older, "steward") == {"version": 1, "people": {"snooze_days": [2, 5]}}
    kept = list((older.private_dir / "settings-before").glob("*/*.yaml"))
    assert {p.stem: p.read_text(encoding="utf-8") for p in kept} == texts


def test_the_settings_that_follow_another_follow_it_once_the_files_are_cleaned(older):
    save(older, {"workspace.user.timezone": "Europe/London", "ui.followups.question_after_days": 9})
    assert load_config(older.config_dir, env={}).language.holiday_calendar is None  # held back by a written default
    running = start(older)
    for cfg in (running, load_config(older.config_dir, env={})):
        assert cfg.language.holiday_calendar == "en-GB"
        assert cfg.ui.followups.undated_after_days == cfg.steward.people.quiet_promise_days == 9
    assert running.sources.get("language.holiday_calendar") is None


def test_a_default_the_person_chose_stays_chosen(older):
    default = FILES["language"]().messages.date_format
    save(older, {"workspace.language": "en-GB"})
    choose(older, {"language.messages.date_format": default})
    start(older)
    cfg = load_config(older.config_dir, env={})
    assert values_in(older, "language") == {"version": 1, "messages": {"date_format": default}}
    assert cfg.language.messages.date_format == default != cfg.language.messages.date_time_format[: len(default)]


def test_a_choice_put_back_to_the_default_is_no_longer_one(older):
    default = FILES["ui"]().theme
    save(older, {"ui.theme": default})
    save(older, reset=["ui.theme"])
    path = older.config_dir / "ui.yaml"
    path.write_text(set_key(path.read_text(encoding="utf-8"), ["theme"], default), encoding="utf-8")
    start(older)
    assert values_in(older, "ui") == {"version": 1}


def test_the_files_are_cleaned_once(older):
    start(older)
    path = older.config_dir / "ui.yaml"
    default = FILES["ui"]().theme
    path.write_text(set_key(path.read_text(encoding="utf-8"), ["theme"], default), encoding="utf-8")
    texts = {name: text_of(older, name) for name in FILES}
    start(older)
    assert values_in(older, "ui") == {"version": 1, "theme": default}
    assert {name: text_of(older, name) for name in FILES} == texts  # a default written in since is the person's
    assert len(list((older.private_dir / "settings-before").iterdir())) == 1


def test_a_file_that_lost_its_comments_is_cleaned_and_one_written_by_hand_is_not(older):
    path = older.config_dir / "ui.yaml"
    path.write_text(yaml.safe_dump(yaml.safe_load(path.read_text(encoding="utf-8")), sort_keys=False), encoding="utf-8")
    by_hand = "version: 1\nholiday_calendar: en-US\n"
    (older.config_dir / "language.yaml").write_text(by_hand, encoding="utf-8")
    start(older)
    assert values_in(older, "ui") == {"version": 1}
    assert text_of(older, "language") == by_hand


def test_a_check_changed_before_is_the_only_one_the_cleaned_list_names(older):
    path = older.config_dir / "checks.yaml"
    path.write_text(
        set_key(path.read_text(encoding="utf-8"), ["lints", "summary-first-person"], "off"), encoding="utf-8"
    )
    start(older)
    assert values_in(older, "checks") == {"version": 1, "lints": {"summary-first-person": "off"}}


def test_a_setting_kept_under_its_old_name_at_the_default_stops_counting_as_chosen(older):
    path = older.config_dir / "ui.yaml"
    default = FILES["ui"]().followups.question_after_days
    text = remove_key(path.read_text(encoding="utf-8"), ["followups", "question_after_days"])
    path.write_text(set_key(text, ["today", "nudge_after_days"], default), encoding="utf-8")
    start(older)
    cfg = load_config(older.config_dir, env={})
    assert cfg.deprecated == {} and "ui.followups.question_after_days" not in cfg.sources


def test_files_that_cant_be_cleaned_are_left_as_they_were_and_the_app_starts(older, monkeypatch):
    from engine.config import only_chosen

    monkeypatch.setattr(only_chosen, "cleaned", lambda name, text, picked: "version: 1\ntheme: dark\n")
    texts = {name: text_of(older, name) for name in FILES}
    start(older)
    assert {name: text_of(older, name) for name in FILES} == texts


def test_the_kinds_of_suggestion_quieted_by_counting_are_looked_at_once_only(ws, monkeypatch):
    from engine import attention_learning

    store = Store(ws.db_path)
    try:
        cfg = load_config(ws.config_dir, env={})
        monkeypatch.setattr(attention_learning, "_taught", lambda counts, cfg: {"promise": attention_learning.QUIET})
        before = text_of(ws, "steward")
        attention_learning.keep_earlier_choices(ws, store.read(), cfg, datetime.now(UTC))
        assert text_of(ws, "steward") == before and cfg.steward.attention.quieted_kinds == []
    finally:
        store.close()


# ---- values written on one line, and files that can't be cleaned (S-2578) ------------------------------------------


WARNED = "Couldn't take the defaults out"


@pytest.mark.parametrize("name", ["made-up-a", "made-up-b"])
def test_a_sandbox_is_tidied_at_its_first_start_with_nothing_in_the_log(tmp_path, caplog, name):
    template = Path(__file__).resolve().parent / "workspaces" / name
    ws = init_workspace(tmp_path / "ws", template=template, git=False)
    before = load_config(ws.config_dir, env={})
    texts = {path.stem: path.read_text(encoding="utf-8") for path in ws.config_dir.glob("*.yaml")}
    start(ws)
    after = load_config(ws.config_dir, env={})
    old, new = ({k: v for k, v, _ in cfg.flat()} for cfg in (before, after))
    assert {k for k in old.keys() | new.keys() if old.get(k) != new.get(k)} <= automatic.followers()
    kept = {p.stem: p.read_text(encoding="utf-8") for p in (ws.private_dir / "settings-before").glob("*/*.yaml")}
    changed = {n for n, text in texts.items() if text_of(ws, n) != text}
    assert "checks" in changed and kept == {n: texts[n] for n in changed}
    start(ws)
    assert WARNED not in caplog.text
    assert len(list((ws.private_dir / "settings-before").iterdir())) == 1


def one_line(ws, name: str, group: str, values: dict) -> None:
    """Write one group of a settings file on a single line, as a person might."""
    path = ws.config_dir / f"{name}.yaml"
    path.write_text(set_key(path.read_text(encoding="utf-8"), [group], values), encoding="utf-8")


def test_a_group_written_on_one_line_goes_when_all_of_it_is_the_default_and_shows_what_that_is(older, caplog):
    default = FILES["ui"]().model_dump(mode="json")["followups"]
    one_line(older, "ui", "followups", default)
    start(older)
    assert WARNED not in caplog.text
    assert values_in(older, "ui") == {"version": 1}
    assert re.search(r"^#followups: \{.*question_after_days", text_of(older, "ui"), re.M)
    # Choosing one of them afterwards, and undoing it, still works on that file.
    was = text_of(older, "ui")
    saved = save(older, {"ui.followups.question_after_days": 9})
    assert load_config(older.config_dir, env={}).ui.followups.question_after_days == 9
    undo(older, saved)
    assert text_of(older, "ui") == was


def test_a_map_of_checks_written_on_one_line_is_cleaned_like_any_other(older, caplog):
    default = FILES["checks"]().model_dump(mode="json")["lints"]
    one_line(older, "checks", "lints", default)
    start(older)
    assert WARNED not in caplog.text
    assert values_in(older, "checks") == {"version": 1}
    one_line(older, "checks", "lints", default | {"summary-first-person": "off"})
    assert load_config(older.config_dir, env={}).checks.lints["summary-first-person"] == "off"


def test_a_value_chosen_inside_a_group_on_one_line_stays_and_its_defaults_go(older, caplog):
    default = FILES["ui"]().model_dump(mode="json")["followups"]
    one_line(older, "ui", "followups", default | {"question_after_days": 9})
    start(older)
    assert WARNED not in caplog.text
    assert values_in(older, "ui") == {"version": 1, "followups": {"question_after_days": 9}}
    assert load_config(older.config_dir, env={}).ui.followups.undated_after_days == 9


def test_groups_inside_a_group_on_one_line_leave_nothing_empty_behind():
    text = "a: {b: {c: 1}, d: {e: 2, f: 3}}   # mine\ng: {h: {i: 4}}\nj: 5\n"
    paths = [["a", "b", "c"], ["a", "d", "e"], ["g", "h", "i"]]
    result = comment_defaults(text, paths, {})
    assert yaml.safe_load(result) == {"a": {"d": {"f": 3}}, "j": 5}
    assert "# mine" in result and "#g: {h: {i: 4}}" in result
    over = comment_defaults("a: {b: {c: 1, d: 2}, e: 3}\n", [["a", "b", "c"]], {("a", "b"): ["#b: {c: 1}"]})
    assert yaml.safe_load(over) == {"a": {"b": {"d": 2}, "e": 3}}
    several = comment_defaults("a: {b: 1,\n    c: 2}\nd: 3\n", [["a", "b"], ["a", "c"]], {})
    assert yaml.safe_load(several) == {"d": 3}


def test_one_file_that_cant_be_cleaned_holds_back_no_other(older, monkeypatch, caplog):
    from engine.config import only_chosen

    save(older, {"ui.theme": "dark"})
    choose(older, {"language.holiday_calendar": "en-GB"})
    clean = only_chosen.cleaned
    spoiled = {
        "ui": lambda text: "version: 1\ntheme: light\n",  # would lose what the person chose
        "steward": lambda text: "people: [\n",  # can't be read
        "watch": lambda text: 1 / 0,  # can't be made
    }
    monkeypatch.setattr(
        only_chosen, "cleaned", lambda name, text, picked: spoiled.get(name, lambda t: clean(name, t, picked))(text)
    )
    texts = {name: text_of(older, name) for name in FILES}
    running = start(older)
    same = {name for name in FILES if text_of(older, name) == texts[name]}
    assert same == set(spoiled)
    kept = {p.stem: p.read_text(encoding="utf-8") for p in (older.private_dir / "settings-before").glob("*/*.yaml")}
    assert kept == {name: text for name, text in texts.items() if name not in spoiled}
    again = load_config(older.config_dir, env={})
    assert running.ui.theme == again.ui.theme == "dark"
    assert running.language.holiday_calendar == again.language.holiday_calendar == "en-GB"
    said = [r.getMessage() for r in caplog.records if WARNED in r.getMessage()]
    assert sorted(m.split(".yaml")[0].split()[-1] for m in said) == sorted(spoiled)


def test_a_file_that_cant_be_written_is_left_and_the_settings_in_use_match_the_files(older, monkeypatch):
    from engine.config import only_chosen

    write = only_chosen.write_whole

    def refuse(path, text, **more):
        if path == older.config_dir / "language.yaml":
            raise PermissionError("read only")
        write(path, text, **more)

    monkeypatch.setattr(only_chosen, "write_whole", refuse)
    save(older, {"workspace.user.timezone": "Europe/London"})
    texts = {name: text_of(older, name) for name in FILES}
    running = start(older)
    assert text_of(older, "language") == texts["language"] and values_in(older, "ui") == {"version": 1}
    read = load_config(older.config_dir, env={})
    assert {k: v for k, v, _ in running.flat()} == {k: v for k, v, _ in read.flat()}
