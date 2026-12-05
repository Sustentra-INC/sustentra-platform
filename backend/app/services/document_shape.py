"""What a document looks like, apart from what it says: a note from a person is not a bill.

A bill, a log or a statement states its quantities in labelled rows or table cells. A note (a
letter, a memo, an email body) states them inside sentences: "In February we used 4,120 therms".
Those numbers are what someone says they used, not source evidence, so a document of that shape
is never read as a fuel, electricity, refrigerant or thermal record, however many quantities and
dates it quotes.
"""

from __future__ import annotations

import re
from typing import Any

NOT_EVIDENCE_MESSAGE = (
    "This reads as a note written by a person, not a bill, a log or a record, so its numbers are not "
    "used as evidence. If it is one of those, set the document type."
)

# Memo and email header lines: they are labelled, but they do not make a document structured.
_HEADER_LABELS = {"to", "from", "cc", "bcc", "date", "re", "subject", "sent", "attn", "attention", "regarding"}
_LABEL_ROW = re.compile(r"^(?P<label>[^\W\d_][\w #/().&'-]{0,30}?)\s*:\s*\S")
_GAP = re.compile(r"\t|\s{3,}")
_GREETING = re.compile(
    r"^(hi|hello|hey|dear|good (morning|afternoon)|hallo|guten tag|sehr geehrte|bonjour|hola|buongiorno|"
    r"お世話になっております|拝啓|各位|您好)", re.I)
_SIGN_OFF = re.compile(
    r"^(thanks|thank you|regards|kind regards|best|best regards|sincerely|cheers|let me know|danke|"
    r"viele gr|mit freundlichen gr|merci|cordialement|gracias|saludos|grazie|よろしくお願い|敬具|此致)", re.I)
_MIN_LINES = 4
_MIN_SENTENCES = 3


def _is_sentence(line: str) -> bool:
    """A long, punctuated line of running text (a line of Chinese or Japanese has few or no spaces)."""

    words = len(line.split())
    long_enough = words >= 8 or (words <= 2 and len(line) >= 20)
    return long_enough and (line[-1] in ".!?。！？" or ", " in line or any(c in line for c in "、，"))


def looks_like_a_note(parser_output: dict[str, Any]) -> bool:
    """Whether the document is prose from a person: sentences, a greeting or sign-off or a memo
    header, and no labelled rows, columns, tables or sheet cells that a record would have."""

    if parser_output.get("tables") or parser_output.get("key_value_pairs"):
        return False
    if any(isinstance(r, dict) and r.get("sheet_name") for r in parser_output.get("source_references") or []):
        return False
    lines: list[str] = []
    for block in parser_output.get("text_blocks") or []:
        if isinstance(block, dict):
            if block.get("bounding_box"):
                return False  # a laid-out page (a PDF or a scan), not running text
            lines.extend(line.strip() for line in str(block.get("text") or "").splitlines())
    lines = [line for line in lines if line]
    if len(lines) < _MIN_LINES:
        return False

    headers = 0
    body: list[str] = []
    for line in lines:
        match = _LABEL_ROW.match(line)
        if match and match.group("label").strip().lower() in _HEADER_LABELS:
            headers += 1
            continue
        if match or _GAP.search(line):
            return False  # a labelled row or a column: structure a record has
        body.append(line)

    sentences = sum(1 for line in body if _is_sentence(line))
    cue = headers >= 2 or any(_GREETING.match(line) or _SIGN_OFF.match(line) for line in body)
    return cue and sentences >= _MIN_SENTENCES and sentences * 2 >= len(body)


