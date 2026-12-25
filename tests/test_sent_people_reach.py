"""How far back the sent mail reaches the People step's suggestions (S-0532, a measurement). The core takes in every
message a mail source's first read returns, so the reach is the add-on's: its sent-mail source's own `days_back`. The
stand-in add-on honors that setting the way the real one does and holds sent mail 5, 100, 300 and 400 days old."""

from datetime import UTC, datetime

import pytest
import yaml

from engine import contact_tally, person_look
from tests.test_sign_in import SIGNING
from tests.test_sign_in import signing as signing  # noqa: F401 - the fixture
from tests.test_sign_in_sources import _app, _reopen, _with_sources, sign_in

#: One sent message each: who it went to, and how many days ago.
SENT = [
    (who, days + extra)
    for who, days in [
        ("Riley Quinn <riley.quinn@example.com>", 5),
        ("Casey Older <casey.older@example.com>", 100),
        ("Devon Oldest <devon.oldest@example.com>", 300),
        ("Past Window <past.window@example.com>", 400),
    ]
    for extra in (0, 1)  # two messages each, the fewest a look is shown
]


def _reading(days_back: int) -> str:
    return SIGNING.replace(
        '        scopes=["read", "offline"], params={"access_type": "offline"},\n',
        '        scopes=["read", "offline"], params={"access_type": "offline"},\n'
        '        sources=[{"connector": "p18/inbox", "label": "Your inbox", "settings": {"folders": ["INBOX"]}},\n'
        '                 {"connector": "p18/inbox", "label": "Your sent mail",'
        f' "settings": {{"folders": ["SENT"], "days_back": {days_back}}}, "sent": True}}],\n',
    ).replace(
        "def register(registrar):\n",
        "from datetime import UTC, datetime, timedelta\n"
        "from pydantic import BaseModel, Field\n"
        "from engine.plugin_api import MessageDetails, Poll, SourceItem\n\n"
        f"SENT = {SENT!r}\n\n"
        "class InboxSettings(BaseModel):\n"
        "    folders: list[str] = Field(default_factory=list)\n"
        "    days_back: int = 14\n\n"
        "def poll_inbox(settings, state, context):\n"
        "    if settings.folders != ['SENT']:\n"
        "        return Poll([], {})\n"
        "    items = []\n"
        "    for n, (to, days) in enumerate(SENT):\n"
        "        if days > settings.days_back:\n"
        "            continue\n"
        "        when = (datetime.now(UTC) - timedelta(days=days)).replace(microsecond=0).isoformat()\n"
        "        details = MessageDetails(sender='Me <me@example.com>', received=when, unread=False,\n"
        "            participants=(to,))\n"
        "        items.append(SourceItem(key=f's{n}', title=f'Sent {n}', text=f'From: Me\\n\\nWords {n}.',\n"
        "            author='Me', changed_at=when, message=details))\n"
        "    return Poll(items, {})\n\n"
        "def register(registrar):\n"
        "    registrar.connector('p18/inbox', label='Inbox', settings=InboxSettings, poll=poll_inbox, reads='mail')\n",
    )


def _read_sent(signing, days_back: int):  # noqa: F811
    from engine.watch import refresh

    ws, cfg, store = signing[:3]
    store.close()
    _with_sources(ws, _reading(days_back))
    manifest_path = ws.root / "plugins" / "p18" / "plugin.yaml"
    manifest = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    manifest["provides"]["connector_reads"] = {"p18/inbox": "mail"}
    manifest_path.write_text(yaml.safe_dump(manifest), encoding="utf-8")
    c, api = _app(ws, cfg)
    sign_in(c, api)
    cfg2, store2 = _reopen(ws, cfg)
    try:
        for source in cfg2.watch.sources:
            if source.connector == "p18/inbox":
                refresh(ws, store2, cfg2, source.id, datetime.now(UTC))
    finally:
        store2.close()
    cfg3, store3 = _reopen(ws, cfg)
    try:
        counted = [c.name for c in contact_tally.tally(store3, cfg3)]
        looked = "\n".join(person_look.tally_lines(store3, cfg3))
    finally:
        store3.close()
    return counted, looked


@pytest.mark.parametrize(
    ("days_back", "reached"),
    [
        (14, ["Riley Quinn"]),
        (365, ["Riley Quinn", "Casey Older", "Devon Oldest"]),
    ],
)
def test_sent_mail_reaches_the_people_look_as_far_back_as_the_sent_source_reads(signing, days_back, reached):  # noqa: F811
    counted, looked = _read_sent(signing, days_back)
    assert sorted(counted) == sorted(reached), counted
    for name in reached:
        assert name.lower().replace(" ", ".") in looked, looked
    assert "past.window" not in looked
