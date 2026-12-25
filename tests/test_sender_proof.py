"""The receiving server's sender check is read as RFC 8601 lays it out (S-1555): only a positive result for the From
address's own domain proves a mail is from the person; text the sender controls never replaces the server's result,
and a mail with two From headers or two mailboxes in From is never proven. Only a header the person's own mail service
wrote is read at all (S-1556, S-1611): when that isn't certain, the sender is unproven."""

from email import message_from_string
from email.message import Message

import pytest

from engine.connectors.mailbox import MailboxSettings, ResultsService, message_item, results_service, sender_verified

FROM = "Wren Halloway <wren@example.com>"
#: The person's own mail service in these tests, by the name it writes its results under.
OWN = ResultsService(("mx.example.net",), ("mx.example.net",))
PASS = "dmarc=pass header.from=example.com"


def _mail(*results: str | None, froms: tuple[str, ...] = (FROM,)) -> Message:
    """A message with these results headers, the topmost first."""
    head = [f"Authentication-Results: {value}" for value in results if value is not None]
    head += [f"From: {value}" for value in froms]
    return message_from_string("\n".join([*head, "Subject: Proofs", "", "The proofs are ready."]))


@pytest.mark.parametrize(
    ("results", "expected"),
    [
        ("mx.example.net; dmarc=pass header.from=example.com", True),
        ("mx.example.net; dkim=pass header.d=example.com; dmarc=none", True),
        ("mx.example.net; dmarc=fail header.from=example.com", False),
        ("mx.example.net; spf=fail smtp.mailfrom=example.com", False),
        ("mx.example.net; spf=softfail smtp.mailfrom=example.com", False),
        ("mx.example.net; dmarc=none; spf=pass smtp.mailfrom=other.example.org", None),
        ("mx.example.net; dkim=pass header.d=other.example.org", None),
        ("mx.example.net; dmarc=pass header.from=other.example.org", None),
        (None, None),
    ],
)
def test_only_a_pass_for_the_from_domain_proves_the_sender(results, expected):
    assert sender_verified(_mail(results), service=OWN) is expected


def test_a_sender_written_pass_in_a_comment_or_property_never_replaces_the_servers_fail():
    results = (
        'mx.example.net; dmarc=fail (dmarc=pass) header.from=example.com; spf=pass smtp.mailfrom="dmarc=pass@x.example"'
    )
    assert sender_verified(_mail(results), service=OWN) is False
    crafted = _mail("mx.example.net; spf=pass smtp.helo=dmarc=pass header.from=example.com")
    assert sender_verified(crafted, service=OWN) is None


def test_two_from_headers_or_two_mailboxes_in_from_are_never_proven():
    proof = "mx.example.net; dmarc=pass header.from=example.com"
    assert sender_verified(_mail(proof, froms=(FROM, "Ilse <ilse@example.org>")), service=OWN) is None
    assert sender_verified(_mail(proof, froms=(f"{FROM}, Ilse <ilse@example.org>",)), service=OWN) is None


@pytest.mark.parametrize(
    "headers",
    [
        (f"mx.sender.example.org; {PASS}",),  # another server's, the sender's own perhaps
        (f"mx.sender.example.org; {PASS}", f"mx.example.net; {PASS}"),  # above the service's own: not where it writes
        (PASS,),  # no name at all
        (f"; {PASS}",),
        (f"(mx.example.net) other.example.org; {PASS}",),  # the service's name in a comment
        (f"mx.example.net.example.org; {PASS}",),  # a longer name that starts like it
        (
            "mx.example.net; none",
            f"mx.example.net; {PASS}",
        ),  # the service found nothing; the pass below is the sender's
        ("mx.example.net; spf=pass smtp.mailfrom=other.example.org", f"mx.example.net; {PASS}"),
    ],
)
def test_a_pass_that_is_not_certainly_the_persons_own_services_proves_nothing(headers):
    assert sender_verified(_mail(*headers), service=OWN) is None


def test_a_forged_pass_below_the_services_own_fail_changes_nothing():
    assert (
        sender_verified(
            _mail("mx.example.net; dmarc=fail header.from=example.com", f"mx.example.net; {PASS}"), service=OWN
        )
        is False
    )
    assert sender_verified(_mail(f"mx.example.net; {PASS}", f"mx.other.example.org; {PASS}"), service=OWN) is True


def test_with_no_known_mail_service_no_sender_is_proven():
    assert sender_verified(_mail(f"mx.example.net; {PASS}")) is None
    raw = _mail(f"mx.example.net; {PASS}").as_bytes()
    item = message_item(b"Message-ID: <a@example.com>\n" + raw)
    assert item is not None and item.message is not None and item.message.sender_verified is None


def _service(host: str, name: str = "") -> ResultsService | None:
    return results_service(MailboxSettings(host=host, user="wren", password="env:P", results_name=name))


def test_a_mailbox_knows_its_own_service_by_the_server_signed_in_to_or_by_its_setting():
    gmail = _service("IMAP.gmail.com")
    assert sender_verified(_mail(f"mx.google.com; {PASS}"), service=gmail) is True
    assert sender_verified(_mail(f"mx.example.net; {PASS}"), service=gmail) is None
    assert _service("mail.example.com") is None, "a server the app doesn't know proves nobody"
    assert _service("imap.gmail.com.example.org") is None
    given = _service("mail.example.com", "MX.example.net")
    assert sender_verified(_mail(f"mx.example.net; {PASS}"), service=given) is True
    under = _service("mail.example.com", "*.example.net")
    assert sender_verified(_mail(f"mx7.example.net; {PASS}"), service=under) is True
    assert sender_verified(_mail(f"example.net; {PASS}"), service=under) is None


def test_a_service_that_writes_one_header_for_each_check_is_read_by_the_one_that_holds_the_senders_result():
    icloud = _service("imap.mail.me.com")
    first = ("bimi.icloud.com; bimi=skipped", "arc.icloud.com; arc=none")
    after = ("dkim-verifier.icloud.com; dkim=pass header.d=example.com", "spf.icloud.com; spf=pass")
    assert sender_verified(_mail(*first, f"dmarc.icloud.com; {PASS}", *after), service=icloud) is True
    assert (
        sender_verified(_mail(*first, "dmarc.icloud.com; dmarc=fail header.from=example.com", *after), service=icloud)
        is False
    )
    # With no result of its own for the sender's policy, one further down is the sender's.
    assert sender_verified(_mail(*first, *after, f"dmarc.icloud.com; {PASS}"), service=icloud) is None

    fastmail = _service("imap.fastmail.com")
    name = "stl-mx-04.messagingengine.com"
    others = (f"{name}; x-csa=none; x-ptr=pass", f"{name}; bimi=skipped", f"{name}; arc=none")
    assert sender_verified(_mail(*others, f"{name}; dkim=pass header.d=example.com; {PASS}"), service=fastmail) is True
    assert sender_verified(_mail(*others, "mx.example.org; " + PASS), service=fastmail) is None
