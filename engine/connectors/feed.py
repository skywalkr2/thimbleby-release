"""The feed connector: the entries of an RSS (0.9x, 1.0 and 2.0) or Atom feed, each an item keyed by its own id, else
its link, else its words; what several entries share is told apart by what else each has, never by its date
(`engine/connectors/feed_keys.py`), so an entry is listed under one key however often the feed stamps it anew and
whatever else the feed lists. An entry links to its own page (an Atom link with no rel or `rel="alternate"`, before its
comments or files), and its text is read from HTML or xhtml. A feed lists only its latest entries, so an entry that
drops off isn't treated as gone. A web page given in place of a feed is refused in plain words, with the feed's address
when the page names one. Documents that declare their own entities are refused rather than parsed."""

from __future__ import annotations

import html
import re
from typing import Any
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree

from pydantic import BaseModel, ConfigDict, Field

from engine.connectors import ConnectorContext, ConnectorError, Poll, SourceItem
from engine.connectors.feed_keys import Entry, keyed
from engine.html_text import to_text
from engine.web_address import openable


class FeedSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(
        min_length=1,
        description="The feed's web address, for example example.com/news/feed.xml. A site that has one "
        "shows a link called RSS or Atom.",
    )
    max_items: int = Field(50, ge=1, le=500, description="The most entries read from it.")


def plain(text: str | None) -> str:
    """Text from an entry's HTML: tags dropped, entities decoded, a link's address kept beside its words when it differs
    from them (the page's own way, `engine/html_text.py`), blank lines dropped."""
    if not text:
        return ""
    return "\n".join(line for line in to_text(text).splitlines() if line.strip())


def _local(tag: str) -> str:
    """A tag's own name, without its namespace."""
    return tag.rsplit("}", 1)[-1]


def _child(element: ElementTree.Element, *names: str) -> ElementTree.Element | None:
    """The first child whose own name is one of `names`, in that order of preference."""
    for name in names:
        for child in element:
            if _local(child.tag) == name:
                return child
    return None


def _text(element: ElementTree.Element, *names: str) -> str | None:
    found = _child(element, *names)
    return found.text if found is not None else None


def _content(element: ElementTree.Element, *names: str) -> str:
    """An entry's text from the first of these children it has: HTML (escaped or not) through `plain`, and Atom's
    `type="xhtml"`, whose markup is part of the feed, from every piece of text inside it."""
    found = _child(element, *names)
    if found is None:
        return ""
    if (found.get("type") or "").strip().lower() == "xhtml":
        return "\n".join(line.strip() for line in _xhtml_text(found).splitlines() if line.strip())
    return plain(found.text)


#: Elements of an xhtml entry whose text is code, never words a person reads.
_NOT_SHOWN = frozenset({"script", "style"})


def _xhtml_text(element: ElementTree.Element) -> str:
    """Every piece of text inside an xhtml entry, in order, leaving out what its scripts and styles hold (their tails
    are kept, being the text after them). Walked with a list, so deep nesting is read like any other."""
    out: list[str] = [element.text or ""]
    stack: list[tuple[ElementTree.Element, bool]] = [(child, False) for child in reversed(element)]
    while stack:
        node, closing = stack.pop()
        if closing:
            out.append(node.tail or "")
            continue
        stack.append((node, True))
        if _local(node.tag) in _NOT_SHOWN:
            continue
        out.append(node.text or "")
        stack.extend((child, False) for child in reversed(node))
    return "".join(out)


def _atom_link(entry: ElementTree.Element) -> str | None:
    """An Atom entry's own page: its link with no rel or `rel="alternate"`, else its first link."""
    links = [c for c in entry if _local(c.tag) == "link" and (c.get("href") or "").strip()]
    own = [c for c in links if (c.get("rel") or "alternate").strip().lower() == "alternate"]
    chosen = (own or links or [None])[0]
    return chosen.get("href").strip() if chosen is not None else None


#: What a document's start may hold before its first tag: white space, the XML line and other instructions, comments.
_PROLOG = re.compile(r"\s+|<\?.*?\?>|<!--.*?-->", re.S)
#: A first tag that makes the document a web page, not a feed.
_PAGE = re.compile(r"<!DOCTYPE\s+HTML(?![\w-])|<HTML(?![\w-])", re.I)
#: How a document's first bytes say its encoding: a byte-order mark, or a "<" written in UTF-16 with none, which the
#: XML parser reads as UTF-16 too.
_BOMS = ((b"\xef\xbb\xbf", 3, "utf-8"), (b"\xff\xfe", 2, "utf-16-le"), (b"\xfe\xff", 2, "utf-16-be"))
_UTF_16 = ((b"<\x00", "utf-16-le"), (b"\x00<", "utf-16-be"))
_LINK_TAG = re.compile(r"<link\b[^<>]{0,2000}>", re.I)  # bounded, so a page of broken tags is read in one pass
_ATTRIBUTE = re.compile(r"""([a-zA-Z-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""")
_FEED_TYPES = {"application/rss+xml", "application/atom+xml", "application/rdf+xml"}


