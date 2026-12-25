"""A mail body or a file built to take a reader's time is read in time in line with its size (S-1699).

Links or strikes opened one inside another were joined again at every close, so the time grew with the square of the
body; a PDF page's content was read whole however far it unzipped, and a drawing it repeated was read each time it
was drawn. Each hostile input is built here, small in memory, and each must read in under a second; ordinary bodies
and PDFs read as before.
"""

from __future__ import annotations

import re
import time
import zlib
from email.message import EmailMessage

import pytest

from engine.config import load_config
from engine.connectors.mailbox import message_item
from engine.extract import PDF, bounds_of, fixtures, read_file
from engine.extract.core import COULDNT_READ, CUT_MARK, MB, ExtractError, ReadBounds
from engine.extract.pdf import PAGE_NOT_READ, TOO_LARGE, _work, read_pdf
from engine.html_text import CROSSED_OUT, crossed_out, to_text
from tests.conftest import DEMO_B

FAST = 1.0
BIG = {"max_chars": 30000, "max_bytes": 10**8}
WEB = "https" + "://"
LINK = f'<a href="{WEB}example.com/page">'


def _seconds(run):
    started = time.perf_counter()
    result = run()
    return time.perf_counter() - started, result


def _nested(open_tag: str, close_tag: str, size: int, middle: str = "word") -> str:
    times = size // (len(open_tag) + len(close_tag))
    return "<html><body>" + open_tag * times + middle + close_tag * times + "</body></html>"


def _mail(html: str) -> bytes:
    message = EmailMessage()
    message["From"] = "sender@example.com"
    message["To"] = "reader@example.com"
    message["Subject"] = "Notes"
    message["Message-ID"] = "<notes-1@example.com>"
    message["Date"] = "Mon, 07 Dec 2026 10:00:00 +0000"
    message.set_content(html, subtype="html")
    return message.as_bytes()


def test_a_mail_body_of_links_nested_one_inside_another_is_read_fast():
    html = _nested(LINK, "</a>", 340_000)
    took, item = _seconds(lambda: message_item(_mail(html)))
    assert took < FAST, f"340 KB of nested links took {took:.2f} s"
    assert "word" in item.text and f"{WEB}example.com/page" in item.text


def test_a_body_or_file_of_nested_strikes_is_read_fast():
    size = 280_000
    html = _nested("<s>", "</s>", size)
    took, item = _seconds(lambda: message_item(_mail(html)))
    assert took < FAST, f"{size} bytes of nested strikes in a mail took {took:.2f} s"
    assert "word" in item.text
    took, read = _seconds(lambda: read_file(html.encode(), "notes.html", "text/html", **BIG))
    assert took < FAST, f"{size} bytes of nested strikes in a file took {took:.2f} s"
    assert read.text.startswith(CROSSED_OUT.split("{text}")[0])


def test_an_html_file_of_links_nested_one_inside_another_is_read_fast():
    html = _nested(LINK, "</a>", 680_000)
    took, read = _seconds(lambda: read_file(html.encode(), "notes.html", "text/html", **BIG))
    assert took < FAST, f"680 KB of nested links in a file took {took:.2f} s"
    assert "word" in read.text


def test_ordinary_bodies_read_as_before():
    html = (
        f'<p>See <a href="{WEB}example.com/plan">the plan</a> and '
        f'<a href="{WEB}example.com/x">{WEB}example.com/x</a>.</p>'
        "<p><s>Friday</s> Monday, <del>not <b>this</b> one</del></p>"
        f"<p><a href='{WEB}example.com/a'>outer <s>gone</s> link</a></p>"
    )
    assert to_text(html) == (
        f"See the plan ({WEB}example.com/plan) and {WEB}example.com/x.\n"
        f"{crossed_out('Friday')} Monday, {crossed_out('not this one')}\n"
        f"outer {crossed_out('gone')} link ({WEB}example.com/a)"
    )
    nested = "<s>a <s>b</s> c</s><s><s>d</s></s><s> </s>e"
    assert to_text(nested) == f"{crossed_out('a ' + crossed_out('b') + ' c')}{crossed_out(crossed_out('d'))}e"


# --- PDFs -------------------------------------------------------------------------------------------------------


