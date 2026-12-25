"""Feeds in the forms sites publish them (design 6.2, S-1761): RSS 1.0, whose items sit beside its channel; items with
no id and no link; Atom entries written as xhtml; an entry that lists another link before its own page; and a web
page's address pasted in place of its feed, which is said in plain words, with the feed's address when the page names
it. The network is never reached: the web client answers through a fake transport."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import yaml

from engine.connectors import ConnectorContext, ConnectorError, Poll, checked_poll
from engine.connectors.feed import FeedSettings, parse, read_feed
from engine.net import WebClient

NETWORK = yaml.safe_load((Path(__file__).parent / "fixtures" / "network" / "network.yaml").read_text(encoding="utf-8"))
NEWS = NETWORK["news_host"]
FEED = f"https://{NEWS}/feed.xml"


def fixture(name: str) -> bytes:
    """A feed kept with the network fixtures, its host the fixtures' own."""
    return (
        (Path(__file__).parent / "fixtures" / "network" / name)
        .read_text(encoding="utf-8")
        .replace("@@NEWS@@", NEWS)
        .encode()
    )


RSS_1 = fixture("rss1.xml")

NO_IDS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>Changes</title>
<item><title>Version 2.1</title><description>Faster start.</description>
<pubDate>Mon, 04 Mar 2030 09:00:00 GMT</pubDate></item>
<item><title>Version 2.0</title><description>New look.</description>
<pubDate>Fri, 01 Mar 2030 09:00:00 GMT</pubDate></item>
</channel></rss>"""

XHTML = fixture("atom-xhtml.xml")


def test_an_rss_1_feed_whose_items_sit_beside_its_channel_is_read():
    found = parse(RSS_1, 10, FEED)
    assert [(i.title, i.link) for i in found] == [
        ("Pier closed", f"https://{NEWS}/n/1"),
        ("Ferry times", f"https://{NEWS}/n/2"),
    ]
    assert found[0].text == "The east pier is closed for repairs."
    checked_poll(Poll(found, complete=False))


def test_items_with_no_id_and_no_link_are_each_kept_under_the_feeds_own_address():
    found = parse(NO_IDS, 10, FEED)
    assert [i.title for i in found] == ["Version 2.1", "Version 2.0"]
    keys = [i.key for i in found]
    assert len(set(keys)) == 2 and all(k.startswith(f"{FEED}#") for k in keys)
    # The same entry keeps its key when a newer one arrives above it.
    newer = NO_IDS.replace(
        b"<item>", b"<item><title>Version 2.2</title><pubDate>Tue, 05 Mar 2030 09:00:00 GMT</pubDate></item><item>", 1
    )
    assert [i.key for i in parse(newer, 10, FEED)][1:] == keys


def test_an_atom_entry_written_as_xhtml_keeps_its_text_and_links_to_its_own_page():
    note, buoys = parse(XHTML, 10, FEED)
    assert "The spring tables are out." in note.text and "Print them before Friday." in note.text
    assert note.link == f"https://{NEWS}/note-1", "the entry's own page, not its comments"
    assert buoys.link == f"https://{NEWS}/note-2", "a link with no rel is the entry's page"


@pytest.mark.parametrize("names_its_feed", [True, False], ids=["page-names-its-feed", "page-names-none"])
def test_a_web_pages_address_is_refused_in_plain_words_with_its_feeds_address_when_it_names_one(
    tmp_path, names_its_feed
):
    head = (
        '<link rel="alternate" type="application/rss+xml" title="News" href="/news/feed.xml">' if names_its_feed else ""
    )
    page = f"<!DOCTYPE html><html><head><title>Harbor</title>{head}</head><body><p>Welcome</p></body></html>"
    client = WebClient([NEWS], transport=httpx.MockTransport(lambda r: httpx.Response(200, text=page)))
    with pytest.raises(ConnectorError) as err:
        read_feed(FeedSettings(url=f"https://{NEWS}/"), {}, ConnectorContext(tmp_path, web=client))
    assert "web page" in err.value.detail and "entities" not in err.value.detail
    assert err.value.advice_key == "sources.advice.paste_feed_address"
    if names_its_feed:
        assert f"https://{NEWS}/news/feed.xml" in err.value.detail
    else:
        assert "https://" not in err.value.detail


def test_the_advice_for_a_page_and_for_a_calendar_too_large_is_one_sentence_in_both_sheets():
    root = Path(__file__).parents[1]
    sheet = yaml.safe_load((root / "engine" / "defaults" / "source_advice.yaml").read_text("utf-8"))
    words = json.loads((root / "web" / "src" / "wording" / "en.json").read_text("utf-8"))
    for key in (
        "sources.advice.address_moved",
        "sources.advice.paste_feed_address",
        "sources.advice.raise_calendar_size",
    ):
        assert sheet[key] == words[key], key


# ---- S-1793: a feed is called a web page only from where it starts -------------------------------------------------

LETTER = "<!DOCTYPE html><html lang='en'><body><p>Hello readers, the office closes on Friday.</p></body></html>"
#: The audit's three feeds: each holds `<html` or a doctype near its top, inside an entry or a comment.
FEEDS_THAT_HOLD_HTML = {
    "atom-with-an-html-letter": (
        '<?xml version="1.0" encoding="utf-8"?>\n<feed><title>Letters</title>'
        f'<entry><id>urn:1</id><title>Weekly letter</title><content type="html"><![CDATA[{LETTER}]]></content>'
        "</entry></feed>",
        [("urn:1", "Weekly letter", "Hello readers, the office closes on Friday.")],
    ),
    "rss-with-a-comment-naming-html": (
        '<?xml version="1.0"?>\n<!-- made from the archive\'s <html lang="en"> pages -->\n<rss version="2.0">'
        "<channel><title>Archive</title><item><guid>g</guid><title>One</title></item></channel></rss>",
        [("g", "One", "")],
    ),
    "rss-with-a-doctype-in-its-first-item": (
        '<?xml version="1.0"?><rss version="2.0"><channel><title>Letters</title><item><guid>w1</guid>'
        f"<title>Weekly letter</title><description><![CDATA[{LETTER}]]></description></item></channel></rss>",
        [("w1", "Weekly letter", "Hello readers, the office closes on Friday.")],
    ),
}


@pytest.mark.parametrize("name", sorted(FEEDS_THAT_HOLD_HTML))
def test_a_feed_that_carries_html_near_its_top_is_read_never_called_a_web_page(name):
    content, expected = FEEDS_THAT_HOLD_HTML[name]
    assert "<html" in content[:4096] or "<!DOCTYPE html" in content[:4096]
    found = parse(content.encode(), 10, FEED)
    assert [(i.key, i.title, i.text) for i in found] == expected


@pytest.mark.parametrize(
    "page",
    [
        "\ufeff\n  <!-- served by the site -->\n<!doctype HTML>\n<html><body>Welcome</body></html>",
        '<?xml version="1.0"?>\n<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.0 Strict//EN" "x.dtd">\n<html></html>',
        "<?xml version='1.0'?><?xml-stylesheet href='a.css'?><HTML lang='en'><body>Welcome</body></HTML>",
        "  <html>\n<body>Welcome</body></html>",
    ],
    ids=["bom-comment-doctype", "xhtml-doctype", "html-after-instructions", "html-with-no-doctype"],
)
def test_a_document_that_starts_as_a_web_page_is_still_refused_as_one(page):
    with pytest.raises(ConnectorError) as err:
        parse(page.encode(), 10, FEED)
    assert "web page" in err.value.detail and err.value.advice_key == "sources.advice.paste_feed_address"


@pytest.mark.parametrize(
    "feed",
    [
        '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><rss><channel></channel></rss>',
        '\ufeff<?xml version="1.0"?>\n<!-- a note -->\n<!DOCTYPE rss [<!ENTITY a "aaaa">]><rss><channel/></rss>',
        '<!DOCTYPE rss SYSTEM "rss.dtd"><rss version="2.0"><channel></channel></rss>',
    ],
    ids=["after-the-xml-line", "after-a-bom-and-a-comment", "with-no-xml-line"],
)
def test_a_feed_with_a_doctype_before_its_root_is_refused_for_its_entities(feed):
    bare = feed.lstrip("\ufeff")
    for encoded in (feed.encode(), bare.encode("utf-16-le"), bare.encode("utf-16-be"), bare.encode("utf-16")):
        with pytest.raises(ConnectorError) as err:
            parse(encoded, 10, FEED)
        assert err.value.kind == "no_access" and "entities" in err.value.detail


def test_an_xhtml_entry_leaves_out_its_scripts_and_styles():
    feed = (
        '<?xml version="1.0"?><feed><title>Notes</title><entry><id>n1</id>'
        '<title>Note</title><content type="xhtml"><div>'
        "<script>var a = 1;</script><style>p{color:red}</style><p>Real <b>words</b>.</p>"
        "<style>p{}</style>After.</div></content></entry></feed>"
    )
    (note,) = parse(feed.encode(), 10, FEED)
    assert note.text == "Real words.After."