# --- a contract is not a bill -----------------------------------------------------------------
CONTRACT_MESSAGE = (
    "This reads as a contract or agreement, not a bill, a log or a record, so it is not used as evidence. "
    "If it is one of those, set the document type."
)
# The heading of an agreement: a short line with no colon and no digit whose last word is "agreement" or
# "contract" ("ELECTRIC SERVICE AGREEMENT", "Fuel Supply Agreement"). "Contract Account", "Contract Number",
# "Contract #4471" and "Contract Date:" are bill labels, not headings.
_CONTRACT_TITLE = re.compile(r"^[^:\d#]{0,58}\b(?:agreement|contract)\W*$", re.I)
# Wording an agreement has and a bill does not (each counted once).
_CONTRACT_CUES = tuple(re.compile(p, re.I) for p in (
    r"\bby and between\b|\bentered into\b",
    r"\bthe parties\b|\bneither party\b|\beither party\b",
    r"\bshall\b",
    r"\bgoverning law\b|\bgoverned by the laws\b",
    r"\blimitation of liability\b|\bconsequential damages\b",
    r"\bentire agreement\b",
    r"\bforce majeure\b",
    r"\bassign(?:ment)?\b",
    r"\beffective date\b",
    r"\brenew(?:s|ing|al)?\b.*\bterm\b|\bterm\b.*\brenew",
    r"\bnotices shall\b|\bnotice of non-renewal\b",
))
_MIN_CONTRACT_CUES = 5
# What a contract does not have, found in the text alone (the parser may leave tables and key-value pairs empty):
# a quantity with a unit, a quantity label, a bill-row label (with a colon, a tab or only spaces after it), or the
# words of an invoice.
_UNITS = r"(?:gal(?:lons?)?|k?wh|mwh|therms?|ccf|mcf|mmbtu|dth|lbs?|kg|l|litres?|liters?)"
_QUANTITY_WITH_UNIT = re.compile(rf"\d[\d,.]*\s*{_UNITS}\b", re.I)
_QUANTITY_LABEL = re.compile(r"\b(?:quantity|qty|gallons?|kwh|therms?)\b", re.I)
_BILL_ROW_LABEL = re.compile(
    # "Account Number   3305", "Account No. 3305", "Account #3305", "Meter No. 12": the label, then anything or nothing
    r"^\s*(?:(?:account|meter|invoice)\s+(?:number\b|no\b\.?|#)\s*(?:$|[:#\t]|\S)"
    # a label of words, not abbreviations: followed by a colon, a tab, a value or the end of the line, so a wrapped
    # sentence that starts "statement date. Late payments..." is not a bill row
    r"|(?:billing\s+period|service\s+period|invoice\s+date|statement\s+date|due\s+date)\b(?=$|[:#\t]|\s+\S))",
    re.I | re.M)
_INVOICE_WORDS = re.compile(r"\bamount\s+due\b|\binvoice\b|\bstatement\s+date\s*[:\t ]\s*\d", re.I)


def looks_like_a_contract(parser_output: dict[str, Any]) -> bool:
    """Whether the document is an agreement: a heading that names one, plenty of contract wording
    (parties, "shall", term, governing law, liability) and nothing a bill has: no quantity with a unit, no
    quantity label, no bill-row label, no "amount due" or "invoice", whatever the parser made of the layout.

    A bill or delivery ticket that mentions an agreement in its terms has such rows (and "Contract Account" is a
    label, not a heading), so it is never stopped as a contract; a contract that names a rate schedule or
    "monthly statements" has no usage figures."""

    if parser_output.get("tables") or parser_output.get("key_value_pairs"):
        return False
    if any(isinstance(r, dict) and r.get("sheet_name") for r in parser_output.get("source_references") or []):
        return False
    text = "\n".join(str(b.get("text") or "") for b in parser_output.get("text_blocks") or [] if isinstance(b, dict))
    if not text.strip():
        text = "\n".join(str(p.get("text") or "") for p in parser_output.get("pages") or [] if isinstance(p, dict))
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) < _MIN_LINES:
        return False
    heading = any(_CONTRACT_TITLE.match(line) for line in lines[:12])
    cues = sum(1 for cue in _CONTRACT_CUES if cue.search(text))
    if not heading or cues < _MIN_CONTRACT_CUES:
        return False
    return not any(veto.search(text) for veto in (
        _QUANTITY_WITH_UNIT, _QUANTITY_LABEL, _BILL_ROW_LABEL, _INVOICE_WORDS))


