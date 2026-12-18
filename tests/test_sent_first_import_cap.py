"""A year of sent mail read at sign-in hands the assistant no more than the first import hands from the inbox: inside
14 days and at most 500 messages. The older sent messages are still counted for the People step's suggestions, because
counting takes no assistant work (S-1063)."""

from datetime import UTC, datetime, timedelta

import pytest

from engine import source_intake
from engine.config.schema import MAIL_IMPORT_MAX_DAYS, MAIL_IMPORT_MAX_ITEMS
from tests import test_sent_people_reach as reach
from tests.test_sent_people_reach import _read_sent
from tests.test_sent_people_reach import signing as signing  # noqa: F401 - the fixture

RECENT = "Riley Quinn <riley.quinn@example.com>"
OLDER = ["Casey Older <casey.older@example.com>", "Devon Oldest <devon.oldest@example.com>"]


def _year(recent: int) -> list[tuple[str, int]]:
    """`recent` recent sent messages to one person, and mail to two others spread over the year."""
    spread = [(OLDER[n % 2], 20 + (n * 7) % 340) for n in range(40)]
    return [(RECENT, n % MAX_RECENT_DAYS) for n in range(recent)] + spread


MAX_RECENT_DAYS = MAIL_IMPORT_MAX_DAYS - 1


@pytest.mark.parametrize("recent", [30, MAIL_IMPORT_MAX_ITEMS + 100])
def test_a_year_of_sent_mail_hands_the_assistant_only_the_first_window_and_older_mail_still_counts(
    signing,
    monkeypatch,
    recent,  # noqa: F811
):
    monkeypatch.setattr(reach, "SENT", _year(recent))
    counted, _ = _read_sent(signing, 365)
    ws, cfg = signing[0], signing[1]
    now = datetime.now(UTC)
    cfg2, store = reach._reopen(ws, cfg)
    try:
        sent = [s for s in cfg2.watch.sources if s.label == "Your sent mail"]
        assert len(sent) == 1
        view = store.read()
        mail = {s.data["key"]: s.data for s in view.find("snapshot", {"source": sent[0].id}) if s.data.get("message")}
        assert len(mail) == len(_year(recent))  # the whole year was read ...
        handed = {
            w["key"]
            for r in view.list("source")
            if (w := r.data.get("watched") or {}).get("source") == sent[0].id and w.get("key") in mail
        }
        # ... and only the newest messages inside the window were handed in.
        assert handed, "nothing was handed in"
        assert len(handed) <= MAIL_IMPORT_MAX_ITEMS
        edge = now - timedelta(days=MAIL_IMPORT_MAX_DAYS, minutes=5)
        for key in handed:
            assert source_intake._when(mail[key]) >= edge, mail[key]
        window = (now - timedelta(days=source_intake._onboarding_days(sent[0]))).date()
        inside = [k for k, d in mail.items() if source_intake._when(d).astimezone(UTC).date() >= window]
        assert len(handed) == min(len(inside), MAIL_IMPORT_MAX_ITEMS)
        assert len(mail) > len(inside)  # older sent mail was read and is not handed in
    finally:
        store.close()
    # The older sent messages still reach the suggestions.
    names = {c.name for c in counted} if counted and hasattr(counted[0], "name") else set(counted)
    assert {"Riley Quinn", "Casey Older", "Devon Oldest"} <= names, names
