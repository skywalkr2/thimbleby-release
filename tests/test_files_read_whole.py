"""An ordinary spreadsheet, document or text file is read whole, or its text says what was left out (S-2289). Two
files in `tests/fixtures/office/` were saved by an office program; the rest are built as such programs write them."""

import time
from pathlib import Path

import pytest

from engine.extract import DOCUMENT, PRESENTATION, SPREADSHEET, fixtures, read_file
from engine.extract.core import CUT_MARK, ExtractError
from engine.extract.sheet_formats import shown_as

OFFICE = Path(__file__).parent / "fixtures" / "office"
BIG = {"max_chars": 20_000, "max_bytes": 10 * 1024 * 1024}
W = f'xmlns:w="{fixtures.WORD}"'
RELS = fixtures.KINDS
MC = f'xmlns:mc="{fixtures.TWO_FORMS}"'


def office(name, media_type):
    return read_file((OFFICE / name).read_bytes(), name, media_type, **BIG).text


def rels(*entries):
    inner = "".join(f'<Relationship Id="r{n}" Type="{RELS}/{k}" Target="{t}"/>' for n, (k, t) in enumerate(entries))
    return f'<Relationships xmlns="{fixtures.LINKS}">{inner}</Relationships>'


def p(text, inside=""):
    return f"<w:p><w:r><w:t>{text}</w:t>{inside}</w:r></w:p>"


def document(body, links=(), **parts):
    return fixtures.zipped(
        {
            "word/document.xml": f"<w:document {W} {MC}><w:body>{body}</w:body></w:document>",
            "word/_rels/document.xml.rels": rels(*links),
            **{f"word/{name}.xml": xml for name, xml in parts.items()},
        }
    )


def lines(data, media_type=DOCUMENT, **limits):
    return read_file(data, "check", media_type, **{**BIG, **limits}).text.splitlines()


# ---- the two files an office program saved ----


def test_a_saved_spreadsheets_dates_times_and_percentages_are_read_as_such_and_its_hidden_sheet_is_marked():
    text = office("seed-swap-tasks.xlsx", SPREADSHEET)
    assert "B6: Label the bean packets | C6: 2027-03-01 | D6: 14:30 | E6: 15%" in text
    assert "C7: 2027-03-02 | D7: 09:15 | E7: 50%" in text
    assert "Sheet: Tasks\n" in text and "Sheet: Storage (hidden)\n" in text


def test_a_saved_documents_footnote_and_header_are_read_and_its_text_box_once():
    text = office("seed-swap-guide.docx", DOCUMENT)
    assert text.count("Return the brass scoop to the blue drawer.") == 1
    assert "\nFootnote 1: " in text and text.count("Header: DRAFT") == 1


# ---- spreadsheets ----


@pytest.mark.parametrize(
    ("value", "code", "shown"),
    [
        ("46387", "m/d/yyyy", "2026-12-31"),
        ("46387", r"[$-409]d\-mmm\-yy;@", "2026-12-31"),
        ("46387", '[$-F800]dddd", "mmmm dd", "yyyy', "2026-12-31"),
        ("46387", "mmm yyyy", "2026-12"),
        ("46387", "yyyy", "2026"),
        ("46387.604166666664", "yyyy-mm-dd hh:mm", "2026-12-31 14:30"),
        ("46387.99999999", "m/d/yy h:mm", "2027-01-01 00:00"),  # a hair before midnight is midnight
        ("0.60416666666666663", "h:mm AM/PM", "14:30"),
        ("0.604282407407407", "h:mm:ss", "14:30:10"),
        ("1.5625", "[h]:mm", "37:30"),
        ("0.0628472222222222", "mm:ss.0", "01:30:30"),
        ("60", "m/d/yyyy", "1900-02-29"),  # the day such programs count that never was
        ("59", "m/d/yyyy", "1900-02-28"),
        ("0.15", "0%", "15%"),
        ("0.1534", "0%", "15.34%"),
        ("-0.075", "0.0%", "-7.5%"),
        ("1", "0%", "100%"),
        # numbers stay as they are stored
        ("46387", "General", None),
        ("46387", '#,##0 "days"', None),
        ("46387", r"0\d", None),
        ("46387", "[Red]#,##0.00;[Blue]-#,##0.00", None),
        ("46387", "0.00E+00", None),
        ("46387", '"%"0', None),
        ("46387", "@", None),
        ("-5", "m/d/yyyy", None),  # no such day: the program itself shows none
        ("99999999", "m/d/yyyy", None),
        ("not a number", "m/d/yyyy", None),
        ("1e400", "m/d/yyyy", None),
        ("nan", "0%", None),
        ("1e30", "0%", None),
    ],
)
def test_a_cells_number_format_decides_how_its_number_is_written(value, code, shown):
    assert shown_as(value, code) == shown