# --- an index is not a bill --------------------------------------------------------------------
INDEX_MESSAGE = (
    "This reads as an index, table of contents or cover sheet that lists other documents, not a bill, a log or a "
    "record, so no values are read from it and it is not used as evidence. If it is one of those, set the document type."
)
# A heading that names a listing of documents: a line that STARTS with "Evidence Pack Index", "Table of Contents",
# "Document Register", "Cover Sheet" ... A bare "index" is not one ("OPIS Rack Price Index applied", "Index Rate Gas Bill"),
# and a title that merely ends with the word ("Refrigerant Log Document Index") is not a heading of this kind.
_INDEX_TITLE = re.compile(
    r"^\W*(?:(?:evidence|document|file)\s+(?:pack|package|binder)\s+index|document\s+(?:register|list|index|log)|"
    r"table\s+of\s+contents|cover\s+(?:sheet|page)|routing\s+map|packing\s+list|transmittal)\b", re.I)
# A listed document's own id: letters and digits in three or more dash-joined parts ("EV-NG-2023-001", "DOC-0042-A").
_LISTED_DOCUMENT_ID = re.compile(r"^[A-Z][A-Z0-9]+(?:-[A-Z0-9]+){2,}$")
_MIN_LISTED_DOCUMENTS = 5
# An index names bills and logs without stating a value. Any quantity with a unit or an amount anywhere in the document
# means it states values (a fuel card with ticket ids, a gas bill with meter rows, a pack whose bills follow the list):
# it is read as before, never set aside.
_STATES_A_VALUE = re.compile(rf"\d[\d,.]*\s*{_UNITS}\b|\$\s?\d|\bamount\s+due\b", re.I)


def looks_like_an_index(parser_output: dict[str, Any]) -> bool:
    """Whether the document is an index or cover sheet: a heading (a line that starts with it) that names a listing of
    documents, at least five rows that each begin with another document's id, and no quantity with a unit and no
    amount anywhere. Such a list names bills and logs (their types, periods and fields) without stating any of
    their values, so it is never read as one. A bill or log, a log whose title ends in "Document Index", and a pack
    whose real bills follow the listing all state values and are read as before."""

    lines: list[str] = []
    for block in parser_output.get("text_blocks") or []:
        if isinstance(block, dict):
            lines.extend(line.strip() for line in str(block.get("text") or "").splitlines())
    if not any(lines):
        for page in parser_output.get("pages") or []:
            if isinstance(page, dict):
                lines.extend(line.strip() for line in str(page.get("text") or "").splitlines())
    lines = [line for line in lines if line]
    if not any(_INDEX_TITLE.search(line) for line in lines[:8]):
        return False
    if any(_STATES_A_VALUE.search(line) for line in lines):
        return False
    for table in parser_output.get("tables") or []:
        for row in (table.get("rows") or []) if isinstance(table, dict) else []:
            if isinstance(row, list) and _STATES_A_VALUE.search(" ".join(str(c) for c in row if c is not None)):
                return False
    first_cells = [re.split(r"\t|\s{2,}", line)[0].strip() for line in lines]
    for table in parser_output.get("tables") or []:
        for row in (table.get("rows") or []) if isinstance(table, dict) else []:
            if isinstance(row, list) and row and row[0] is not None:
                first_cells.append(str(row[0]).strip())
    listed = {cell for cell in first_cells if _LISTED_DOCUMENT_ID.match(cell)}
    return len(listed) >= _MIN_LISTED_DOCUMENTS


