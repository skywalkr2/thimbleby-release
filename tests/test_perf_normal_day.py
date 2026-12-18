"""The normal-day sizes and the pure parts of the normal-day tool (S-1205): the schedule of arrivals, the
percentiles and the
sorting of samples into "during an arrival" and "between arrivals". The served-app run itself is made by hand
(`tools/perf/normal_day.py`)."""

from __future__ import annotations

import pytest

from engine.storage import Store
from engine.workspace import Workspace
from tools.perf.normal_day import (
    ARRIVAL_GAP_S,
    PAUSE_S,
    arrival_gaps,
    arrival_times,
    classify,
    figures,
    needs_during,
    pauses,
    percentile,
    window_end,
)
from tools.perf.seed import SIZES, seed_workspace


def test_the_year_has_the_mature_counts_and_nothing_queued_and_the_new_one_is_a_month_with_nothing_queued():
    year, mature, new, small = SIZES["year"], SIZES["mature"], SIZES["new"], SIZES["small"]
    assert year.finished == year.mail
    assert (year.months, year.mail, year.sources, year.ledger) == (
        mature.months,
        mature.mail,
        mature.sources,
        mature.ledger,
    )
    assert new.months == 1 and new.finished == new.mail == small.mail
    assert (new.people, new.ledger, new.sources) == (small.people, small.ledger, small.sources)


def test_a_new_workspace_holds_exactly_its_counts_and_has_no_backlog(tmp_path):
    report = seed_workspace(tmp_path / "ws", "new")
    size = SIZES["new"]
    assert report.counts["ledger"] == size.ledger
    assert report.counts["source"] == report.counts["run"] == size.mail
    store = Store(Workspace(tmp_path / "ws").db_path)
    try:
        queued = [r for r in store.read().list("request") if r.data["state"] == "queued"]
        assert queued == []
    finally:
        store.close()


def test_every_gap_between_messages_is_three_to_four_minutes_and_the_same_seed_gives_the_same_ones():
    gaps = arrival_gaps(7, 50)
    assert all(ARRIVAL_GAP_S[0] <= g <= ARRIVAL_GAP_S[1] for g in gaps)
    assert gaps == arrival_gaps(7, 50) and gaps != arrival_gaps(8, 50)
    times = arrival_times(7, 5, first=60)
    assert times[0] == 60 and all(round(b - a, 1) == g for a, b, g in zip(times, times[1:], gaps, strict=False))


def test_the_pauses_are_four_to_eight_seconds():
    assert all(PAUSE_S[0] <= p <= PAUSE_S[1] for p in pauses(3, 100))


def test_percentiles_are_nearest_rank_and_figures_say_how_many():
    assert percentile([4, 1, 3, 2], 0.5) == 2
    assert percentile(list(range(1, 101)), 0.95) == 95
    assert figures([]) == {"n": 0}
    assert figures([10, 20, 30]) == {"n": 3, "p50": 20, "p95": 30, "max": 30}
    with pytest.raises(ValueError):
        percentile([], 0.5)


def test_a_sample_meets_an_arrival_when_it_overlaps_its_window_and_not_otherwise():
    windows = [(100.0, 105.0), (400.0, 404.0)]
    assert classify({"start": 99, "end": 100.5}, windows) == "during"
    assert classify({"start": 104, "end": 110}, windows) == "during"
    assert classify({"start": 101, "end": 102}, windows) == "during"
    assert classify({"start": 106, "end": 108}, windows) == "between"
    assert classify({"start": 1, "end": 2}, []) == "between"


def test_the_window_ends_when_the_open_page_has_answered_the_reads_the_message_set_off():
    reads = [
        {"start": 100.2, "end": 100.6},  # while the message is read
        {"start": 106.1, "end": 106.9},  # the page's own paced read, after its request finished
        {"start": 109.0, "end": 109.5},  # a later, unrelated read
    ]
    assert window_end(reads, sent=100.0, done=103.0) == 106.9
    assert window_end([], sent=100.0, done=103.0) == 103.0  # never before the request finished


def test_the_run_goes_on_until_each_figure_has_ten_during_an_arrival():
    counts = {"launch": 10, "save": 4, "refresh": 9, "http_write": 12}
    assert needs_during(counts, ("launch", "save", "refresh", "http_write", "http_refresh")) == [
        "http_refresh",
        "save",
        "refresh",
    ]