def _a_page(content: bytes, address: str) -> ConnectorError:
    """The refusal of a web page given in place of a feed, naming the feed the page names in its head, if it does."""
    text = content[:200_000].decode("utf-8", errors="replace")
    named = None
    for tag in _LINK_TAG.findall(text):
        attributes = {m[0].lower(): html.unescape(m[1] or m[2] or m[3]) for m in _ATTRIBUTE.findall(tag)}
        rels = attributes.get("rel", "").lower().split()
        if "alternate" in rels and attributes.get("type", "").strip().lower() in _FEED_TYPES and attributes.get("href"):
            try:
                found = openable(urljoin(address, attributes["href"].strip()))
            except ValueError:  # an address that can't be joined names no feed
                continue
            if found:
                named = found
                break
    detail = "that address is a web page, not a feed"
    if named:
        detail += f"; the page names its feed at {named}"
    return ConnectorError("no_access", detail, advice_key="sources.advice.paste_feed_address")


def _first_tag(content: bytes) -> str:
    """Where a document's first tag starts, as text: past a byte-order mark, white space, the XML line and other
    instructions, and comments. What an entry or a comment holds further on never counts."""
    encoding = "utf-8"
    for mark, length, named in _BOMS:
        if content.startswith(mark):
            content, encoding = content[length:], named
            break
    else:
        encoding = next((named for start, named in _UTF_16 if content.startswith(start)), encoding)
    text = content.decode(encoding, errors="replace")
    at = 0
    while (skipped := _PROLOG.match(text, at)) is not None and skipped.end() > at:
        at = skipped.end()
    return text[at : at + 64]


def parse(content: bytes, limit: int, address: str = "") -> list[SourceItem]:
    """A feed's entries, at most `limit`, each with its key, as a first read of the feed lists them."""
    return keyed(entries_of(content, limit, address), {}, address)[0]


def entries_of(content: bytes, limit: int, address: str = "") -> list[Entry]:
    """A feed's entries as it gives them, at most `limit`. `address`: where the feed was read from, what an entry with
    no id and no link is listed under, and the base of a web page's own feed link. A document is a web page when its
    first tag is an HTML doctype or `<html`, and one with any other doctype before its root, where entities are
    declared, is refused."""
    first = _first_tag(content)
    if _PAGE.match(first):
        raise _a_page(content, address)
    if first[:9].upper() == "<!DOCTYPE":
        raise ConnectorError("no_access", "the feed declares its own entities, which aren't read")
    try:
        root = ElementTree.fromstring(content)
    except ElementTree.ParseError as err:
        raise ConnectorError("outage", f"the feed isn't readable: {err}") from None
    address = address.strip()
    found: list[Entry] = []
    if _local(root.tag) == "feed":
        for entry in [e for e in root if _local(e.tag) == "entry"][:limit]:
            href = _atom_link(entry)
            own = (_text(entry, "id") or "").strip()
            key = own or href or address
            author = _child(entry, "author")
            name = _text(author, "name") if author is not None else None
            if key:
                title = plain(_text(entry, "title"))
                body = _content(entry, "content", "summary")
                item = SourceItem(key, (title or key)[:200], body, name, _text(entry, "updated", "published"), href)
                found.append(Entry(item, own, href or "", title, _text(entry, "published", "updated")))
        return found
    channel = _child(root, "channel")
    entries = [e for e in channel if _local(e.tag) == "item"] if channel is not None else []
    if not entries:  # RSS 1.0 puts its items beside the channel, not inside it
        entries = [e for e in root.iter() if _local(e.tag) == "item"]
    if channel is None and not entries:
        raise ConnectorError("outage", "that address doesn't hold an RSS or Atom feed")
    for entry in entries[:limit]:
        link = (_text(entry, "link") or "").strip() or None
        own = (_text(entry, "guid") or "").strip()
        key = own or link or address
        if key:
            published = _text(entry, "pubDate", "date")
            title = plain(_text(entry, "title"))
            author = _text(entry, "author", "creator")
            body = _content(entry, "description", "encoded")
            item = SourceItem(key, (title or key)[:200], body, author, published, link)
            found.append(Entry(item, own, link or "", title, published))
    return found


def read_feed(settings: FeedSettings, state: dict[str, Any], context: ConnectorContext) -> Poll:
    from engine.net import WebClient

    host = urlsplit(settings.url).hostname or ""
    client = context.web or WebClient([host], same_site=True)
    try:
        response = client.get(settings.url, headers={"Accept": "application/rss+xml, application/atom+xml, */*"})
    finally:
        if context.web is None:
            client.close()
    address = settings.url.strip()
    items, state = keyed(entries_of(response.content, settings.max_items, address), state, address)
    return Poll(items, state, complete=False)