# --- a water bill is not a fuel bill -----------------------------------------------------------
WATER_BILL_MESSAGE = (
    "This reads as a water or sewer bill, not a fuel or energy record, so no values are read from it and it is "
    "not used as evidence. If it is one of those, set the document type."
)
# A water utility's own wording. Steam, hot water and chilled water are energy (a thermal bill), so they are not it.
_WATER_UTILITY = re.compile(
    r"\b(?:water|sewer|sewage|wastewater)\s+(?:and\s+(?:sewer|sewage|water)\s+)?(?:service|authority|utility|utilities|"
    r"district|department|usage|consumption|bill|charges?)\b|\bwater\s+and\s+sewer\b|\bsewer\b|\bwastewater\b", re.I)
_THERMAL_WATER = re.compile(r"\b(?:hot|chilled)\s+water\b|\bsteam\b|\bboiler\b|\bhydronic\b", re.I)
# Anything that makes it energy: a combusted fuel named, or electricity.
_ENERGY_WORDS = re.compile(
    r"\bnatural\s+gas\b|\bgas\b|\bfuel\b|\bpropane\b|\blpg\b|\bfuel\s+oil\b|\bheating\s+oil\b|\bdiesel\b|\bgasoline\b|\bcoal\b|"
    r"\bbiomass\b|\bbiogas\b|\bkerosene\b|\bk?wh\b|\bmwh\b|\btherms?\b|\bmmbtu\b|\belectric", re.I)


def looks_like_a_water_bill(parser_output: dict[str, Any]) -> bool:
    """Whether the document is a water or sewer utility bill: it names water, sewer or wastewater service and no
    combusted fuel, no electricity and no steam, hot or chilled water. Its meter, usage and account labels read like a
    gas bill's, which is why the classifier takes it for one; it states no energy quantity."""

    text = "\n".join(str(b.get("text") or "") for b in parser_output.get("text_blocks") or [] if isinstance(b, dict))
    if not text.strip():
        text = "\n".join(str(p.get("text") or "") for p in parser_output.get("pages") or [] if isinstance(p, dict))
    for table in parser_output.get("tables") or []:
        for row in (table.get("rows") or []) if isinstance(table, dict) else []:
            if isinstance(row, list):
                text += "\n" + " ".join(str(c) for c in row if c is not None)
    if not text.strip():
        return False
    return bool(_WATER_UTILITY.search(text)) and not _ENERGY_WORDS.search(text) and not _THERMAL_WATER.search(text)


# --- a company's own narrative GHG document ----------------------------------------------------
# A published GHG statement, a management assertion, an inventory management plan, a basis of reporting or an
# accountants' review report is prose about the inventory, not source evidence. It always says kWh, MWh and
# "invoices" in passing, so those words cannot veto it; what vetoes it is the shape of a bill or a log near the top.
WORKBOOK_TYPE_ID = "CT-GHG-WORKBOOK"
METHODDOC_TYPE_ID = "CT-S1-METHODDOC"
_APOS = "['’ʼ`]"
_GHG = r"(?:greenhouse\s+gas|ghg)"
# Cues count only in the document's title (see ``_title_lines``): a footer that says "See our Greenhouse Gas Inventory
# Report at example.com/esg" is not one. Bare "methodology" and "limited assurance" are not titles.
_NARRATIVE_METHOD_HEADING = re.compile(
    rf"\bbasis\s+of\s+(?:reporting|preparation)\b|\b(?:{_GHG}|emissions(?:\s+calculation)?|inventory)\s+methodology\b",
    re.I)
_NARRATIVE_HEADING = re.compile(
    rf"\bstatement\s+of\s+{_GHG}\s+emissions\b|\bmanagement{_APOS}?s?\s+assertion\b"
    rf"|\b{_GHG}\s+inventory\s+(?:management\s+plan|report)\b|\bclimate\s+accounting\s+statement\b"
    rf"|\bindependent\s+accountants?{_APOS}?s?{_APOS}?\s+(?:review|examination)\s+report\b"
    rf"|\b(?:limited\s+|reasonable\s+)?assurance\s+(?:statement|report)\b"
    rf"|\boperational\s+{_GHG}\s+emissions\s+and\s+\w+|\bannual\s+{_GHG}\s+(?:emissions\s+)?report\b", re.I)
