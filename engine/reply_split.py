"""Conservatively separate new text, quoted history, and trailing signatures.

Original line endings and whitespace are preserved. Every input character occurs
in exactly one output field. Fields preserve their own source order, but their
concatenation does not reconstruct inline replies. Ambiguous text stays in new.
Unmarked text after an explicit history header is treated as quoted history;
an unmarked reply inside such history cannot always be distinguished from it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_CLOSING = (
    r"(?:(?:Kind |Best |Warm )?regards|Best(?: wishes)?|Thanks|Thank you|Many thanks|Cheers|Sincerely|Cordialement|"
    r"Bien à vous|Viele Grüße|Beste Grüße|Mit freundlichen Grüßen|Saludos|Un saludo|Cordiali saluti|Saluti|"
    r"Atenciosamente|Abraços)[,!]?"
)
# A one-word device footer, in the common mail languages; it counts only as the last line of the text.
_MOBILE = (
    r"Envoyé de mon \S+|Von meinem \S+ gesendet|Enviado desde mi \S+|Inviato da(?:l mio)? \S+|Enviado do meu \S+|"
    r"\S+から送信|发自我的\S+"
)


# The field names of a quoted header block, in the common mail languages, by what each field is. A desktop mail program
# writes the block in the language of its own screen, so history under one is recognised in that language too.
_FIELDS = {
    "from": r"From|Von|De|Da|Van|Från",
    "sent": r"Sent|Date|Gesendet|Datum|Envoyé|Enviado(?: el)?|Enviada(?: em)?|Inviato|Verzonden|Data|Skickat",
    "to": r"To|An|À|A|Para|Aan|Till",
    "cc": r"Cc|CC|Kopie|Copie|Con copia|Cópia|Kopia",
    "subject": r"Subject|Betreff|Objet|Asunto|Oggetto|Assunto|Onderwerp|Ämne",
}
_FROM_LINE = re.compile(rf"(?:{_FIELDS['from']}):\s*\S", re.I)
_FIELD_LINE = re.compile(
    "(" + "|".join(f"(?P<{name}>{words})" for name, words in _FIELDS.items()) + r"):\s*(.*)$", re.I
)
# A marker line that starts a quoted original or a forwarded message, in the common mail languages.
_ORIGINAL = (
    r"-{2,}\s*(?:Original Message|Ursprüngliche Nachricht|Originalnachricht|Message d'origine|Message original|"
    r"Mensaje original|Messaggio originale|Mensagem original|Oorspronkelijk bericht)\s*-{2,}"
)
_FORWARDED = (
    r"-{2,}\s*(?:Forwarded message|Weitergeleitete Nachricht|Message transféré|Message transmis|Mensaje reenviado|"
    r"Messaggio inoltrato|Mensagem encaminhada|Doorgestuurd bericht)\s*-{2,}"
)


#: A reply's "On <date>, <name> wrote:" line, read whole: "On", a space, anything, a space, "wrote" and a colon. Its
#: first and last spaces are one character each, so only the text between them can grow, and a line of many spaces is
#: read in time in line with its length (the same lines as "On", spaces, text, spaces, "wrote").
_ON_WROTE = re.compile(r"On\s.+\swrote\s*:", re.I)


_ORIGINAL_LINE = re.compile(_ORIGINAL, re.I)
_FORWARDED_LINE = re.compile(_FORWARDED, re.I)
_BEGIN_FORWARD = re.compile(r"Begin forwarded message:", re.I)
_RULE = re.compile(r"_{10,}")
_ON = re.compile(r"On\s+", re.I)
_CLOSING_LINE = re.compile(_CLOSING, re.I)
#: The first line of a confidentiality notice.
_NOTICE = re.compile(
    r"(?:This (?:e-?mail|message)(?: and (?:any |its )?attachments)? (?:is|are) confidential\b|"
    r"Confidentiality notice:\s*This (?:e-?mail|message)\b)",
    re.I,
)


def opens_from(line: str) -> bool:
    """Whether a line is the From line of a message's header, in any of the languages a quoted header is read in."""
    return _FROM_LINE.match(line.strip()) is not None


def header_field(line: str) -> bool:
    """Whether a line is a field of a message's header, such as its date or who it is to, in any of those languages."""
    return _FIELD_LINE.match(line.strip()) is not None


def opens_history(line: str) -> bool:
    """Whether a line, read alone, starts quoted history or a forwarded message: a quoted line, an original or
    forwarded message's marker, a reply's "On ... wrote:" line, or the From line of a header block."""
    current = line.strip()
    return (
        line.lstrip().startswith(">")
        or _ORIGINAL_LINE.fullmatch(current) is not None
        or _FORWARDED_LINE.fullmatch(current) is not None
        or _BEGIN_FORWARD.fullmatch(current) is not None
        or _ON_WROTE.fullmatch(current) is not None
        or _FROM_LINE.match(current) is not None
    )


