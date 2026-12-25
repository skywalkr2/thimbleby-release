"""A message whose From is the person's own address is the person's own work only when it was read from the sent role,
or the receiving service proved the sender and a copy is in the person's sent mail (design 12.8); any other inbox
message from that address is like any other sender's. Calendar and document changes, which carry no message, still go
by the author's name."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.connectors import MessageDetails, SourceItem
from engine.watch import is_own_work

ME = "me@example.com"


def stubs(role: str | None = None):
    cfg = SimpleNamespace(
        workspace=SimpleNamespace(user=SimpleNamespace(person="PER-1", accounts=[ME])),
        watch=SimpleNamespace(sources=[]),
    )
    return cfg, SimpleNamespace(author="someone-else", role=role)


def item(verified, message=True, in_sent=True):
    details = MessageDetails(sender_verified=verified, in_sent=in_sent) if message else None
    return SourceItem(key="k", title="t", text="x", author=ME, message=details)


@pytest.mark.parametrize("verified", [None, False])
def test_an_unproven_inbox_message_from_the_persons_address_is_not_their_own_work(verified):
    cfg, source = stubs()
    assert is_own_work(cfg, source, item(verified)) is False


def test_a_proven_message_from_the_persons_address_is_their_own_work():
    cfg, source = stubs()
    assert is_own_work(cfg, source, item(True)) is True


@pytest.mark.parametrize("in_sent", [None, False])
def test_a_proven_message_with_no_copy_in_the_persons_sent_mail_is_not_their_own_work(in_sent):
    cfg, source = stubs()
    assert is_own_work(cfg, source, item(True, in_sent=in_sent)) is False


@pytest.mark.parametrize("verified", [None, False, True])
def test_a_message_read_from_the_sent_role_is_their_own_work_however_it_is_marked(verified):
    cfg, source = stubs(role="sent")
    assert is_own_work(cfg, source, item(verified)) is True


def test_a_change_that_is_no_message_is_still_known_by_the_authors_name():
    cfg, source = stubs()
    assert is_own_work(cfg, source, item(None, message=False)) is True