_TITLE_LINES = 6  # the first non-empty lines of page 1
_TITLE_WORDS = 12
_NOT_A_TITLE = re.compile(r"https?:|www\.|\.(?:com|org|net|gov|io)\b|/|\b(?:see|visit)\b", re.I)
_BILL_TOP_LINES = 30  # where bill rows and quantity tables veto
_NARRATIVE_MIN_LINES = 12
_NARRATIVE_MIN_WORDS = 800  # prose, when the parser gave no page count
_NARRATIVE_MIN_PROSE = 0.4
_MAX_DATA_ROWS = 5
_MAX_DATA_ROW_SHARE = 0.10
_ACTIVITY_UNIT = re.compile(
    r"\d[\d,.]*\s*(?:gal(?:lons?)?|k?wh|mwh|therms?|ccf|mcf|mmbtu|dth|litres?|liters?)\b"
    r"|\b(?:gallons?|litres?|liters?|therms?|ccf|mcf|kwh|mwh|mmbtu|dth|odometer|meter reading)\b", re.I)
_TABULAR = re.compile(r"\||\t|\s{3,}|^[^,]*(?:,[^,]*){3,}$")
_BILL_TOP = re.compile(r"\bamount\s+due\b|\btotal\s+due\b|\bpay\s+by\b|\bpay\s+this\s+amount\b", re.I)
_DATE = re.compile(
    r"\b\d{4}[-/.]\d{1,2}[-/.]\d{1,2}\b|\b\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4}\b"
    r"|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{1,2}\b", re.I)
_QUANTITY_UNIT = re.compile(
    r"\d[\d,.]*\s*(?:gal(?:lons?)?|l|litres?|liters?|k?wh|mwh|therms?|ccf|mmbtu|dth|lbs?|kg|hours?|hrs?)\b", re.I)
# Labels of a bill, a delivery ticket or a fuel log, found anywhere in the document.
_BILL_LABELS = re.compile(
    r"\bdelivery\s+ticket\b|\bticket\s*(?:#|no\b|number)|\binvoice\s*(?:#|no\b\.?|number)?\s*[:#]?\s*\d"
    r"|\bgallons\s+delivered\b|\bbill\s+date\b|\bservice\s+address\b|\bdue\s+date\b", re.I)
_KEY_VALUE_BILL_FIELD = re.compile(
    r"account\s*(?:number|no|#)|billing\s+period|service\s+period|amount\s+due|total\s+due|invoice|bill\s+date"
    r"|due\s+date|service\s+address|meter|ticket|statement\s+date", re.I)


def _document_lines(parser_output: dict[str, Any] | None, text: str) -> tuple[list[str], list[str], int | None]:
    """The document's non-empty lines in reading order, those of page 1, and the page count when the parser gave
    one."""

    raw = ""
    first = ""
    pages = None
    if isinstance(parser_output, dict):
        page_list = [p for p in parser_output.get("pages") or [] if isinstance(p, dict)]
        pages = len(page_list) or None
        raw = "\n".join(str(p.get("text") or "") for p in page_list)
        first = str(page_list[0].get("text") or "") if page_list else ""
        if not raw.strip():
            raw = "\n".join(str(b.get("text") or "") for b in parser_output.get("text_blocks") or []
                            if isinstance(b, dict))
    if not raw.strip():
        raw = text
    if not first.strip():
        first = raw
    return ([line.strip() for line in raw.splitlines() if line.strip()],
            [line.strip() for line in first.splitlines() if line.strip()], pages)


_GAPPED = re.compile(r"\||\t|\s{3,}")  # columns; a long sentence with commas is not a row
_USAGE_LINE = re.compile(r"^\W*(?:total\s+)?(?:usage|consumption|quantity|qty|volume|reading)\b", re.I)
_DATA_ROW_WORDS = 14  # a longer line is a sentence, not a row