def name_like(line: str) -> bool:
    """Whether a line reads as a signed name: up to four capitalized words and no closing punctuation."""
    words = line.split()
    return (
        1 <= len(words) <= 4 and all(word[:1].isupper() for word in words) and not line.endswith((".", "?", "!", ":"))
    )


@dataclass(frozen=True)
class Split:
    new: str
    quoted: str
    signature: str
    forwarded: bool


def split_message(text: str) -> Split:
    """Split a plain-text body into its new text, its quoted history and its signatures (see `line_groups`)."""
    lines, groups, forwarded = line_groups(text)
    return Split(
        new="".join(line for line, group in zip(lines, groups, strict=True) if group == "new"),
        quoted="".join(line for line, group in zip(lines, groups, strict=True) if group == "quoted"),
        signature="".join(line for line, group in zip(lines, groups, strict=True) if group == "signature"),
        forwarded=forwarded,
    )


def line_groups(text: str) -> tuple[list[str], list[str], bool]:
    """Each line of a plain-text body (with its ending), what each is ("new", "quoted" or "signature"), and whether the
    body forwards a message, without accessing external data or mutable state.

    Explicit > quoting is line-based, so unprefixed inline responses stay new.
    History headers switch to unmarked-history mode only when the first content
    line is not >-quoted. Forwarded is true for explicit forwarding markers,
    not merely for a reply's Original Message marker or Outlook header block.
    Recognized signatures are removed only from the end of a new-text run.
    """
    lines = text.splitlines(keepends=True)
    groups = ["new"] * len(lines)
    forwarded = False
    contents = [line.rstrip("\r\n") for line in lines]
    # Where the next line with text is at or after each line (len(lines) when none is), found once for the message so
    # no line looks ahead over a run of blank lines again.
    next_text = [len(lines)] * (len(lines) + 1)
    for at in range(len(lines) - 1, -1, -1):
        next_text[at] = at if contents[at].strip() else next_text[at + 1]

    def content(index: int) -> str:
        return contents[index]

    def quoted_line(index: int) -> bool:
        return content(index).lstrip().startswith(">")

    def header(index: int) -> tuple[int, bool]:
        current = content(index).strip()
        following = next_text[index + 1]
        upcoming = content(following).strip() if following < len(lines) else ""
        if _ORIGINAL_LINE.fullmatch(current):
            return 1, False
        # Outlook's separator rule counts only when a header block follows it.
        if _RULE.fullmatch(current) and _FROM_LINE.match(upcoming):
            return 1, False
        if _BEGIN_FORWARD.fullmatch(current) or _FORWARDED_LINE.fullmatch(current):
            return 1, True
        if _FROM_LINE.match(current):
            # A header block starts with From and holds From, Sent (or Date), To and Subject once each, in any order,
            # with Cc optional: Outlook writes Sent, other mail programs write Date and may put Subject before To.
            # A field met a second time (Cc aside) means this is no such block, so reading stops there.
            fields, last, twice = [], index, False
            for end in range(index, min(index + 12, len(lines))):
                field = _FIELD_LINE.match(content(end).strip())
                if field:
                    name = next(name for name in _FIELDS if field.group(name))
                    if name != "cc" and name in fields:
                        twice = True
                        break
                    fields.append(name)
                    last = end
                elif content(end).strip():
                    break
            required = [name for name in fields if name != "cc"]
            if (
                not twice
                and required
                and required[0] == "from"
                and sorted(required) == ["from", "sent", "subject", "to"]
            ):
                return last - index + 1, False
        if _ON.match(current):
            for length in range(1, min(4, len(lines) - index) + 1):
                joined = " ".join(content(part).strip() for part in range(index, index + length))
                if _ON_WROTE.fullmatch(joined):
                    date_hint = re.search(
                        r"\d|\b(?:Mon(?:day)?|Tue(?:sday)?|Wed(?:nesday)?|Thu(?:rsday)?|"
                        r"Fri(?:day)?|Sat(?:urday)?|Sun(?:day)?|Jan(?:uary)?|Feb(?:ruary)?|"
                        r"Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|"
                        r"Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?|yesterday|today)\b",
                        joined,
                        re.I,
                    )
                    following = next_text[index + length]
                    if date_hint or (following < len(lines) and quoted_line(following)):
                        return length, False
                    break
                if not content(index + length - 1).strip() or quoted_line(index + length - 1):
                    break
        # A "<name or address> wrote:" line, in any of the common mail languages, counts only when quoted lines
        # follow it. The German form ends in a colon after more words; that is checked first, so a line with many
        # "schrieb" in it is read once.
        if following < len(lines) and quoted_line(following):
            attribution = re.fullmatch(
                r"\S.*\s(?:wrote|a\s+écrit|escribió|ha\s+scritto|escreveu|schreef)\s*:|(?=.*:\Z)\S.*\sschrieb\s.*:",
                current,
                re.I,
            )
            if attribution:
                return 1, False
        return 0, False

    index = 0
    history = False
    whole_forward = False
    while index < len(lines):
        if whole_forward:
            # Everything after a forwarding marker and its From line is the forwarded message, its own quotes and
            # signature included.
            groups[index] = "quoted"
            index += 1
            continue
        if quoted_line(index):
            groups[index] = "quoted"
            history = False
            index += 1
            continue
        length, is_forward = header(index)
        if length:
            forwarded = forwarded or is_forward
            for part in range(index, index + length):
                groups[part] = "quoted"
            index += length
            following = next_text[index]
            whole_forward = is_forward and following < len(lines) and _FROM_LINE.match(content(following).strip())
            history = following < len(lines) and not quoted_line(following)
            continue
        if history:
            groups[index] = "quoted"
        index += 1

    # Inspect each new-text run separately to avoid swallowing inline replies.
    index = 0
    while index < len(lines):
        if groups[index] != "new":
            index += 1
            continue
        end = index
        while end < len(lines) and groups[end] == "new":
            end += 1
        last = end - 1
        while last >= index and not content(last).strip():
            last -= 1
        # For each line of the run, worked out once from the end of the run: how many lines with text follow it up to
        # the run's last line with text, the first of them, and whether it starts an unbroken block of lines with text
        # that reaches that last line.
        after = [0] * (last - index + 2)
        first_after: list[str] = [""] * (last - index + 2)
        unbroken = [True] * (last - index + 2)
        for part in range(last, index - 1, -1):
            at = part - index
            following = content(part + 1).strip() if part < last else ""
            after[at] = after[at + 1] + (1 if following else 0)
            first_after[at] = following or first_after[at + 1]
            unbroken[at] = bool(content(part).strip()) and unbroken[at + 1]
        no_detail = False
        for part in range(index, last + 1):
            current = content(part)
            at = part - index
            rest_count, rest_first = after[at], first_after[at]
            standard = current == "-- " or (
                current.strip() == "--" and rest_count and rest_count <= 10 and name_like(rest_first)
            )
            # A conventional closing followed by a short contiguous block that starts with a name.
            closing = (
                1 <= rest_count <= 4
                and _CLOSING_LINE.fullmatch(current.strip()) is not None
                and name_like(rest_first)
                and unbroken[at]
            )
            mobile = part == last and (
                re.fullmatch(
                    r"Sent from my (?:iPhone|iPad|Android(?: phone)?|Galaxy|Pixel|MacBook|phone|tablet|mobile device)"
                    r"(?:[ .,!].*)?",
                    current.strip(),
                    re.I,
                )
                is not None
                or re.fullmatch(_MOBILE, current.strip(), re.I) is not None
            )
            legal = _NOTICE.match(current.strip())
            # A notice's lines are joined only for a line that starts one and runs unbroken to the end. Once that
            # finds no detail, no later line of the run can (its lines are part of the same text), so none is joined.
            legal_detail = None
            if legal and unbroken[at] and not no_detail:
                legal_detail = re.search(
                    r"intended recipient|unauthorized|received .{0,20}error",
                    " ".join(content(tail) for tail in range(part, last + 1)),
                    re.I,
                )
                no_detail = legal_detail is None
            if standard or closing or mobile or legal_detail:
                # A postscript after the signature is still the writer's text.
                for tail in range(part, end):
                    if re.match(r"P\.?\s?S\b", content(tail).strip()):
                        break
                    groups[tail] = "signature"
                break
        index = end

    return lines, groups, forwarded


#: The words a watcher's own first line begins with.
_WRAPPERS = ("New in ", "Changed in ")


def handed_in(text: str) -> str:
    """The message itself inside what a watcher handed in: its text after the line that says it is new, or after the
    words that say what it now reads for a changed one."""
    marker = "\nIt now reads:\n"
    if text.startswith("Changed in ") and marker in text:
        return text.split(marker, 1)[1]
    if text.startswith(_WRAPPERS):
        head, _, rest = text.partition("\n\n")
        return rest if head.strip() else text
    return text
