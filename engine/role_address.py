"""Whether somebody writes from an address that says a role ("info@", "orders@") in their own name (design 6.11).

Such an address is a company's desk unless its mail shows a person behind it. The name it shows has to read as a
person's, and something has to say that it is one: somebody of that name is on file, the person greets them by one of
their names alone ("Hi Maud,"), they sign with their first name alone, or they sign with their name and give the
business of the address beside it. A name alone says nothing, since a shop's may read as a person's; in doubt it stays
the company's.

Plain functions over the mail that was kept; nothing here calls AI."""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from engine import contact_tally, mail_addresses, reply_lines
from engine.language_words import language_words
from engine.people_suggestions import company_words_of, reads_as_a_person

#: How many of the last messages from an address are read.
_LAST_MESSAGES = 5
#: How many of a message's last lines may hold the name its writer signs with.
_SIGNED_IN = 6


def is_somebodys(
    store: Any, cfg: Any, contact: contact_tally.Contact | None, name: str, messages: Iterable[Any] = ()
) -> bool:
    """Whether the one at a role address is a person: nothing but the address says a business, and the name it shows is
    somebody's by what is on file, or by these messages (each a `reply_lines.Read`) and the last ones from there."""
    marks = {contact_tally.AUTOMATED, contact_tally.COMPANY, contact_tally.BULK}
    if contact is None or contact_tally.ROLE not in contact.hints or marks & set(contact.hints):
        return False
    words = company_words_of(cfg)
    if not reads_as_a_person(name, words) or contact_tally.is_a_business(name, contact.address, set(words)):
        return False
    view = store.read()
    if _on_file(view, name):
        return True
    return any(_shows_a_person(m, contact.address, name, cfg) for m in (*messages, *_from_there(store, view, contact)))


def _on_file(view: Any, name: str) -> bool:
    wanted = _plain(name)
    return any(
        wanted in {_plain(n) for n in (p.data["full_name"], *(p.data.get("aliases") or []))}
        for p in view.list("person")
        if not p.data.get("unlisted") and not p.data.get("forgotten_on")
    )


def _plain(words: str) -> str:
    return " ".join(words.split()).casefold()


def message_of(store: Any, source: Any) -> reply_lines.Read | None:
    """A saved message as its text and details give it; None for what is no message."""
    from engine.intake import source_text
    from engine.workspace import Workspace

    when = source.data.get("sent_at") or source.data.get("received_at")
    text = source_text(Workspace(store.path.parent), store, source.id)
    return reply_lines.read_message(
        text or "", datetime.fromisoformat(str(when)) if when else None, source.data.get("watched")
    )


def _from_there(store: Any, view: Any, contact: contact_tally.Contact) -> Iterable[reply_lines.Read]:
    """The last saved messages from an address, newest first, without those the mail service found forged."""
    found = []
    for source in view.shared_list("source"):
        watched = source.data.get("watched") or {}
        author = str(watched.get("author") or "")
        if contact.address not in author.casefold() or watched.get("sender_verified") is False:
            continue
        if mail_addresses.one(author).email.casefold() == contact.address:
            found.append((str(source.data.get("sent_at") or source.data.get("received_at") or ""), source.id, source))
    for _, _, source in sorted(found, key=lambda x: x[:2], reverse=True)[:_LAST_MESSAGES]:
        if (message := message_of(store, source)) is not None:
            yield message


def _shows_a_person(message: reply_lines.Read, address: str, name: str, cfg: Any) -> bool:
    if message.sender.email.casefold() == address:
        return _signs_as_a_person(message.body, address, name)
    return address in {a.email.casefold() for a in message.to} and _greeted(message.new_text, name, cfg)


def _greeted(text: str, name: str, cfg: Any) -> bool:
    """Whether a message opens with one of their names alone, and not with the whole name as it greets a company."""

    def one_of(words: Iterable[str]) -> str:
        return "|".join(sorted((re.escape(w) for w in words), key=len, reverse=True)) or "(?!)"

    opens = one_of(language_words(cfg.language.secrets, "greeting_words") or ())
    titles = one_of(language_words(cfg.language, "name_title_words") or ())
    parts = name.split()
    alone = rf"(?:(?:{titles})\.?\s+)?(?:{one_of((parts[0], parts[-1]))})\s*(?:[,!:.;\u2013\u2014-]|\n|$)"
    return re.match(rf"\s*(?:{opens})\s+{alone}", text, re.IGNORECASE) is not None


def _signs_as_a_person(body: str, address: str, name: str) -> bool:
    """Whether a message ends with their first name alone, or with their name and the business of the address."""
    from engine.handled import registrable_domain
    from engine.reply_split import split_message

    parts = split_message(body)
    new = [line for line in parts.new.splitlines() if line.strip()]
    lines = [*new[-_SIGNED_IN:], *(line for line in parts.signature.splitlines() if line.strip())]
    said = [re.sub(r"^[\s>~*_-]+|[\s,.!*_-]+$", "", line).casefold() for line in lines]
    first, whole = name.split()[0].casefold(), _plain(name)
    if any(re.fullmatch(rf"{re.escape(first)}(?:\s+x+)?", line) for line in said):
        return True
    business = re.sub(r"[^a-z0-9]", "", registrable_domain(address.rpartition("@")[2]).partition(".")[0])
    beside = (line for line in said if not line.startswith(whole))
    return (
        whole in said and bool(business) and any("".join(re.findall(r"[a-z0-9]+", line)) == business for line in beside)
    )