def test_a_workbook_that_counts_days_from_1904_is_read_by_its_own_count():
    assert shown_as("44925", "m/d/yyyy", from_1904=True) == "2026-12-31"
    data = fixtures.dated_spreadsheet({"A1": ("44925", 14)}, from_1904=True)
    assert "A1: 2026-12-31" in read_file(data, "a.xlsx", SPREADSHEET, **BIG).text


def test_the_formats_every_program_knows_by_number_need_no_code():
    data = fixtures.dated_spreadsheet({"A1": ("46387", 14), "B1": ("0.15", 9), "C1": ("0.5", 20), "D1": ("46387", 1)})
    assert "A1: 2026-12-31 | B1: 15% | C1: 12:00 | D1: 46387" in read_file(data, "a.xlsx", SPREADSHEET, **BIG).text


def test_formats_that_cant_be_read_are_said_and_the_cells_are_still_read():
    data = fixtures.dated_spreadsheet({"A1": ("46387", 14)}, styles="<styleSheet")
    text = read_file(data, "a.xlsx", SPREADSHEET, **BIG).text
    assert "A1: 46387" in text and text.splitlines()[-1].startswith("(not read: ") and "dates" in text


def test_a_sheet_says_that_it_holds_charts_or_pictures():
    data = fixtures.dated_spreadsheet({"A1": ("1", 0)}, links=(("drawing", "../drawings/drawing1.xml"),))
    assert lines(data, SPREADSHEET)[-1] == "(not read: charts, pictures and shapes on its sheets)"


# ---- documents ----


def control(inner):
    return f"<w:sdt><w:sdtPr/><w:sdtContent>{inner}</w:sdtContent></w:sdt>"


def test_a_filled_in_cell_and_a_row_inside_content_controls_are_read():
    cell = "<w:tc>" + p("{}") + "</w:tc>"
    body = (
        "<w:tbl>"
        f"<w:tr>{cell.format('Start date')}{control(cell.format('1 March 2027'))}</w:tr>"
        + control(f"<w:tr>{cell.format('Fee')}{cell.format('500')}</w:tr>")
        + f"<w:customXml>{control('<w:tr>' + cell.format('Place') + cell.format('Quay') + '</w:tr>')}</w:customXml>"
        + "</w:tbl>"
    )
    assert lines(document(body)) == ["Start date | 1 March 2027", "Fee | 500", "Place | Quay"]


def test_footnotes_endnotes_headers_and_footers_follow_the_text_under_their_own_names():
    mark = '<w:footnote w:type="separator" w:id="-1"><w:p><w:r><w:separator/></w:r></w:p></w:footnote>'
    data = document(
        p("The fee is capped."),
        (
            ("header", "header1.xml"),
            ("header", "header2.xml"),
            ("footer", "footer1.xml"),
            ("footnotes", "footnotes.xml"),
        ),
        footnotes=f'<w:footnotes {W}>{mark}<w:footnote w:id="2">{p("Except in December")}</w:footnote></w:footnotes>',
        endnotes=f'<w:endnotes {W}><w:endnote w:id="1">{p("Agreed in May")}</w:endnote></w:endnotes>',
        header1=f"<w:hdr {W}>{p('DRAFT')}</w:hdr>",
        header2=f"<w:hdr {W}>{p('DRAFT')}</w:hdr>",
        footer1=f"<w:ftr {W}>{p('Harbor office')}</w:ftr>",
    )
    assert lines(data) == [
        "The fee is capped.",
        "Footnote 1: Except in December",
        "Endnote 1: Agreed in May",
        "Header: DRAFT",
        "Footer: Harbor office",
    ]


