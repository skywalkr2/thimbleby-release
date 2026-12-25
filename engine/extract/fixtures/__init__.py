"""Tiny files with made-up text, built in memory: what each reader checks itself on at startup, and what tests read.

Each builder takes the body text it should hold and makes the smallest file of its kind that has a title, a body, a
table or cells, a comment or a note, so a reader that has stopped working on any of them shows.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Callable
from xml.sax.saxutils import escape

from engine.extract import DOCUMENT, PDF, PRESENTATION, SPREADSHEET

AUTHOR = "Reviewer"
TITLE = "Harbor lantern plan"
BODY = "The lanterns are hung on the second quay before the evening tide."
CELL = "Mooring fee"
COMMENT = "Check the tide table before hanging them."
NOTE = "Mention the volunteer rota here."
DAY = "2026-12-31"  # the day a spreadsheet keeps as the number 46387, in a cell whose format shows a day

#: The names of the parts an Office file is written in, for the check files here and for tests that build others.
LINKS = "http://schemas.openxmlformats.org/package/2006/relationships"
KINDS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
TWO_FORMS = "http://schemas.openxmlformats.org/markup-compatibility/2006"
DRAWN = "http://schemas.openxmlformats.org/drawingml/2006/main"
SLIDES = "http://schemas.openxmlformats.org/presentationml/2006/main"
_NS = f'xmlns="{LINKS}"'
_REL = KINDS
_TYPES = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="xml" ContentType="application/xml"/></Types>'
)


WORD = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def empty_document() -> bytes:
    """A document with one paragraph and nothing in it."""
    return _zip({"word/document.xml": f'<w:document xmlns:w="{WORD}"><w:body><w:p/></w:body></w:document>'})


def zipped(parts: dict[str, str]) -> bytes:
    """Any parts of text in a zip, with no checks on them, for files that are wrong on purpose."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, body in parts.items():
            archive.writestr(_entry(name), body)
    return buffer.getvalue()