def _zipped(unit: bytes, size: int, head: bytes = b"") -> bytes:
    """`head` and then `unit` repeated to `size` bytes or just past, zipped a block at a time so the whole is never
    held."""
    packer = zlib.compressobj(9)
    out = [packer.compress(head)]
    block = unit * max(1, 65536 // len(unit))
    written = 0
    while written < size:
        part = block[: (size - written + len(unit) - 1) // len(unit) * len(unit)]
        out.append(packer.compress(part))
        written += len(part)
    out.append(packer.flush())
    return b"".join(out)


def _pdf(pages: list[bytes], forms: dict[str, bytes] | None = None) -> bytes:
    """A PDF whose pages hold these zipped content streams, all with one standard font and these zipped drawings."""
    forms = forms or {}
    objects: list[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    def stream(data: bytes, extra: bytes = b"") -> bytes:
        return b"<< /Length %d /Filter /FlateDecode%s >>\nstream\n%s\nendstream" % (len(data), extra, data)

    catalog = add(b"")
    tree = add(b"")
    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    fonts = b"/Font << /F1 %d 0 R >>" % font
    named = {
        name: add(stream(data, b" /Type /XObject /Subtype /Form /BBox [0 0 612 792] /Resources << %s >>" % fonts))
        for name, data in forms.items()
    }
    drawings = b" /XObject << %s >>" % b" ".join(b"/%s %d 0 R" % (n.encode(), r) for n, r in named.items())
    kids = []
    for content in pages:
        body = add(stream(content))
        kids.append(
            add(
                b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 612 792] /Contents %d 0 R /Resources << %s%s >> >>"
                % (tree, body, fonts, drawings if named else b"")
            )
        )
    objects[catalog - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % tree
    objects[tree - 1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (
        b" ".join(b"%d 0 R" % k for k in kids),
        len(kids),
    )
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, catalog, start)
    return bytes(out)


def _words(words: str) -> bytes:
    return b"BT /F1 12 Tf 72 720 Td (%s) Tj ET\n" % words.encode()


def _text(words: str) -> bytes:
    return zlib.compress(_words(words))


DRAWING = b"0 0 m 10 10 l S\n"
#: Content that zips about a thousand times smaller.
SAVED = b"q Q\n"


def _hostile_pdfs() -> dict[str, bytes]:
    return {
        # About 41 KB that unzips to about 40 MB on one page.
        "one-page-40mb": _pdf([_zipped(SAVED, 40 * MB)]),
        # About 5 KB of four pages, each unzipping to about 5 MB.
        "four-pages-5mb": _pdf([_zipped(SAVED, 5 * MB)] * 4),
        # A page of a few words that draws one 100 KB drawing 5,000 times.
        "drawing-5000-times": _pdf(
            [_zipped(b"/X0 Do\n", 5000 * 7, head=_words("Cover"))], {"X0": _zipped(DRAWING, 100_000)}
        ),
    }


@pytest.mark.parametrize("name", ["one-page-40mb", "four-pages-5mb", "drawing-5000-times"])
def test_a_small_pdf_whose_pages_hold_far_more_than_their_bound_is_refused_fast(name):
    data = _hostile_pdfs()[name]
    assert len(data) < 60_000
    took, result = _seconds(lambda: _refusal(data))
    assert took < FAST, f"{name} ({len(data)} bytes) took {took:.2f} s"
    assert result.reason == TOO_LARGE and result.kind == "pdf"


def _refusal(data: bytes) -> ExtractError:
    with pytest.raises(ExtractError) as raised:
        read_file(data, "report.pdf", PDF, **BIG)
    return raised.value


def test_a_heavy_page_is_named_as_not_read_and_the_pages_beside_it_are_still_read():
    # The auditor's shape (S-1786): page 2 holds 1.5 MB of drawing and a figure. It was dropped with no word, so the
    # assistant answered as if the page wasn't there.
    heavy = _zipped(DRAWING, int(1.5 * MB), head=_words("Budget total: 4,200"))
    data = _pdf([_text("Summary of the quarter"), heavy, _text("Next steps: sign by Friday")])
    took, read = _seconds(lambda: read_file(data, "report.pdf", PDF, **BIG))
    assert took < FAST
    assert read.cut and read.text == (
        f"Page 1:\nSummary of the quarter\nPage 2: (not read: {PAGE_NOT_READ})\nPage 3:\nNext steps: sign by Friday"
        f"\n{CUT_MARK}"
    )
    lighter = _pdf([_text("First page"), _zipped(DRAWING, 5 * MB), _text("Third page")])
    assert read_file(lighter, "report.pdf", PDF, **BIG).text.splitlines()[2] == f"Page 2: (not read: {PAGE_NOT_READ})"


def test_a_pdf_stops_at_its_files_bound_keeping_its_text_and_saying_it_was_cut():
    bounds = ReadBounds(pdf_page_max_bytes=100_000, pdf_max_bytes=150_000, pdf_blank_pages=20)
    page = _zipped(DRAWING, 80_000, head=_words("Chart"))
    data = _pdf([_text("Summary"), page, page, _text("Never read")])
    read = read_pdf(data, 30000, bounds)
    assert read.cut and read.text == f"Page 1:\nSummary\nPage 2:\nChart\n{CUT_MARK}"


def test_a_pdf_stops_after_its_set_number_of_pages_with_no_text():
    bounds = ReadBounds(pdf_blank_pages=3)
    blank = _zipped(DRAWING, 1000)
    read = read_pdf(_pdf([_text("Cover"), blank, blank, blank, _text("Never read")]), 30000, bounds)
    assert read.cut and read.text == f"Page 1:\nCover\n{CUT_MARK}"
    with pytest.raises(ExtractError) as raised:
        read_file(_pdf([blank] * 3 + [_text("Never read")]), "scan.pdf", PDF, bounds=bounds, **BIG)
    assert "no text" in raised.value.reason


def test_ordinary_pdfs_read_as_before():
    assert read_file(fixtures.pdf(), "plan.pdf", PDF, **BIG).text == f"Page 1:\n{fixtures.TITLE}"
    pages = [_zipped(DRAWING, 20_000, head=_words(f"Section {n} of the plan")) for n in range(1, 31)]
    read = read_file(_pdf(pages), "plan.pdf", PDF, **BIG)
    assert not read.cut
    assert read.text.splitlines() == [line for n in range(1, 31) for line in (f"Page {n}:", f"Section {n} of the plan")]


def test_the_bounds_come_from_the_settings():
    files = load_config(DEMO_B / "config", env={}).storage.files
    assert bounds_of(files) == ReadBounds(
        pdf_page_max_bytes=int(files.read_pdf_page_max_mb * MB),
        pdf_max_bytes=int(files.read_pdf_max_mb * MB),
        pdf_blank_pages=files.read_pdf_blank_pages,
    )
    assert bounds_of(files) != ReadBounds()  # the made-up workspace sets its own file bound
    assert bounds_of(load_config(None, env={}).storage.files) == ReadBounds()


_WRONG = {
    "resources that are a number": (rb"/Resources << /Font", b"/Resources 12 /X << /Font"),
    "resources that are a list": (rb"/Resources << /Font", b"/Resources [1 2] /X << /Font"),
    "drawings that are a number": (rb"/XObject <<", b"/XObject 12 /X <<"),
    "drawings that are a list": (rb"/XObject <<", b"/XObject [1 2] /X <<"),
    "a drawing that is a number": (rb"/X0 \d+ 0 R", b"/X0 12"),
    "a drawing that is a word": (rb"/X0 \d+ 0 R", b"/X0 (word)"),
    "a page's content that is a number": (rb"/Contents \d+ 0 R", b"/Contents 12"),
    "a page's content that lists nothing readable": (rb"/Contents \d+ 0 R", b"/Contents [null 12 (word)]"),
}


@pytest.mark.parametrize("case", list(_WRONG))
def test_a_wrongly_made_pdf_is_never_blamed_on_the_app(case):
    found, instead = _WRONG[case]
    whole = _pdf([_text("The first page"), zlib.compress(_words("Cover") + b"/X0 Do\n")], {"X0": _text("Drawn")})
    changed, count = re.subn(found, instead, whole)
    assert count
    try:
        read_pdf(changed, 5000)  # read as far as it can be, or refused as damaged
    except ExtractError as err:
        assert err.reason != COULDNT_READ, err.place


def test_drawings_nested_far_too_deep_count_as_past_the_pages_bound():
    inner: dict[str, object] = {}
    for _ in range(2000):
        nested = _Drawing({"/Subtype": "/Form", "/Resources": inner})
        inner = {"/XObject": {"/X0": nested}}
    assert _work([_Drawing({})], inner, 100_000, set(), {}) > 100_000


class _Drawing(dict):
    """A drawing that draws the one named beside it."""

    _data = b"/X0 Do\n"

    def get_data(self) -> bytes:
        return self._data