def box(text):
    """A text box as office programs write it: the drawing, and the older form of the same box beside it."""
    content = f"<w:txbxContent>{text}</w:txbxContent>"
    return (
        f'<mc:AlternateContent><mc:Choice Requires="wps"><w:drawing>{content}</w:drawing></mc:Choice>'
        f"<mc:Fallback><w:pict>{content}</w:pict></mc:Fallback></mc:AlternateContent>"
    )


def test_a_text_boxs_words_are_read_once_and_apart_from_the_paragraph_that_holds_it():
    cell = f"<w:tbl><w:tr><w:tc>{p('In a cell', box(p('Boxed in a cell')))}</w:tc></w:tr></w:tbl>"
    data = document(p("Pay 500", box(p("First line") + p("Second line", box(p("A box in the box"))))) + cell)
    assert lines(data) == ["Pay 500", "First line", "Second line", "A box in the box", "In a cell Boxed in a cell"]


def test_a_forms_older_choices_and_a_watermark_are_read():
    choice = (
        '<w:fldChar w:fldCharType="begin"><w:ffData><w:ddList><w:result w:val="1"/><w:listEntry w:val="Monthly"/>'
        '<w:listEntry w:val="Weekly"/></w:ddList></w:ffData></w:fldChar>'
    )
    watermark = (
        '<w:pict><v:shape xmlns:v="urn:schemas-microsoft-com:vml"><v:textpath string="COPY"/></v:shape></w:pict>'
    )
    data = document(p("Paid: ", choice), (("header", "header1.xml"),), header1=f"<w:hdr {W}>{p('', watermark)}</w:hdr>")
    assert lines(data) == ["Paid: Weekly", "Header: COPY"]


def test_what_a_document_holds_that_isnt_read_is_said_in_one_line():
    links = (("image", "media/image1.png"), ("image", "media/image2.png"), ("chart", "charts/chart1.xml"))
    data = document(p("The plan"), links, footnotes="<w:footnotes")
    assert lines(data) == ["The plan", "(not read: footnotes, pictures and charts)"]
    # Nothing but a picture is still a file with no text, never one line that says so.
    with pytest.raises(ExtractError, match="no text"):
        lines(document("<w:p/>", links))


def test_a_slides_shape_written_in_two_forms_is_read_once():
    a = f'xmlns:a="{fixtures.DRAWN}"'
    said = "<a:p><a:r><a:t>Lower the lantern</a:t></a:r></a:p>"
    twice = f"<mc:AlternateContent><mc:Choice>{said}</mc:Choice><mc:Fallback>{said}</mc:Fallback></mc:AlternateContent>"
    ns = f'{a} {MC} xmlns:p="{fixtures.SLIDES}"'
    data = fixtures.zipped(
        {
            "ppt/presentation.xml": f'<p:presentation {ns} xmlns:r="{RELS}"><p:sldIdLst><p:sldId id="1" r:id="r0"/>'
            "</p:sldIdLst></p:presentation>",
            "ppt/_rels/presentation.xml.rels": rels(("slide", "slides/slide1.xml")),
            "ppt/slides/slide1.xml": f'<p:sld {ns} show="0"><p:cSld>{twice}</p:cSld></p:sld>',
            "ppt/slides/_rels/slide1.xml.rels": rels(("image", "../media/image1.png")),
        }
    )
    assert lines(data, PRESENTATION) == ["Slide 1 (hidden):", "Lower the lantern", "(not read: pictures)"]


# ---- the bounds on a hostile file hold for the new parts too ----