def _zip(parts: dict[str, str]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(_entry("[Content_Types].xml"), _TYPES)
        for name, body in parts.items():
            archive.writestr(_entry(name), '<?xml version="1.0" encoding="UTF-8"?>' + body)
    return buffer.getvalue()


def _entry(name: str) -> zipfile.ZipInfo:
    """An entry with a fixed time, so the same parts always make the same bytes."""
    info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    return info


def _rels(*entries: tuple[str, str, str]) -> str:
    inner = "".join(f'<Relationship Id="{i}" Type="{_REL}/{kind}" Target="{target}"/>' for i, kind, target in entries)
    return f"<Relationships {_NS}>{inner}</Relationships>"


def _properties(by: str | None, saved_by: str | None) -> dict[str, str]:
    """The part that says who made an office file and who saved it last; no part when it says neither."""
    if by is None and saved_by is None:
        return {}
    made = f"<dc:creator>{escape(by)}</dc:creator>" if by is not None else ""
    saved = f"<cp:lastModifiedBy>{escape(saved_by)}</cp:lastModifiedBy>" if saved_by is not None else ""
    names = (
        'xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/"'
    )
    return {"docProps/core.xml": f"<cp:coreProperties {names}>{made}{saved}</cp:coreProperties>"}


def document(
    title: str = TITLE,
    body: str = BODY,
    comment: str = COMMENT,
    *,
    by: str | None = None,
    saved_by: str | None = None,
) -> bytes:
    w = f'xmlns:w="{WORD}"'
    paragraphs = f"<w:p><w:r><w:t>{escape(title)}</w:t></w:r></w:p><w:p><w:r><w:t>{escape(body)}</w:t></w:r></w:p>"
    table = (
        f"<w:tbl><w:tr><w:tc><w:p><w:r><w:t>{escape(CELL)}</w:t></w:r></w:p></w:tc>"
        "<w:tc><w:p><w:r><w:t>12</w:t></w:r></w:p></w:tc></w:tr></w:tbl>"
    )
    comments = (
        f'<w:comments {w}><w:comment w:id="0" w:author="{AUTHOR}">'
        f"<w:p><w:r><w:t>{escape(comment)}</w:t></w:r></w:p></w:comment></w:comments>"
    )
    return _zip(
        {
            "word/document.xml": f"<w:document {w}><w:body>{paragraphs}{table}</w:body></w:document>",
            "word/comments.xml": comments,
            **_properties(by, saved_by),
        }
    )


def spreadsheet(
    title: str = TITLE, comment: str = COMMENT, *, by: str | None = None, saved_by: str | None = None
) -> bytes:
    s = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    r = f'xmlns:r="{_REL}"'
    return _zip(
        {
            "xl/workbook.xml": (
                f'<workbook {s} {r}><sheets><sheet name="Costs" sheetId="1" r:id="rId1"/></sheets></workbook>'
            ),
            "xl/_rels/workbook.xml.rels": _rels(
                ("rId1", "worksheet", "worksheets/sheet1.xml"), ("rId2", "styles", "styles.xml")
            ),
            "xl/styles.xml": (f'<styleSheet {s}><cellXfs><xf numFmtId="0"/><xf numFmtId="14"/></cellXfs></styleSheet>'),
            "xl/sharedStrings.xml": f"<sst {s}><si><t>{escape(title)}</t></si><si><t>{escape(CELL)}</t></si></sst>",
            "xl/worksheets/sheet1.xml": (
                f'<worksheet {s}><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c></row>'
                '<row r="2"><c r="A2" t="s"><v>1</v></c><c r="B2"><v>12</v></c>'
                '<c r="C2" s="1"><v>46387</v></c></row></sheetData></worksheet>'
            ),
            "xl/worksheets/_rels/sheet1.xml.rels": _rels(("rId1", "comments", "../comments1.xml")),
            "xl/comments1.xml": (
                f"<comments {s}><authors><author>{AUTHOR}</author></authors><commentList>"
                f'<comment ref="B2" authorId="0"><text><r><t>{escape(comment)}</t></r></text></comment>'
                "</commentList></comments>"
            ),
            **_properties(by, saved_by),
        }
    )


def dated_spreadsheet(
    cells: dict[str, tuple[str, int]],
    *,
    from_1904: bool = False,
    styles: str | None = None,
    links: tuple[tuple[str, str], ...] = (),
) -> bytes:
    """A one-sheet spreadsheet of numbers, each cell its stored number and the id of its number format, as office
    programs keep dates, times and percentages. `styles` replaces the part that holds the formats, and `links` are
    what the sheet points to, by kind."""
    s = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    formats = "".join(f'<xf numFmtId="{number}"/>' for _, number in cells.values())
    row = "".join(f'<c r="{at}" s="{n}"><v>{value}</v></c>' for n, (at, (value, _)) in enumerate(cells.items()))
    counts = '<workbookPr date1904="1"/>' if from_1904 else ""
    return _zip(
        {
            "xl/workbook.xml": (
                f'<workbook {s} xmlns:r="{_REL}">{counts}<sheets><sheet name="Dates" sheetId="1" r:id="rId1"/></sheets>'
                "</workbook>"
            ),
            "xl/_rels/workbook.xml.rels": _rels(
                ("rId1", "worksheet", "worksheets/sheet1.xml"), ("rId2", "styles", "styles.xml")
            ),
            "xl/styles.xml": styles
            if styles is not None
            else f'<styleSheet {s}><cellStyleXfs count="1"><xf numFmtId="0"/></cellStyleXfs>'
            f"<cellXfs>{formats}</cellXfs></styleSheet>",
            "xl/worksheets/sheet1.xml": f'<worksheet {s}><sheetData><row r="1">{row}</row></sheetData></worksheet>',
            "xl/worksheets/_rels/sheet1.xml.rels": _rels(*((f"rId{n}", k, t) for n, (k, t) in enumerate(links, 1))),
        }
    )


def inflated_spreadsheet(rows: int, empty_cells: int, strings: int) -> bytes:
    """A small spreadsheet that unzips into far more than it is: rows of empty cells with attributes and many shared
    strings, then one last cell that says "end". For checking that reading it stays small in memory."""
    s = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    row = '<c r="A1" s="1" t="n"/>' * empty_cells
    body = "".join(f'<row r="{n}">{row}</row>' for n in range(1, rows + 1))
    last = f'<row r="{rows + 1}"><c r="A{rows + 1}" t="s"><v>0</v></c></row>'
    return _zip(
        {
            "xl/workbook.xml": (
                f'<workbook {s} xmlns:r="{_REL}"><sheets>'
                '<sheet name="Big" sheetId="1" r:id="rId1"/></sheets></workbook>'
            ),
            "xl/_rels/workbook.xml.rels": _rels(("rId1", "worksheet", "worksheets/sheet1.xml")),
            "xl/sharedStrings.xml": f"<sst {s}>" + "<si><t>end</t></si>" * strings + "</sst>",
            "xl/worksheets/sheet1.xml": f"<worksheet {s}><sheetData>{body}{last}</sheetData></worksheet>",
        }
    )


def sheets_of_empty_rows(sheets: int, rows: int, filler: int = 0) -> bytes:
    """A spreadsheet of many sheets named s1, s2 and on, each only rows that hold one empty cell, and, when asked,
    that many spaces of filler between the rows. Nothing in it is text to keep, so a reader with no bound walks all
    of it."""
    s = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    body = ('<row r="1"><c r="A1"/></row>' + " " * filler) * rows
    names = "".join(f'<sheet name="s{i}" sheetId="{i}" r:id="rId{i}"/>' for i in range(1, sheets + 1))
    parts = {
        "xl/workbook.xml": f'<workbook {s} xmlns:r="{_REL}"><sheets>{names}</sheets></workbook>',
        "xl/_rels/workbook.xml.rels": _rels(
            *((f"rId{i}", "worksheet", f"worksheets/sheet{i}.xml") for i in range(1, sheets + 1))
        ),
    }
    for i in range(1, sheets + 1):
        parts[f"xl/worksheets/sheet{i}.xml"] = f"<worksheet {s}><sheetData>{body}</sheetData></worksheet>"
    return _zip(parts)


def crowded_document(paragraphs: int) -> bytes:
    """A document whose body is only empty paragraphs, as many as asked."""
    return _zip(
        {
            "word/document.xml": f'<w:document xmlns:w="{WORD}"><w:body>'
            + "<w:p/>" * paragraphs
            + "</w:body></w:document>"
        }
    )


def presentation(
    title: str = TITLE,
    body: str = BODY,
    note: str = NOTE,
    *,
    by: str | None = None,
    saved_by: str | None = None,
) -> bytes:
    a = f'xmlns:a="{DRAWN}"'
    p = f'xmlns:p="{SLIDES}"'
    r = f'xmlns:r="{_REL}"'

    def paragraph(text: str) -> str:
        return f"<a:p><a:r><a:t>{escape(text)}</a:t></a:r></a:p>"

    slide = (
        f"<p:sld {a} {p}><p:cSld><p:spTree><p:sp><p:txBody>{paragraph(title)}{paragraph(body)}</p:txBody></p:sp>"
        f"<p:graphicFrame><a:graphic><a:graphicData><a:tbl><a:tr><a:tc><a:txBody>{paragraph(CELL)}</a:txBody></a:tc>"
        f"<a:tc><a:txBody>{paragraph('12')}</a:txBody></a:tc></a:tr></a:tbl></a:graphicData></a:graphic></p:graphicFrame>"
        "</p:spTree></p:cSld></p:sld>"
    )
    notes = (
        f"<p:notes {a} {p}><p:cSld><p:spTree><p:sp><p:txBody>"
        '<a:p><a:fld type="slidenum"><a:t>1</a:t></a:fld></a:p>'
        f"{paragraph(note)}</p:txBody></p:sp></p:spTree></p:cSld></p:notes>"
    )
    return _zip(
        {
            "ppt/presentation.xml": (
                f'<p:presentation {p} {r}><p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst></p:presentation>'
            ),
            "ppt/_rels/presentation.xml.rels": _rels(("rId1", "slide", "slides/slide1.xml")),
            "ppt/slides/slide1.xml": slide,
            "ppt/slides/_rels/slide1.xml.rels": _rels(("rId1", "notesSlide", "../notesSlides/notesSlide1.xml")),
            "ppt/notesSlides/notesSlide1.xml": notes,
            **_properties(by, saved_by),
        }
    )


def pdf(text: str = TITLE, *, by: str | None = None) -> bytes:
    """A one-page PDF whose page shows `text` in a standard font, and whose author field holds `by` when given."""
    safe = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({safe}) Tj ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    info = ""
    if by is not None:
        objects.append(f"<< /Author <{(chr(0xFEFF) + by).encode('utf-16-be').hex()}> >>")
        info = f" /Info {len(objects)} 0 R"
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1")
    start = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R{info} >>\nstartxref\n{start}\n%%EOF\n".encode()
    return bytes(out)


def text() -> bytes:
    return f"{TITLE}\n{BODY}\n".encode()


#: Each reader's own check: the kind, the file's media type, how to build it and the words that must come back.
CHECKS: dict[str, tuple[str, Callable[[], bytes], tuple[str, ...]]] = {
    "document": (DOCUMENT, document, (TITLE, BODY, CELL, COMMENT)),
    "spreadsheet": (SPREADSHEET, spreadsheet, (TITLE, CELL, COMMENT, DAY)),
    "presentation": (PRESENTATION, presentation, (TITLE, BODY, CELL, NOTE)),
    "pdf": (PDF, pdf, (TITLE,)),
    "text": ("text/plain", text, (TITLE, BODY)),
}
