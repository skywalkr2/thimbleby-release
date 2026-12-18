"""A work side observes only the holidays the person chose for it (S-1011, design 5.1 and 7.7).

Each work side lists the workspace calendar's holidays with whether it takes each one off and whether that is the
person's own choice or follows the calendar. The choice is one change to the side's record with Undo, only the person
makes it, and the Timeline's lanes on the side follow it. Built on the four-sided fixture (`tests/trust_fixture.py`)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import quote

import pytest

from engine import days_off
from engine.storage import WriteContext
from engine.timeline import timeline
from tests import trust_fixture as shared

base, env, four = shared.base, shared.env, shared.four

_PM = WriteContext(actor="pm", trust="trusted", op="test.side_holidays")
#: Veterans Day, a holiday the workspace's calendar takes off, falls on a Wednesday in 2026.
VETERANS = date(2026, 11, 11)
NOW = datetime(2026, 11, 2, 15, 0, tzinfo=UTC)


def _side(f: Any, side: str) -> dict[str, Any]:
    return dict(f.store.read().get("project", f.ids[side]).data)


def _choose(f: Any, side: str, **chosen: bool) -> None:
    with f.store.transaction() as tx:
        record = tx.get("project", f.ids[side])
        tx.update("project", f.ids[side], {"holidays": chosen}, _PM, read_version=record.version)


def _client(f: Any) -> tuple[Any, str]:
    from fastapi.testclient import TestClient

    from api.app import create_app

    f.store.close()
    client = TestClient(create_app(f.ws, f.cfg, "t", start_worker=False))
    client.headers["Authorization"] = "Bearer t"
    return client, f.cfg.server.base_path.rstrip("/") + "/api"


def _veterans_name(f: Any) -> str:
    found = [h for h in days_off.side_holidays(f.cfg, None) if VETERANS.month == 11 and "veterans" in h.name]
    assert found, "the workspace calendar has the holiday the tests use"
    return found[0].name


def test_the_same_date_is_a_day_off_on_one_business_and_a_working_day_on_another(four):
    name = _veterans_name(four)
    _choose(four, "bizb", **{name: False})
    first = days_off.holidays_off(four.cfg, None, VETERANS, VETERANS, side=_side(four, "biza"))
    second = days_off.holidays_off(four.cfg, None, VETERANS, VETERANS, side=_side(four, "bizb"))
    assert [d for d, _ in first] == [VETERANS], "the first business follows the calendar and takes it off"
    assert second == [], "the second business chose to work it"
    assert days_off.holidays_off(four.cfg, None, VETERANS, VETERANS) == first, (
        "the workspace's own calendar is as it was"
    )


def test_a_side_lists_every_holiday_marked_as_chosen_or_following_the_calendar(four):
    name = _veterans_name(four)
    plain = days_off.side_holidays(four.cfg, _side(four, "biza"))
    assert plain and all(not h.chosen for h in plain), "nothing chosen yet: every holiday follows the calendar"
    assert all(h.observed for h in plain), "named days nobody takes off (Halloween) are not offered as holidays"
    _choose(four, "biza", **{name: False, "halloween": True})
    chosen = {h.name: h for h in days_off.side_holidays(four.cfg, _side(four, "biza"))}
    assert chosen[name].chosen and not chosen[name].observed
    assert chosen["halloween"].chosen and chosen["halloween"].observed, "a named day the person chose to take off"
    assert sum(1 for h in chosen.values() if h.chosen) == 2


def test_an_older_side_with_no_choices_loads_and_follows_the_calendar(four):
    data = _side(four, "biza")
    assert "holidays" not in data or not data["holidays"], "a side saved before the choice existed has none"
    assert [h.observed for h in days_off.side_holidays(four.cfg, data)] == [
        h.observed for h in days_off.side_holidays(four.cfg, None)
    ]


def test_the_timeline_marks_each_business_lane_as_its_side_keeps_the_day(four):
    name = _veterans_name(four)
    me = four.me
    for side in ("biza", "bizb"):
        with four.store.transaction() as tx:
            tx.create(
                "action",
                {
                    "text": f"Ship the order {side}",
                    "owners": [{"person": me}],
                    "project": four.ids[side],
                    "due": "2026-11-12",
                },
                _PM,
            )
    _choose(four, "bizb", **{name: False, "day after thanksgiving": False})
    _choose(four, "biza", halloween=True)
    found = timeline(four.store, four.cfg, NOW, date(2026, 11, 2), "ten_weeks")
    assert VETERANS in {o.day for o in found.off_days}, "the workspace's column still marks the calendar's holiday"
    lanes = {lane.project: lane for lane in found.lanes}
    first, second = lanes[four.ids["biza"]], lanes[four.ids["bizb"]]
    assert VETERANS in second.works_on, "the business that works it says so on its lane"
    assert VETERANS not in first.works_on
    assert date(2026, 10, 31) not in {o.day for o in first.days_off}, "Halloween is before the range"
    assert date(2026, 11, 27) in second.works_on, "the day after Thanksgiving is worked there too"


def test_choosing_a_holiday_through_the_side_is_one_change_with_undo(four):
    from engine.applier import undo

    name = _veterans_name(four)
    client, api = _client(four)
    side = four.ids["bizb"]
    view = client.get(f"{api}/sides/{side}/holidays").json()
    assert not view["personal"] and view["calendar"]
    row = next(h for h in view["holidays"] if h["name"] == name)
    assert row["observed"] and not row["chosen"]
    done = client.post(
        f"{api}/sides/{side}/holidays/{quote(name)}", json={"observed": False, "read_version": view["read_version"]}
    )
    assert done.status_code == 200, done.text
    after = client.get(f"{api}/sides/{side}/holidays").json()
    row = next(h for h in after["holidays"] if h["name"] == name)
    assert row == {**row, "observed": False, "chosen": True}
    other = client.get(f"{api}/sides/{four.ids['biza']}/holidays").json()
    assert next(h for h in other["holidays"] if h["name"] == name)["observed"], "the other business is untouched"
    store = client.app.state.store
    assert undo(store, done.json()["changeset"]).restored
    again = client.get(f"{api}/sides/{side}/holidays").json()
    assert next(h for h in again["holidays"] if h["name"] == name) == {
        "name": name,
        "label": row["label"],
        "observed": True,
        "chosen": False,
    }
    # Following the calendar again is a choice too: it drops the side's own answer.
    back = client.post(
        f"{api}/sides/{side}/holidays/{quote(name)}", json={"observed": False, "read_version": again["read_version"]}
    )
    assert back.status_code == 200
    latest = client.get(f"{api}/sides/{side}/holidays").json()
    reset = client.post(
        f"{api}/sides/{side}/holidays/{quote(name)}", json={"observed": None, "read_version": latest["read_version"]}
    )
    assert reset.status_code == 200
    assert not next(h for h in client.get(f"{api}/sides/{side}/holidays").json()["holidays"] if h["name"] == name)[
        "chosen"
    ]


def test_personal_keeps_the_calendar_and_unknown_holidays_and_repeats_are_refused(four):
    client, api = _client(four)
    personal = four.ids["personal"]
    view = client.get(f"{api}/sides/{personal}/holidays").json()
    assert view["personal"]
    refused = client.post(
        f"{api}/sides/{personal}/holidays/{quote(view['holidays'][0]['name'])}",
        json={"observed": False, "read_version": view["read_version"]},
    )
    assert refused.status_code == 409
    side = four.ids["biza"]
    current = client.get(f"{api}/sides/{side}/holidays").json()
    unknown = client.post(
        f"{api}/sides/{side}/holidays/{quote('a day nobody has')}",
        json={"observed": False, "read_version": current["read_version"]},
    )
    assert unknown.status_code == 404
    same = client.post(
        f"{api}/sides/{side}/holidays/{quote(current['holidays'][0]['name'])}",
        json={"observed": None, "read_version": current["read_version"]},
    )
    assert same.status_code == 409, "following the calendar when it already does changes nothing"
    assert client.get(f"{api}/sides/not-a-side/holidays").status_code == 404


def test_the_assistant_never_changes_which_holidays_a_side_takes(four):
    from engine.records import Project

    assert Project.needs_person("holidays", {"veterans day": False}), "only the person sets a side's holidays"


@pytest.mark.parametrize("value", [{"veterans day": "maybe"}, ["veterans day"]])
def test_a_side_holiday_choice_is_a_yes_or_no_per_holiday(four, value):
    from pydantic import ValidationError

    from engine.records import Project

    with pytest.raises(ValidationError):
        Project.model_validate({**_side(four, "biza"), "holidays": value})