@pytest.mark.parametrize("part", ["footnotes", "endnotes", "header1", "footer1"])
def test_a_new_part_built_to_stall_is_left_out_quickly_and_one_with_unsafe_markup_refuses_the_file(part):
    links = (("header", "header1.xml"), ("footer", "footer1.xml"))
    long_name = "u" * 400_000
    stall = f'<w:x {W} xmlns:n="{long_name}">' + "<n:a/>" * 60_000 + "</w:x>"
    start = time.perf_counter()
    found = lines(document(p("The plan"), links, **{part: stall}))
    assert found[0] == "The plan" and found[-1].startswith("(not read: ")
    assert time.perf_counter() - start < 2
    unsafe = f'<!DOCTYPE d [<!ENTITY a "aaaa">]><w:x {W}/>'
    with pytest.raises(ExtractError, match="isn't safe"):
        lines(document(p("The plan"), links, **{part: unsafe}))


def test_boxes_inside_boxes_and_a_long_note_stay_within_the_text_limit():
    text = "word " * 4000
    nested = p(text)
    for _ in range(40):
        nested = p("level", f"<w:drawing><w:txbxContent>{nested}</w:txbxContent></w:drawing>")
    notes = f'<w:footnotes {W}><w:footnote w:id="1">{p(text)}</w:footnote></w:footnotes>'
    start = time.perf_counter()
    read = read_file(document(nested, footnotes=notes), "a.docx", DOCUMENT, max_chars=1000, max_bytes=10**8)
    assert read.cut and read.text.endswith(CUT_MARK) and len(read.text) <= 1000 + len(CUT_MARK) + 1
    assert time.perf_counter() - start < 2


def test_a_workbooks_formats_built_to_stall_are_left_out_quickly():
    styles = "<styleSheet><cellXfs>" + '<xf numFmtId="14"/>' * 900_000 + "</cellXfs></styleSheet>"
    start = time.perf_counter()
    found = lines(fixtures.dated_spreadsheet({"A1": ("46387", 14)}, styles=styles), SPREADSHEET)
    assert "A1: 46387" in found[1] and found[-1].startswith("(not read: ")
    assert time.perf_counter() - start < 5
    long_code = '<styleSheet><numFmts><numFmt numFmtId="200" formatCode="' + "[" * 200_000
    long_code += '"/></numFmts><cellXfs><xf numFmtId="200"/></cellXfs></styleSheet>'
    start = time.perf_counter()
    lines(fixtures.dated_spreadsheet({f"A{n}": ("46387", 14) for n in range(1, 400)}, styles=long_code), SPREADSHEET)
    assert time.perf_counter() - start < 2


# ---- text ----

NAMES = "Name;City\nJosé Muñoz;Málaga\nFee;12 €\n"


@pytest.mark.parametrize(
    ("data", "name", "media_type"),
    [
        (NAMES.encode("cp1252"), "people.csv", "text/csv"),
        (NAMES.encode("cp1252"), "people.csv", ""),
        (NAMES.encode("cp1252"), "people.csv", "application/vnd.ms-excel"),  # what a browser may say of a .csv
        (NAMES.encode("utf-16"), "people.txt", "text/plain"),
        (b"\xfe\xff" + NAMES.encode("utf-16-be"), "people.txt", "text/plain"),
        (NAMES.encode("utf-8-sig"), "people.csv", "text/csv"),
        (NAMES.encode("iso8859-15"), "people.csv", "text/csv; charset=ISO-8859-15"),
        (NAMES.encode("utf-8"), "people.csv", "text/csv; charset=windows-1252"),  # said wrongly, and it is UTF-8
        (NAMES.encode("utf-8"), "people.csv", "text/csv; charset=no-such-thing"),
    ],
)
def test_text_saved_in_the_encodings_programs_use_is_read(data, name, media_type):
    assert read_file(data, name, media_type, **BIG).text.replace("\r\n", "\n").strip() == NAMES.strip()