def _is_data_row(line: str) -> bool:
    """A line that states a quantity with its unit as a record does: dated, or short (a log row, a bill line), or
    tabular. A long prose sentence that mentions 1,200 MWh is not a row."""

    if not _QUANTITY_UNIT.search(line):
        return False
    return bool(_DATE.search(line) or len(line.split()) <= _DATA_ROW_WORDS or _GAPPED.search(line))


def usage_rows(parser_output: dict[str, Any] | None = None, text: str = "") -> int:
    """How many lines of the document are data rows (see ``_is_data_row``)."""

    return sum(1 for line in _document_lines(parser_output, text)[0] if _is_data_row(line))


def narrative_ghg_document_type(parser_output: dict[str, Any] | None = None, text: str = "") -> str | None:
    """The summary type (``CT-GHG-WORKBOOK`` or ``CT-S1-METHODDOC``) of a company's narrative GHG document, or
    ``None``. When unsure it is ``None``: the evidence type wins, and a missed summary is one move into Block 1.

    It needs the document's title (one of the first six lines of page 1, at most twelve words, no URL, "see" or
    "visit", not a sentence) to name a GHG statement, management assertion, inventory management plan or report,
    basis of reporting or preparation, climate accounting statement, accountants' review report, assurance
    statement or a GHG methodology; prose over two or more pages (or 800 words when the page count is unknown);
    and none of a bill's, ticket's or log's shape: bill or ticket labels, bill rows near the top, a quantity table,
    or data rows (a date with a quantity and its unit) in number (five or more) or in share (over 10% of the
    lines). kWh, MWh and "invoices" inside sentences do not count against it. A contract is never one."""

    if isinstance(parser_output, dict):
        if parser_output.get("tables") or any(
                isinstance(r, dict) and r.get("sheet_name") for r in parser_output.get("source_references") or []):
            return None  # a spreadsheet or a document with tables: the summary cue for workbooks decides
        if any(isinstance(kv, dict) and _KEY_VALUE_BILL_FIELD.search(str(kv.get("key") or ""))
               for kv in parser_output.get("key_value_pairs") or []):
            return None  # labelled bill fields: a record, not a report
        if looks_like_a_contract(parser_output):
            return None
    lines, first_page, pages = _document_lines(parser_output, text)
    if len(lines) < _NARRATIVE_MIN_LINES or (pages is not None and pages < 2):
        return None
    titles = [line for line in first_page[:_TITLE_LINES]
              if len(line.split()) <= _TITLE_WORDS and not _NOT_A_TITLE.search(line) and not line.endswith(".")]
    report = any(_NARRATIVE_HEADING.search(line) for line in titles)
    if not report and not any(_NARRATIVE_METHOD_HEADING.search(line) for line in titles):
        return None
    if _BILL_LABELS.search("\n".join(lines)):
        return None
    if any(_USAGE_LINE.search(line) and _is_data_row(line) for line in lines):
        return None  # "Usage 1,486 kWh": a bill or log line, whatever the title says
    data_rows = sum(1 for line in lines if _is_data_row(line))
    if data_rows >= _MAX_DATA_ROWS or data_rows / len(lines) > _MAX_DATA_ROW_SHARE:
        return None
    for line in lines[:_BILL_TOP_LINES]:
        if _BILL_ROW_LABEL.search(line) or _BILL_TOP.search(line):
            return None
        if _TABULAR.search(line) and _ACTIVITY_UNIT.search(line):
            return None
    prose_lines = [line for line in lines if len(line.split()) >= 8 or _is_sentence(line)]
    if len(prose_lines) < 3 or len(prose_lines) / len(lines) < _NARRATIVE_MIN_PROSE:
        return None
    if pages is None and sum(len(line.split()) for line in prose_lines) < _NARRATIVE_MIN_WORDS:
        return None
    return WORKBOOK_TYPE_ID if report else METHODDOC_TYPE_ID