def test_a_page_is_read_in_the_encoding_it_declares():
    for declared, codec in (("windows-1251", "cp1251"), ("shift_jis", "shift_jis"), ("iso-2022-jp", "iso2022_jp")):
        word = "Привет" if codec == "cp1251" else "こんにちは"
        for tag in (
            f'<meta charset="{declared}">',
            f'<meta http-equiv="Content-Type" content="text/html; charset={declared}">',
        ):
            page = f"<html><head>{tag}</head><body><p>{word}</p></body></html>".encode(codec)
            assert read_file(page, "a.html", "text/html", **BIG).text == word


ORDERS = (
    '<?xml version="1.0" encoding="{0}"?>\n<orders><order due="2027-03-01">Bean packets, 12 crates</order></orders>'
)
PAGE = '<html><head><meta charset="{0}"></head><body><p>Pay by 1 March 2027</p></body></html>'


@pytest.mark.parametrize("ending", ["", "\n"], ids=["even-or-odd", "the-other"])
@pytest.mark.parametrize("declared", ["utf-16", "UTF-16LE", "utf-16be", "utf-32"])
def test_a_file_that_says_utf_16_and_is_saved_as_plain_text_is_read_as_what_it_is(declared, ending):
    """Many programs write "utf-16" on XML they then save as UTF-8, whatever the number of its bytes."""
    text = ORDERS.format(declared) + ending
    for saved in ("utf-8", "cp1252"):
        written = text.replace("Bean", "Käse").encode(saved)
        assert read_file(written, "o.xml", "text/xml", **BIG).text.strip() == text.replace("Bean", "Käse").strip()
        assert read_file(written, "o.xml", f"text/xml; charset={declared}", **BIG).text.count("12 crates") == 1
    page = (PAGE.format(declared) + ending).encode()
    assert read_file(page, "a.html", "text/html", **BIG).text == "Pay by 1 March 2027"


@pytest.mark.parametrize("codec", ["utf-16", "utf-16-le", "utf-16-be"])
def test_a_file_that_is_utf_16_is_read_with_and_without_its_mark(codec):
    text = ORDERS.format("utf-16").replace("Bean", "Käse")
    assert read_file(text.encode(codec), "o.xml", "text/xml", **BIG).text == text
    assert read_file(PAGE.format("utf-16").encode(codec), "a.html", "text/html", **BIG).text == "Pay by 1 March 2027"
    listed = read_file(NAMES.encode(codec), "people.csv", "text/csv; charset=utf-16", **BIG).text
    assert listed.strip() == NAMES.strip()


@pytest.mark.parametrize("data", [b"\x00\x01\x02\xff\xfe", b"\xff\xfe\x00 not utf-8 \x80", b"a\x00b\xe9"])
def test_bytes_that_are_no_text_are_still_refused(data):
    with pytest.raises(ExtractError, match="encoding that can be read"):
        read_file(data, "a.txt", "text/plain", **BIG)


def test_a_mailed_text_file_is_read_in_the_charset_its_part_declares_and_kept_under_its_plain_type():
    from email.message import EmailMessage

    from engine.connectors.mailbox import attachments

    message = EmailMessage()
    message.set_content("See the list.")
    message.add_attachment("Привет", subtype="plain", charset="koi8-r", filename="list.txt")
    [file] = attachments(message)
    assert read_file(file.data, file.name, file.media_type, **BIG).text.strip() == "Привет"


def test_a_folders_text_file_saved_in_the_windows_code_page_is_read(tmp_path):
    from engine.connectors import ConnectorContext, FolderSettings, _read_folder

    (tmp_path / "people.csv").write_bytes(NAMES.replace("\n", "\r\n").encode("cp1252"))
    context = ConnectorContext.__new__(ConnectorContext)
    object.__setattr__(context, "workspace_root", tmp_path)
    object.__setattr__(context, "file_max_bytes", None)
    poll = _read_folder(FolderSettings(path=str(tmp_path), patterns=["*.csv"]), {}, context)
    assert [i.text for i in poll.items] == [NAMES] and not poll.unreadable
