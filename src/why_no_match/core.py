"""Deterministic comparison and diagnosis for two tabular files.

Every number produced here is a count, a sum, or a set operation over the
input files. There is no guessing: a key either matches exactly or it does
not, and when it does not, the reason is classified by exact rules.

Reading is strict on purpose: duplicate column names, rows that do not match
the header width, and unclosed CSV quotes are errors, never silently dropped
data. A confident comparison over silently truncated input is worse than no
comparison at all.
"""
from __future__ import annotations

import codecs
import csv
import datetime
import io
import re
import sys
import unicodedata
import zipfile
from fractions import Fraction
from collections import defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence, Union

INVISIBLE = {
    "\u00a0": "NO-BREAK SPACE",
    "\u200b": "ZERO WIDTH SPACE",
    "\u200c": "ZERO WIDTH NON-JOINER",
    "\u200d": "ZERO WIDTH JOINER",
    "\ufeff": "ZERO WIDTH NO-BREAK SPACE (BOM)",
    "\u2060": "WORD JOINER",
    "\u00ad": "SOFT HYPHEN",
    "\t": "TAB",
    "\r": "CARRIAGE RETURN",
    "\n": "LINE FEED",
}

KeyArg = Union[str, Sequence[str]]


@dataclass
class Table:
    path: str
    headers: list[str]
    rows: list[dict[str, Any]]
    encoding: Optional[str] = None
    warnings: list[str] = field(default_factory=list)


def _decode(raw: bytes, path: Path, encoding: Optional[str]) -> tuple[str, str, list[str]]:
    """Decode file bytes. Returns (text, encoding_used, warnings).

    Auto-detection order: explicit encoding, byte-order marks, UTF-16/32
    null-byte pattern, UTF-8, then Windows-1252 (the usual Excel/Latin-1
    export) with a warning so the fallback is never silent.
    """
    if encoding:
        codec = "utf-8-sig" if encoding.lower().replace("_", "-") in {"utf-8", "utf8"} else encoding
        try:
            return raw.decode(codec), codec, []
        except (UnicodeDecodeError, LookupError) as exc:
            raise ValueError(
                f"Cannot decode {path} with encoding {encoding!r}: {exc}. "
                f"Try --encoding utf-8, utf-16 or cp1252.") from exc
    for bom, enc in ((codecs.BOM_UTF32_LE, "utf-32"), (codecs.BOM_UTF32_BE, "utf-32"),
                     (codecs.BOM_UTF8, "utf-8-sig"), (codecs.BOM_UTF16_LE, "utf-16"),
                     (codecs.BOM_UTF16_BE, "utf-16")):
        if raw.startswith(bom):
            try:
                return raw.decode(enc), enc, []
            except UnicodeDecodeError as exc:
                raise ValueError(f"Cannot decode {path} as {enc} (truncated or "
                                 f"corrupt BOM file): {exc}") from exc
    if b"\x00" in raw[:4096]:
        # Only a strong alternating-null pattern means UTF-16 without a BOM
        # (ASCII-heavy UTF-16 is ~half nulls, all on one side). A stray NUL
        # in an otherwise UTF-8/cp1252 file must fall through so read_table
        # can report it as a corrupt/NUL file instead of garbled columns.
        sample = raw[:4096]
        even = sample[0::2].count(0) / max(1, len(sample[0::2]))
        odd = sample[1::2].count(0) / max(1, len(sample[1::2]))
        enc = None
        if odd >= 0.25 and even <= 0.05:
            enc = "utf-16-le"
        elif even >= 0.25 and odd <= 0.05:
            enc = "utf-16-be"
        if enc:
            try:
                return raw.decode(enc), enc, [
                    f"{path.name}: detected {enc} encoding (no BOM)"]
            except UnicodeDecodeError:
                pass
    try:
        return raw.decode("utf-8-sig"), "utf-8-sig", []
    except UnicodeDecodeError:
        try:
            return raw.decode("cp1252"), "cp1252", [
                f"{path.name}: not valid UTF-8; decoded as cp1252 (Windows/Latin-1). "
                f"Pass --encoding to override (e.g. cp1256 for Arabic Windows files)."]
        except UnicodeDecodeError:
            return raw.decode("latin-1"), "latin-1", [
                f"{path.name}: not valid UTF-8 or cp1252; decoded as latin-1. "
                f"Pass --encoding to override (e.g. cp1256 for Arabic Windows files)."]


def _short_list(items, limit=20):
    items = list(items)
    if len(items) <= limit:
        return str(items)
    return f"{items[:limit]} and {len(items) - limit} more"


def _check_headers(headers: list[str], path: Path) -> list[str]:
    headers = [h.strip() for h in headers]
    if not headers or all(h == "" for h in headers):
        raise ValueError(f"{path} is empty or has no header row")
    blank = [i + 1 for i, h in enumerate(headers) if h == ""]
    if blank:
        shown = blank[:20]
        more = f" and {len(blank) - 20} more" if len(blank) > 20 else ""
        raise ValueError(f"{path}: blank column name(s) at position(s) {shown}{more}; "
                         f"name every column so no data is dropped silently")
    seen: dict[str, int] = {}
    for h in headers:
        seen[h] = seen.get(h, 0) + 1
    dups = sorted(h for h, n in seen.items() if n > 1)
    if dups:
        raise ValueError(
            f"Duplicate column name(s) in {path}: {_short_list(dups)}. Rename them so each "
            f"column is unique; comparing would silently drop one of them.")
    return headers


def read_table(path: str | Path, sheet: Optional[str] = None,
               encoding: Optional[str] = None) -> Table:
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix in {".csv", ".tsv", ".txt"}:
        if sheet is not None:
            raise ValueError(f"--sheet applies to .xlsx files only, not {p}")
        raw = p.read_bytes()
        if not raw.strip():
            raise ValueError(f"{p} is empty (no header row, no rows)")
        text, used_encoding, warnings = _decode(raw, p, encoding)
        if "\x00" in text:
            raise ValueError(f"{p} contains NUL bytes and looks corrupt or "
                             f"binary, not a text CSV; refusing to compare it "
                             f"(if it is UTF-16, pass --encoding utf-16)")
        delimiter = "\t" if suffix == ".tsv" else ","
        if suffix in {".csv", ".txt"}:
            try:
                delimiter = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|").delimiter
            except csv.Error:
                delimiter = ","
        old_limit = csv.field_size_limit()
        csv.field_size_limit(10_000_000)
        try:
            reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
            numbered = []
            try:
                for row in reader:
                    numbered.append((reader.line_num, row))
            except csv.Error as exc:
                raise ValueError(
                    f"Invalid CSV in {p} near line {reader.line_num}: {exc}. "
                    f"Check for an unclosed quote or an oversized field; "
                    f"refusing to compare a file that may be truncated.") from exc
        finally:
            csv.field_size_limit(old_limit)
        blank_rows = sum(1 for _, r in numbered[1:] if not r or all(c == "" for c in r)) if numbered else 0
        if blank_rows:
            warnings = warnings + [f"{p.name}: {blank_rows} completely blank row(s) "
                                   f"ignored (counted here, never silently)"]
        numbered = [(n, r) for n, r in numbered if r and any(c != "" for c in r)]
        if not numbered:
            raise ValueError(f"{p} is empty (no header row, no rows)")
        headers = _check_headers(numbered[0][1], p)
        rows = []
        for lineno, raw_row in numbered[1:]:
            if len(raw_row) != len(headers):
                raise ValueError(
                    f"{p} line {lineno}: row has {len(raw_row)} fields but the "
                    f"header has {len(headers)}; refusing to drop or invent values")
            rows.append(dict(zip(headers, raw_row)))
        return Table(str(p), headers, rows, encoding=used_encoding, warnings=warnings)
    if suffix in {".xlsx", ".xlsm"}:
        if encoding is not None:
            raise ValueError(f"--encoding applies to text files only, not {p}")
        # Zip-level guards before openpyxl: duplicate entries make the
        # workbook ambiguous, and unbounded expansion is a resource risk.
        try:
            with zipfile.ZipFile(p) as zf:
                names = zf.namelist()
                dup_entries = sorted({n for n in names if names.count(n) > 1})
                if dup_entries:
                    raise ValueError(f"{p} is an ambiguous workbook: duplicate zip "
                                     f"entries {_short_list(dup_entries)}; refusing to guess")
                total_uncompressed = sum(i.file_size for i in zf.infolist())
                if total_uncompressed > 512 * 1024 * 1024:
                    raise ValueError(f"{p} expands to {total_uncompressed} bytes "
                                     f"(limit 512MB); refusing to read it")
        except zipfile.BadZipFile as exc:
            raise ValueError(f"Cannot read workbook {p}: not a valid .xlsx "
                             f"(zip) file: {exc}") from exc
        from openpyxl import load_workbook
        from openpyxl.utils.exceptions import InvalidFileException

        try:
            wb = load_workbook(p, read_only=False, data_only=True)
        except Exception as exc:  # BadZipFile, XML errors, InvalidFileException...
            raise ValueError(f"Cannot read workbook {p}: {type(exc).__name__}: {exc}") from exc
        warnings: list[str] = []
        visible = [ws.title for ws in wb.worksheets if ws.sheet_state == "visible"]
        if sheet is not None and sheet not in wb.sheetnames:
            wb.close()
            raise ValueError(f"Sheet {sheet!r} not found in {p} "
                             f"(sheets: {_short_list(wb.sheetnames)})")
        if sheet:
            ws = wb[sheet]
            if ws.sheet_state != "visible":
                warnings.append(f"{p.name}: sheet {sheet!r} is {ws.sheet_state}")
        else:
            if not visible:
                wb.close()
                raise ValueError(f"{p} has no visible sheet (sheets: {_short_list(wb.sheetnames)})")
            ws = wb[visible[0]]
        # Only one sheet is ever read, so every other sheet — visible or
        # hidden, chosen explicitly or by default — is named in a warning.
        # Silently ignoring a visible sheet can produce a false match.
        others = [f"{t!r} ({wb[t].sheet_state})" for t in wb.sheetnames
                  if t != ws.title]
        if others:
            warnings.append(f"{p.name}: read sheet {ws.title!r} only; "
                            f"other sheet(s) not read: {_short_list(others)}")
        # A lying <dimension> element must not truncate the sheet.
        try:
            ws.reset_dimensions()
        except Exception:
            pass
        merged = list(ws.merged_cells.ranges)
        if merged:
            warnings.append(
                f"{p.name}: {len(merged)} merged cell range(s); only the top-left "
                f"cell of each merge holds a value, the rest read as blank")
        currency_formats: set[str] = set()
        hyperlinks = 0
        cached_coords: set[str] = set()
        for row_cells in ws.iter_rows():
            for cell in row_cells:
                if cell.value is not None:
                    cached_coords.add(cell.coordinate)
                fmt = cell.number_format or ""
                for sym in ("$", "€", "£", "¥", "₹"):
                    if sym in fmt:
                        currency_formats.add(sym)
                if cell.hyperlink is not None:
                    hyperlinks += 1
        # data_only=True cannot distinguish a blank cell from a formula
        # with no cached value (the usual state of script-generated
        # files). A second, read-only pass over the same sheet finds
        # formula cells; any without a cached value is unknown, not
        # blank, and must warn instead of matching a blank cleanly.
        try:
            formula_wb = load_workbook(p, read_only=True, data_only=False)
            try:
                formula_ws = formula_wb[ws.title]
                try:
                    formula_ws.reset_dimensions()
                except Exception:
                    pass
                uncached_formulas = sum(
                    1 for row_cells in formula_ws.iter_rows()
                    for cell in row_cells
                    if cell.data_type == "f"
                    and cell.coordinate not in cached_coords)
            finally:
                formula_wb.close()
        except Exception as exc:
            wb.close()
            raise ValueError(f"Cannot read workbook {p}: {type(exc).__name__}: {exc}") from exc
        if uncached_formulas:
            warnings.append(
                f"{p.name}: {uncached_formulas} formula cell(s) in sheet "
                f"{ws.title!r} have no cached value; their values are "
                f"unknown and read as blank (open and save the file in "
                f"Excel/LibreOffice to cache formula results)")
        if currency_formats:
            warnings.append(
                f"{p.name}: Excel number formats carry currency symbol(s) "
                f"{sorted(currency_formats)}; values are compared as plain numbers, "
                f"so check the two files use the same currency")
        if hyperlinks:
            warnings.append(f"{p.name}: {hyperlinks} hyperlink(s); link targets are "
                            f"not compared, only the displayed text")
        it = ws.iter_rows(values_only=True)
        try:
            header_row = next(it)
        except StopIteration:
            wb.close()
            raise ValueError(f"{p} sheet {ws.title!r} is empty (no header row)")
        all_rows = list(it)
        blank_rows = sum(1 for r in all_rows if all(v is None for v in r))
        if blank_rows:
            warnings.append(f"{p.name}: {blank_rows} completely blank row(s) "
                            f"ignored (counted here, never silently)")
        raw_data = [r for r in all_rows if not all(v is None for v in r)]
        wb.close()
        width = len(header_row)
        while width > 0 and header_row[width - 1] is None and \
                all((r[width - 1] if width - 1 < len(r) else None) is None for r in raw_data):
            width -= 1
        headers = _check_headers(
            [str(h) if h is not None else "" for h in header_row[:width]], p)
        rows = []
        for raw_row in raw_data:
            values = list(raw_row[:width]) + [None] * max(0, width - len(raw_row))
            rows.append(dict(zip(headers, values)))
        return Table(str(p), headers, rows, warnings=warnings)
    raise ValueError(f"Unsupported file type: {suffix or '(none)'} "
                     f"(expected .csv, .tsv, .txt, .xlsx or .xlsm)")

def key_columns(key: KeyArg) -> list[str]:
    """Normalise a key argument: 'id', 'branch,invoice' or ['branch', 'invoice']."""
    if isinstance(key, (bytes, bytearray)):
        raise ValueError("key column names must be text, not bytes")
    if isinstance(key, str):
        cols = [c.strip() for c in key.split(",") if c.strip()]
    else:
        cols = []
        for c in key:
            if isinstance(c, (bytes, bytearray)):
                raise ValueError("key column names must be text, not bytes")
            for part in str(c).split(","):
                if part.strip():
                    cols.append(part.strip())
    if not cols:
        raise ValueError("At least one key column is required")
    if len(set(cols)) != len(cols):
        raise ValueError(f"Duplicate key column(s) in {cols}; name each key column once")
    return cols


def _date_text(value: Any) -> str:
    if isinstance(value, datetime.datetime):
        if value.tzinfo is not None:
            value = value.astimezone(datetime.timezone.utc).replace(tzinfo=None)
            suffix = "Z"
        else:
            suffix = ""
        if value.time() == datetime.time(0, 0) and not suffix:
            return value.date().isoformat()
        return value.isoformat(sep=" ") + suffix
    return value.isoformat()


def _decimal_identity(d: Decimal) -> str:
    """Exact canonical form without Decimal context rounding."""
    if not d.is_finite():
        return str(d)
    sign, digits, exp = d.as_tuple()
    digits = list(digits)
    while len(digits) > 1 and digits[-1] == 0:
        digits.pop()
        exp += 1
    if all(x == 0 for x in digits):
        return "0"
    mantissa = "".join(str(x) for x in digits)
    return f"{'-' if sign else ''}{mantissa}e{exp}"


def key_identity(value: Any) -> tuple[str, str]:
    """Exact identity of a key value, including its type.

    123 (number) and "123" (text) are different identities, because Excel
    VLOOKUP and most joins treat them as different. That difference is one
    of the mismatch causes this tool diagnoses. Numeric identity is exact
    at any magnitude: no Decimal context rounding is involved.
    """
    if isinstance(value, str):
        return ("str", value)
    if value is None:
        return ("null", "")
    if isinstance(value, bool):
        return ("bool", str(value).lower())
    if isinstance(value, (bytes, bytearray)):
        return ("bytes", bytes(value).hex())
    if isinstance(value, (datetime.datetime, datetime.date)):
        return ("date", _date_text(value))
    if isinstance(value, (int, float, Decimal)):
        try:
            d = Decimal(str(value))
        except InvalidOperation:
            return ("num", str(value))
        return ("num", _decimal_identity(d))
    return ("str", str(value))


def display(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (datetime.datetime, datetime.date)):
        return _date_text(value)
    return str(value)


_CURRENCY_CODES = ("EGP|USD|EUR|GBP|SAR|AED|KWD|QAR|JPY|CHF|CAD|AUD|INR|CNY|JOD|LBP|"
                   "MAD|TND|DZD|LYD|SDG|IQD|OMR|BHD|YER|TRY|PKR|BDT|LKR|NGN|KES|ZAR|"
                   "SEK|NOK|DKK|PLN|CZK|HUF|RON|BGN|HRK|RUB|UAH|KRW|HKD|SGD|NZD|MXN|BRL")
_CURRENCY = rf"(?:[$€£¥₹]|{_CURRENCY_CODES}|LE|ج\.م|جنيه)"
_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_CURRENCY_PREFIX = re.compile(rf"^{_CURRENCY}\s*", re.IGNORECASE)
_CURRENCY_SUFFIX = re.compile(rf"\s*{_CURRENCY}$", re.IGNORECASE)
_CURRENCY_TOKEN = re.compile(_CURRENCY, re.IGNORECASE)
# Symbols and their usual code are treated as the same currency for
# mixed-currency detection ($100 and 100 USD is not flagged as a mix).
# This is an assumption: $ is also used for CAD/AUD and ¥ for CNY, so a
# symbol next to a different code can warn or stay silent incorrectly.
_CURRENCY_CANONICAL = {"$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "₹": "INR",
                       "LE": "EGP", "ج.م": "EGP", "جنيه": "EGP"}
_PLAIN_NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
_UNDERSCORE_THOUSANDS = re.compile(r"[+-]?\d{1,3}(_\d{3})+(\.\d+)?")
_APOSTROPHE_THOUSANDS = re.compile(r"[+-]?\d{1,3}(' \d{3})+(\.\d+)?".replace(" ", ""))
_SPACE_THOUSANDS = re.compile(r"[+-]?\d{1,3}([ \u00a0]\d{3})+([.,]\d+)?")
_COMMA_THOUSANDS = re.compile(r"[+-]?\d{1,3}(,\d{3})+(\.\d+)?")
_EUROPEAN = re.compile(r"[+-]?\d{1,3}(\.\d{3})+,\d+")
_DECIMAL_COMMA = re.compile(r"[+-]?\d+,\d+")
_MAX_EXPONENT = 9999
_MAX_DIGITS = 10000


def _bounded_decimal(d: Decimal) -> Optional[Decimal]:
    if not d.is_finite():
        return None
    sign, digits, exp = d.as_tuple()
    if len(digits) > _MAX_DIGITS or abs(exp) > _MAX_EXPONENT or abs(d.adjusted()) > _MAX_EXPONENT:
        return None
    return d


def to_decimal(value: Any) -> Optional[Decimal]:
    """Parse an amount exactly, or return None when it is not a number.

    Documented formats: plain and signed numbers (including -$100, +1,000
    and trailing-minus 100-); thousands separators (1,000 / 1_000 / 1'000 /
    1 000); European decimal comma (1,5 / 1.234,56); accounting negatives
    ((500) = -500); one currency symbol or code on either side ($1,000,
    1000 EGP, 100 LE, 500 جنيه); percentages as fractions (12% = 0.12,
    ١٢٪ likewise); Arabic-Indic digits and Arabic decimal/thousands
    separators (٥٠٠٫٥٠, ١٬٠٠٠); Unicode minus. Infinity/NaN and absurd
    exponents (1e1000000) are not amounts. Two currency markers are
    rejected rather than guessed.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        try:
            result = Decimal(str(value))
        except InvalidOperation:
            return None
        return _bounded_decimal(result)
    if isinstance(value, str):
        if len(value) <= 64:
            return _to_decimal_text(value)
        return _parse_decimal_text(value)
    return _parse_decimal_text(str(value))


@lru_cache(maxsize=8192)
def _to_decimal_text(raw: str) -> Optional[Decimal]:
    return _parse_decimal_text(raw)


def _parse_decimal_text(raw: str) -> Optional[Decimal]:
    text = raw.strip()
    if _PLAIN_NUMBER.fullmatch(text):
        try:
            return _bounded_decimal(Decimal(text))
        except InvalidOperation:
            return None
    if text and text[0].isascii() and text[0].isalpha() \
            and not _CURRENCY_PREFIX.match(text):
        return None
    text = (text.translate(_ARABIC_DIGITS).replace("\u2212", "-")
            .replace("٫", ".").replace("٬", ",").replace("٪", "%"))
    if text in {"", "-", "—"}:
        return None
    percent = text.endswith("%")
    if percent:
        text = text[:-1].strip()
    negative = False
    # Sign may sit before or after the currency marker (-$100, $-100).
    sign = ""
    if text[:1] in "+-":
        sign, text = text[0], text[1:].strip()
    prefix = _CURRENCY_PREFIX.match(text)
    suffix = _CURRENCY_SUFFIX.search(text)
    if prefix and suffix and prefix.end() <= suffix.start():
        return None  # two currency markers: refuse to guess
    if prefix:
        text = text[prefix.end():].strip()
    elif suffix:
        text = text[:suffix.start()].strip()
    if text[:1] in "+-":
        if sign:
            return None
        sign, text = text[0], text[1:].strip()
    if text.endswith("%") and not percent:
        percent = True
        text = text[:-1].strip()
    if text.endswith("-") and not sign:
        sign, text = "-", text[:-1].strip()
    if text.startswith("(") and text.endswith(")"):
        if sign:
            return None
        negative = True
        text = text[1:-1].strip()
        if text[:1] in "+-":
            sign, text = text[0], text[1:].strip()
        prefix = _CURRENCY_PREFIX.match(text)
        suffix = _CURRENCY_SUFFIX.search(text)
        if prefix and suffix and prefix.end() <= suffix.start():
            return None
        if prefix:
            text = text[prefix.end():].strip()
        elif suffix:
            text = text[:suffix.start()].strip()
    if _UNDERSCORE_THOUSANDS.fullmatch(text):
        text = text.replace("_", "")
    elif "_" in text:
        return None
    if _APOSTROPHE_THOUSANDS.fullmatch(text):
        text = text.replace("'", "")
    elif "'" in text:
        return None
    if _SPACE_THOUSANDS.fullmatch(text):
        text = re.sub(r"[ \u00a0]", "", text)
    if _COMMA_THOUSANDS.fullmatch(text):
        text = text.replace(",", "")
    elif _EUROPEAN.fullmatch(text):
        text = text.replace(".", "").replace(",", ".")
    elif _DECIMAL_COMMA.fullmatch(text):
        text = text.replace(",", ".")
    elif "," in text:
        return None
    if not _PLAIN_NUMBER.fullmatch(text):
        return None
    try:
        result = Decimal(text)
    except InvalidOperation:
        return None
    result = _bounded_decimal(result)
    if result is None:
        return None
    if negative:
        result = -abs(result)
    elif sign == "-":
        result = -result
    if percent:
        sign_d, digits, exp = result.as_tuple()
        result = Decimal((sign_d, digits, exp - 2))
    return result


def _currencies_in(value: Any) -> tuple[str, ...]:
    """Canonical currency markers in an amount cell (usually zero or one)."""
    if not isinstance(value, str):
        return ()
    text = value.strip()
    if _PLAIN_NUMBER.fullmatch(text):
        return ()
    tokens = _CURRENCY_TOKEN.findall(text)
    if not tokens or to_decimal(value) is None:
        return ()
    return tuple(_CURRENCY_CANONICAL.get(t, _CURRENCY_CANONICAL.get(t.upper(), t.upper()))
                 for t in tokens)


def group_rows(table: Table, key: KeyArg) -> dict[tuple, list[dict[str, Any]]]:
    cols = key_columns(key)
    groups: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
    for row in table.rows:
        groups[tuple(key_identity(row.get(c)) for c in cols)].append(row)
    return dict(groups)


def _key_label(row: dict[str, Any], cols: list[str]) -> str:
    if len(cols) == 1:
        return display(row.get(cols[0]))
    return " | ".join(display(row.get(c)).replace("\\", "\\\\").replace("|", "\\|")
                      for c in cols)


_TYPE_NAMES = {"num": "number", "str": "text", "bool": "boolean",
               "null": "null", "date": "date", "bytes": "bytes"}


def _label_map(*group_dicts: dict[tuple, list[dict[str, Any]]],
               cols: list[str]) -> dict[tuple, str]:
    """Key labels for every identity in the given groups.

    When distinct identities share one display label (123 the number vs
    "123" the text, None vs "", True vs "True"), the label gains a type
    suffix so reports never show two different keys identically.
    """
    base: dict[tuple, str] = {}
    for groups in group_dicts:
        for ident, rows in groups.items():
            base.setdefault(ident, _key_label(rows[0], cols))
    counts: dict[str, int] = {}
    for label in base.values():
        counts[label] = counts.get(label, 0) + 1
    out: dict[tuple, str] = {}
    for ident, label in base.items():
        if counts[label] > 1:
            types = ", ".join(_TYPE_NAMES.get(part[0], part[0]) for part in ident)
            out[ident] = f"{label} ({types})" if label else f"<blank> ({types})"
        else:
            out[ident] = label
    return out


def _ident_sort_key(labels: dict[tuple, str], ident: tuple):
    """Deterministic ordering: label first, then the identity itself, so
    output never depends on set/hash iteration order."""
    return (labels[ident], ident)


@dataclass
class CellChange:
    key: str
    column: str
    old: Any
    new: Any


@dataclass
class DuplicateGroupChange:
    """A value-multiset difference inside a duplicated key group.

    Rows inside a duplicate group cannot be paired honestly, so the
    change is reported as the group's values on each side (sorted),
    never attributed to one row.
    """
    key: str
    column: str
    old_values: tuple[str, ...]
    new_values: tuple[str, ...]


@dataclass
class Bridge:
    column: str
    old_total: Decimal
    new_total: Decimal
    added_total: Decimal
    removed_total: Decimal
    changed_delta: Decimal
    duplicate_delta: Decimal = Decimal(0)
    non_numeric_old: int = 0
    non_numeric_new: int = 0
    missing_old: int = 0
    missing_new: int = 0
    currencies: list[str] = field(default_factory=list)

    @property
    def mixed_currency(self) -> bool:
        return len(self.currencies) > 1

    @property
    def delta(self) -> Decimal:
        return _frac_to_decimal(Fraction(self.new_total) - Fraction(self.old_total))

    @property
    def closes(self) -> bool:
        return (Fraction(self.old_total) + Fraction(self.added_total)
                - Fraction(self.removed_total) + Fraction(self.changed_delta)
                + Fraction(self.duplicate_delta) == Fraction(self.new_total))


@dataclass
class Diagnosis:
    key: str
    side: str
    reason: str
    detail: str
    candidate: Optional[str] = None


@dataclass
class MeasureCheck:
    column: str
    before: Decimal
    after_inner_join: Decimal
    matched_before: Decimal
    non_numeric: int = 0
    missing: int = 0

    @property
    def net_change(self) -> Decimal:
        return _frac_to_decimal(Fraction(self.after_inner_join) - Fraction(self.before))

    @property
    def duplication_effect(self) -> Decimal:
        return _frac_to_decimal(Fraction(self.after_inner_join) - Fraction(self.matched_before))

    @property
    def disappearance_effect(self) -> Decimal:
        return _frac_to_decimal(Fraction(self.matched_before) - Fraction(self.before))


@dataclass
class JoinCheck:
    left_rows: int
    right_rows: int
    inner_join_rows: int
    left_join_rows: int
    matched_keys: int
    left_unmatched_rows: int
    right_unmatched_rows: int
    duplicate_keys_left: dict[str, int]
    duplicate_keys_right: dict[str, int]
    measures: list[MeasureCheck] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    # Legacy single-measure accessors (first amount column).
    @property
    def measure_column(self) -> Optional[str]:
        return self.measures[0].column if self.measures else None

    @property
    def measure_before(self) -> Optional[Decimal]:
        return self.measures[0].before if self.measures else None

    @property
    def measure_after_inner_join(self) -> Optional[Decimal]:
        return self.measures[0].after_inner_join if self.measures else None

    @property
    def measure_matched_before(self) -> Optional[Decimal]:
        return self.measures[0].matched_before if self.measures else None

    @property
    def measure_inflation(self) -> Optional[Decimal]:
        return self.measures[0].net_change if self.measures else None

    @property
    def duplication_effect(self) -> Optional[Decimal]:
        return self.measures[0].duplication_effect if self.measures else None

    @property
    def disappearance_effect(self) -> Optional[Decimal]:
        return self.measures[0].disappearance_effect if self.measures else None


@dataclass
class Comparison:
    key: str
    old_rows: int
    new_rows: int
    matched_keys: list[str]
    added_keys: list[str]
    removed_keys: list[str]
    changed: list[CellChange]
    columns_added: list[str]
    columns_removed: list[str]
    duplicate_keys_old: dict[str, int]
    duplicate_keys_new: dict[str, int]
    bridges: list[Bridge] = field(default_factory=list)
    diagnoses: list[Diagnosis] = field(default_factory=list)
    join_check: Optional[JoinCheck] = None
    keys: list[str] = field(default_factory=list)
    blank_key_rows_old: int = 0
    blank_key_rows_new: int = 0
    warnings: list[str] = field(default_factory=list)
    added_rows: list[dict[str, Any]] = field(default_factory=list)
    removed_rows: list[dict[str, Any]] = field(default_factory=list)
    tolerance: Optional[Decimal] = None
    duplicate_group_changes: list[DuplicateGroupChange] = field(default_factory=list)
    # Disambiguated key labels present on each side, and the label of
    # each added/removed row (parallel to added_rows/removed_rows).
    key_labels_old: list[str] = field(default_factory=list)
    key_labels_new: list[str] = field(default_factory=list)
    added_row_labels: list[str] = field(default_factory=list)
    removed_row_labels: list[str] = field(default_factory=list)

    @property
    def is_clean(self) -> bool:
        return not (self.added_keys or self.removed_keys or self.changed
                    or self.duplicate_keys_old or self.duplicate_keys_new
                    or self.duplicate_group_changes
                    or self.columns_added or self.columns_removed
                    or self.warnings)


def _duplicates(groups: dict[tuple, list[dict[str, Any]]], cols: list[str],
                labels: Optional[dict[tuple, str]] = None) -> dict[str, int]:
    if labels is None:
        labels = _label_map(groups, cols=cols)
    dup = [(ident, rows) for ident, rows in groups.items() if len(rows) > 1]
    dup.sort(key=lambda item: _ident_sort_key(labels, item[0]))
    return {labels[ident]: len(rows) for ident, rows in dup}


def _require_column(table: Table, column: str, kind: str) -> None:
    if column in table.headers:
        return
    hint = ""
    for h in table.headers:
        if h.strip().casefold() == column.strip().casefold():
            hint = f"; did you mean {h!r}?"
            break
    raise ValueError(f"{kind} column {column!r} not found in {table.path} "
                     f"(columns: {_short_list(table.headers)}){hint}")


def _is_blank_key(row: dict[str, Any], cols: list[str]) -> bool:
    return any(row.get(c) is None or (isinstance(row.get(c), str) and row.get(c).strip() == "")
               for c in cols)


def compare(old: Table, new: Table, key: KeyArg,
            amount_columns: Iterable[str] = (),
            tolerance: Optional[Decimal] = None) -> Comparison:
    cols = key_columns(key)
    if isinstance(amount_columns, (str, bytes)):
        raise ValueError("amount_columns must be a list of column names, "
                         "not a single string")
    amount_columns = [str(c).strip() for c in amount_columns]
    if any(not c for c in amount_columns):
        raise ValueError("amount column names must not be empty")
    # Duplicate amount columns are de-duplicated (order preserved) so the
    # same bridge is never built or printed twice.
    amount_columns = list(dict.fromkeys(amount_columns))
    if tolerance is not None:
        if isinstance(tolerance, bool) or not isinstance(tolerance, Decimal):
            raise ValueError("tolerance must be a Decimal >= 0")
        if not tolerance.is_finite() or tolerance < 0:
            raise ValueError("tolerance must be a finite number >= 0")
        if tolerance == 0:
            tolerance = None  # zero tolerance means exact comparison
    for col in cols:
        _require_column(old, col, "Key")
        _require_column(new, col, "Key")
    bridge_columns = []
    for col in amount_columns:
        in_old, in_new = col in old.headers, col in new.headers
        if not in_old and not in_new:
            raise ValueError(
                f"Amount column {col!r} not found in either file "
                f"(old columns: {_short_list(old.headers)}, "
                f"new columns: {_short_list(new.headers)})")
        if in_old and in_new:
            bridge_columns.append(col)

    old_groups = group_rows(old, cols)
    new_groups = group_rows(new, cols)
    old_keys, new_keys = set(old_groups), set(new_groups)
    matched = old_keys & new_keys
    added = new_keys - old_keys
    removed = old_keys - new_keys

    # One label map for both sides: distinct identities that display
    # identically gain a type suffix, and every ordering below sorts by
    # (label, identity) so output is hash-seed independent.
    labels = _label_map(old_groups, new_groups, cols=cols)

    def ordered(idents):
        return sorted(idents, key=lambda i: _ident_sort_key(labels, i))

    common_columns = [c for c in old.headers if c in new.headers and c not in cols]
    changed: list[CellChange] = []
    for ident in ordered(matched):
        old_rows, new_rows = old_groups[ident], new_groups[ident]
        if len(old_rows) != 1 or len(new_rows) != 1:
            continue
        for col in common_columns:
            ov, nv = old_rows[0].get(col), new_rows[0].get(col)
            if not _cells_equal(ov, nv, tolerance):
                changed.append(CellChange(labels[ident], col, ov, nv))
    duplicate_group_changes = _duplicate_group_changes(
        matched, old_groups, new_groups, common_columns, labels, tolerance)

    bridges = [_bridge(col, old_groups, new_groups, matched, added, removed)
               for col in bridge_columns]
    diagnoses = diagnose_unmatched(old, new, cols, removed, added, old_groups,
                                   new_groups, labels=labels)
    join = join_check(old, new, cols,
                      [c for c in amount_columns if c in old.headers],
                      _left_groups=old_groups, _right_groups=new_groups,
                      _labels=labels)

    warnings = list(old.warnings) + list(new.warnings) + list(join.warnings)
    for col in amount_columns:
        if col not in bridge_columns:
            if col in old.headers:
                warnings.append(
                    f"amount column {col!r} exists only in the old file; "
                    f"no totals bridge for it (join preflight still measured "
                    f"on the old file)")
            else:
                warnings.append(
                    f"amount column {col!r} exists only in the new file; "
                    f"no totals bridge for it and no join preflight measure "
                    f"(join measures read the old/left file)")
        if col in cols:
            warnings.append(f"column {col!r} is used as both key and amount")
    if tolerance is not None:
        for bridge in bridges:
            if abs(Fraction(bridge.delta)) > Fraction(tolerance):
                warnings.append(
                    f"tolerance {tolerance:f} is per-cell, but the "
                    f"{bridge.column!r} total moved by {bridge.delta:f}, "
                    f"more than the tolerance; small per-cell differences "
                    f"add up, so this is not a clean match")
    for bridge in bridges:
        if bridge.mixed_currency:
            warnings.append(
                f"mixed currencies in amount column {bridge.column!r}: "
                f"{', '.join(bridge.currencies)}; its totals add different "
                f"currencies together as if they were one unit, so the "
                f"bridge numbers for this column are not meaningful until "
                f"the column is converted to a single currency")
    blank_old = sum(1 for r in old.rows if _is_blank_key(r, cols))
    blank_new = sum(1 for r in new.rows if _is_blank_key(r, cols))
    if blank_old or blank_new:
        warnings.append(
            f"blank key rows: old={blank_old}, new={blank_new}; rows without a "
            f"key value group together and can match each other by accident")

    return Comparison(
        key=", ".join(cols),
        keys=cols,
        old_rows=len(old.rows),
        new_rows=len(new.rows),
        matched_keys=[labels[i] for i in ordered(matched)],
        added_keys=[labels[i] for i in ordered(added)],
        removed_keys=[labels[i] for i in ordered(removed)],
        changed=changed,
        columns_added=[c for c in new.headers if c not in old.headers],
        columns_removed=[c for c in old.headers if c not in new.headers],
        duplicate_keys_old=_duplicates(old_groups, cols, labels),
        duplicate_keys_new=_duplicates(new_groups, cols, labels),
        bridges=bridges,
        diagnoses=diagnoses,
        join_check=join,
        blank_key_rows_old=blank_old,
        blank_key_rows_new=blank_new,
        warnings=warnings,
        added_rows=[r for i in ordered(added) for r in new_groups[i]],
        removed_rows=[r for i in ordered(removed) for r in old_groups[i]],
        tolerance=tolerance,
        duplicate_group_changes=duplicate_group_changes,
        key_labels_old=[labels[i] for i in ordered(old_groups)],
        key_labels_new=[labels[i] for i in ordered(new_groups)],
        added_row_labels=[labels[i] for i in ordered(added)
                          for _ in new_groups[i]],
        removed_row_labels=[labels[i] for i in ordered(removed)
                            for _ in old_groups[i]],
    )


def _as_date_text(value: Any) -> Optional[str]:
    if isinstance(value, (datetime.datetime, datetime.date)):
        return _date_text(value)
    if isinstance(value, str):
        text = value.strip()
        for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S",
                    "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S.%f",
                    "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d %H:%M:%S%z"):
            try:
                parsed = datetime.datetime.strptime(text, fmt)
            except ValueError:
                continue
            return _date_text(parsed)
        try:
            return _date_text(datetime.date.fromisoformat(text))
        except ValueError:
            return None
    return None


def _cells_equal(a: Any, b: Any, tolerance: Optional[Decimal] = None) -> bool:
    if tolerance is not None and tolerance.is_finite() and tolerance == 0:
        tolerance = None
    if type(a) is type(b) and a == b:
        return True
    if isinstance(a, float) and a != a or isinstance(b, float) and b != b:
        return type(a) is type(b) and a != a and b != b
    if a is None or b is None:
        return a is None and b is None
    if isinstance(a, bool) or isinstance(b, bool):
        return type(a) is type(b) and a == b
    if isinstance(a, (datetime.datetime, datetime.date)) or \
            isinstance(b, (datetime.datetime, datetime.date)):
        da_text, db_text = _as_date_text(a), _as_date_text(b)
        if da_text is not None and db_text is not None:
            return da_text == db_text
        return False
    # A currency marker is part of the value: $100 is not 100, and not
    # €100, with or without tolerance. ($100 vs 100 USD stays equal:
    # the canonical currency is the same.)
    if set(_currencies_in(a)) != set(_currencies_in(b)):
        return False
    if tolerance is None and isinstance(a, str) and isinstance(b, str):
        return a == b
    da, db = to_decimal(a), to_decimal(b)
    if da is not None and db is not None and (
            tolerance is not None
            or not (isinstance(a, str) and isinstance(b, str))):
        if tolerance is not None:
            return abs(Fraction(da) - Fraction(db)) <= Fraction(tolerance)
        return da == db
    return display(a) == display(b)


def _cell_canonical(value: Any) -> tuple:
    """Value identity for duplicate-group multisets.

    Numeric values compare by exact value plus currency, so 100, "100"
    and 100.0 are one value while $100 and €100 are not; dates compare
    by ISO text (a date equals its ISO string); bool, null and text
    stay distinct types. Format-only numeric differences inside a
    duplicate group ("1.0" vs "1.00") are not value differences here.
    """
    if value is None:
        return ("null", "")
    if isinstance(value, bool):
        return ("bool", str(value).lower())
    date_text = _as_date_text(value)
    if date_text is not None and (isinstance(value, (datetime.datetime, datetime.date))
                                  or isinstance(value, str)):
        return ("date", date_text)
    number = to_decimal(value)
    if number is not None:
        return ("num", _decimal_identity(number),
                ",".join(sorted(set(_currencies_in(value)))))
    if isinstance(value, str):
        return ("str", value)
    return ("str", display(value))


def _group_values_equal(old_vals: list, new_vals: list,
                        tolerance: Optional[Decimal]) -> bool:
    from collections import Counter
    if Counter(map(_cell_canonical, old_vals)) == \
            Counter(map(_cell_canonical, new_vals)):
        return True
    if tolerance is None or len(old_vals) != len(new_vals):
        return False
    # Tolerance is per-cell; inside a group the honest pairing is the
    # sorted one. Non-numeric values must still match exactly as a
    # multiset, numeric ones pairwise within tolerance per currency.
    def split(vals):
        numeric, other = [], []
        for v in vals:
            number = to_decimal(v)
            if number is not None and not isinstance(v, bool):
                numeric.append((tuple(sorted(set(_currencies_in(v)))), number))
            else:
                other.append(_cell_canonical(v))
        return sorted(numeric), Counter(other)
    old_num, old_other = split(old_vals)
    new_num, new_other = split(new_vals)
    if old_other != new_other or len(old_num) != len(new_num):
        return False
    return all(oc == nc and abs(Fraction(ov) - Fraction(nv)) <= Fraction(tolerance)
               for (oc, ov), (nc, nv) in zip(old_num, new_num))


def _duplicate_group_changes(matched, old_groups, new_groups, common_columns,
                             labels, tolerance) -> list[DuplicateGroupChange]:
    changes: list[DuplicateGroupChange] = []
    for ident in sorted(matched, key=lambda i: _ident_sort_key(labels, i)):
        old_rows, new_rows = old_groups[ident], new_groups[ident]
        if len(old_rows) == 1 and len(new_rows) == 1:
            continue
        for col in common_columns:
            old_vals = [r.get(col) for r in old_rows]
            new_vals = [r.get(col) for r in new_rows]
            if _group_values_equal(old_vals, new_vals, tolerance):
                continue
            def shown(vals):
                return tuple(display(v) for v in sorted(
                    vals, key=lambda v: (_cell_canonical(v), display(v))))
            changes.append(DuplicateGroupChange(
                key=labels[ident], column=col,
                old_values=shown(old_vals), new_values=shown(new_vals)))
    return changes


def _frac_to_decimal(fr: Fraction) -> Decimal:
    """Exact Decimal for a Fraction whose denominator is 2^a*5^b."""
    num, den = fr.numerator, fr.denominator
    exp = 0
    while den % 2 == 0:
        den //= 2; num *= 5; exp -= 1
    while den % 5 == 0:
        den //= 5; num *= 2; exp -= 1
    if den != 1:  # cannot happen for decimal inputs; fall back safely
        return Decimal(num) / Decimal(den)
    sign = 1 if num < 0 else 0
    digits = tuple(int(c) for c in str(abs(num))) or (0,)
    return Decimal((sign, digits, exp))


_MISSING_TEXT = {"", "-", "—", "n/a", "na", "null", "none", "."}


def _group_sums(groups: dict[tuple, list[dict[str, Any]]], column: str,
                collect_currencies: bool = False):
    """One pass: per-key exact sums, grand total, bad/missing counts.

    Sums accumulate as Fraction so no Decimal context precision ever
    rounds a total, at any magnitude or row count.
    """
    sums: dict[tuple, Decimal] = {}
    total, bad, missing = Fraction(0), 0, 0
    currencies: set[str] = set()
    for ident, rows in groups.items():
        group_total = Fraction(0)
        for row in rows:
            raw = row.get(column)
            value = to_decimal(raw)
            if value is None:
                if raw is None or (isinstance(raw, str)
                                   and raw.strip().casefold() in _MISSING_TEXT):
                    missing += 1
                else:
                    bad += 1
            else:
                group_total += Fraction(value)
                if collect_currencies:
                    currencies.update(_currencies_in(raw))
        sums[ident] = _frac_to_decimal(group_total)
        total += group_total
    return sums, _frac_to_decimal(total), bad, missing, currencies


def _bridge(column, old_groups, new_groups, matched, added, removed) -> Bridge:
    old_sums, old_total, bad_old, miss_old, old_cur = _group_sums(
        old_groups, column, collect_currencies=True)
    new_sums, new_total, bad_new, miss_new, new_cur = _group_sums(
        new_groups, column, collect_currencies=True)
    added_total = _frac_to_decimal(sum((Fraction(new_sums[i]) for i in added), Fraction(0)))
    removed_total = _frac_to_decimal(sum((Fraction(old_sums[i]) for i in removed), Fraction(0)))
    changed_delta = Fraction(0)
    duplicate_delta = Fraction(0)
    for i in matched:
        delta = Fraction(new_sums[i]) - Fraction(old_sums[i])
        if len(old_groups[i]) == 1 and len(new_groups[i]) == 1:
            changed_delta += delta
        else:
            duplicate_delta += delta
    return Bridge(column, old_total, new_total, added_total, removed_total,
                  _frac_to_decimal(changed_delta),
                  duplicate_delta=_frac_to_decimal(duplicate_delta),
                  non_numeric_old=bad_old, non_numeric_new=bad_new,
                  missing_old=miss_old, missing_new=miss_new,
                  currencies=sorted(old_cur | new_cur))


def join_check(left: Table, right: Table, key: KeyArg,
               measure_column: Union[None, str, Iterable[str]] = None,
               _left_groups=None, _right_groups=None, _labels=None) -> JoinCheck:
    cols = key_columns(key)
    for col in cols:
        _require_column(left, col, "Key")
        _require_column(right, col, "Key")
    if measure_column is None:
        measures_cols: list[str] = []
    elif isinstance(measure_column, str):
        measures_cols = [measure_column]
    else:
        measures_cols = list(dict.fromkeys(str(c).strip() for c in measure_column))
    for col in measures_cols:
        _require_column(left, col, "Measure")
    left_groups = _left_groups if _left_groups is not None else group_rows(left, cols)
    right_groups = _right_groups if _right_groups is not None else group_rows(right, cols)
    matched = set(left_groups) & set(right_groups)
    inner_rows = sum(len(left_groups[i]) * len(right_groups[i]) for i in matched)
    left_unmatched = sum(len(rows) for ident, rows in left_groups.items() if ident not in matched)
    right_unmatched = sum(len(rows) for ident, rows in right_groups.items() if ident not in matched)
    warnings: list[str] = []
    blank_left = sum(1 for r in left.rows if _is_blank_key(r, cols))
    blank_right = sum(1 for r in right.rows if _is_blank_key(r, cols))
    if blank_left or blank_right:
        warnings.append(f"blank key rows in join: left={blank_left}, right={blank_right}; "
                        f"blank keys match each other and inflate the join")
    measures: list[MeasureCheck] = []
    for col in measures_cols:
        left_sums, before, bad, missing, _ = _group_sums(left_groups, col)
        after = Fraction(0)
        matched_before = Fraction(0)
        for ident in matched:
            matched_before += Fraction(left_sums[ident])
            after += Fraction(left_sums[ident]) * len(right_groups[ident])
        measures.append(MeasureCheck(col, before, _frac_to_decimal(after),
                                     _frac_to_decimal(matched_before),
                                     non_numeric=bad, missing=missing))
        if bad or missing:
            warnings.append(f"measure {col!r}: {bad} non-numeric and {missing} "
                            f"missing cell(s) counted as 0 in join preflight")
    return JoinCheck(
        left_rows=len(left.rows),
        right_rows=len(right.rows),
        inner_join_rows=inner_rows,
        left_join_rows=inner_rows + left_unmatched,
        matched_keys=len(matched),
        left_unmatched_rows=left_unmatched,
        right_unmatched_rows=right_unmatched,
        duplicate_keys_left=_duplicates(
            left_groups, cols,
            _labels or _label_map(left_groups, right_groups, cols=cols)),
        duplicate_keys_right=_duplicates(
            right_groups, cols,
            _labels or _label_map(left_groups, right_groups, cols=cols)),
        measures=measures,
        warnings=warnings,
    )


_INVISIBLE_TABLE = {ord(ch): None for ch in INVISIBLE}


def _strip_invisible(text: str) -> str:
    return text.translate(_INVISIBLE_TABLE)


def _nfc(text: str) -> str:
    # ASCII is already in NFC; skip the normaliser for the common case.
    return text if text.isascii() else unicodedata.normalize("NFC", text)


def _cleaned(text: str) -> str:
    return _strip_invisible(text).strip()


def _classify(value: Any, candidate_value: Any) -> Optional[tuple[str, str]]:
    """Return (reason, detail) if candidate explains value, else None.

    Combined causes are recognised: whitespace + case + normalization +
    internal-whitespace differences together still classify, with every
    contributing cause named.
    """
    text, cand = display(value), display(candidate_value)
    if (value is None) != (candidate_value is None):
        other = candidate_value if value is None else value
        if isinstance(other, str) and other == "":
            return ("empty-vs-null",
                    "one side is an empty cell (null) and the other is empty text; "
                    "they look identical but do not match")
        if isinstance(other, str) and other.strip() == "":
            return ("empty-vs-whitespace",
                    "one side is an empty cell (null) and the other is whitespace only")
    if isinstance(value, bool) != isinstance(candidate_value, bool):
        other = candidate_value if isinstance(value, bool) else value
        flag = value if isinstance(value, bool) else candidate_value
        if isinstance(other, (int, float, Decimal)) and not isinstance(other, bool) \
                and Decimal(str(other)) == int(flag):
            return ("boolean-vs-number",
                    f"{flag!r} is stored as a boolean on one side and the "
                    f"number {other!r} on the other")
        if isinstance(other, str) and other.strip().casefold() == str(flag).casefold():
            return ("boolean-vs-text",
                    f"{flag!r} is stored as a boolean on one side and text "
                    f"{other!r} on the other")
    # Currency difference is its own reason, never a format suggestion.
    cur_v, cur_c = _currencies_in(value), _currencies_in(candidate_value)
    dv, dc = to_decimal(value), to_decimal(candidate_value)
    if set(cur_v) != set(cur_c) and dv is not None and dv == dc:
        if cur_v and cur_c:
            detail = (f"same number in different currencies "
                      f"({', '.join(cur_v)} vs {', '.join(cur_c)})")
        else:
            marked = cur_v or cur_c
            detail = (f"same number, but one side carries currency "
                      f"{', '.join(marked)} and the other is a plain number")
        return ("currency-difference",
                detail + "; converting currency is a business decision, "
                "not a formatting fix")
    if text == cand:
        if type(value) is not type(candidate_value):
            da, db = _as_date_text(value), _as_date_text(candidate_value)
            if da is not None and da == db:
                return ("date-vs-text", "same date stored as a date on one side "
                                        "and as text on the other")
            return ("text-vs-number",
                    f"{text!r} is stored as {type(value).__name__} on one side and "
                    f"{type(candidate_value).__name__} on the other")
        return None
    da, db = _as_date_text(value), _as_date_text(candidate_value)
    if da is not None and da == db:
        return ("date-vs-text", "same date in different representations")
    # Combined text transforms.
    def canon(t):
        return " ".join(_nfc(_cleaned(t)).casefold().split())
    if canon(text) == canon(cand) and text != cand:
        reasons = []
        found = [ch for ch in text + cand if ch in INVISIBLE]
        if found:
            names = ", ".join(sorted({f"{INVISIBLE[ch]} (U+{ord(ch):04X})" for ch in found}))
            reasons.append(("invisible-character", f"invisible character(s): {names}"))
        if text.strip() != text or cand.strip() != cand:
            if not found:
                reasons.append(("extra-whitespace", "leading/trailing whitespace"))
        if _nfc(text) != text or _nfc(cand) != cand:
            if _nfc(_cleaned(text)) == _nfc(_cleaned(cand)) and _cleaned(text) != _cleaned(cand):
                reasons.append(("unicode-normalization", "different Unicode normalization forms"))
        if _cleaned(text).casefold() == _cleaned(cand).casefold() \
                and _cleaned(text) != _cleaned(cand):
            reasons.append(("case-difference", "letter case"))
        if " ".join(text.split()) == " ".join(cand.split()) \
                and text.strip() != cand.strip() and not reasons:
            reasons.append(("internal-whitespace", "repeated internal whitespace"))
        if not reasons:
            reasons.append(("internal-whitespace", "repeated internal whitespace"))
        if len(reasons) == 1:
            reason, detail = reasons[0]
            return (reason, f"differs only by {detail}" if reason != "invisible-character"
                    else f"differs only by {detail}")
        return ("multiple-differences",
                "differs by " + " and ".join(d for _, d in reasons))
    if dv is not None and dc is not None and dv == dc:
        def strip_zeros(t):
            t = t.strip()
            sign = ""
            if t[:1] in "+-":
                sign, t = t[0], t[1:]
            return sign + (t.lstrip("0") or "0")
        if strip_zeros(text) == strip_zeros(cand) and text.strip() != cand.strip():
            return ("leading-zeros", "same number, different leading zeros")
        return ("text-vs-number", "same numeric value stored in different forms")
    return None



def diagnose_unmatched(old, new, key, removed, added, old_groups, new_groups,
                       labels=None) -> list[Diagnosis]:
    """Classify each unmatched key against near matches on the other side.

    Candidate lookup is indexed by each normalisation the classifier uses,
    so this stays near-linear instead of comparing every unmatched key
    against every key on the other side. Composite keys are diagnosed
    component by component.
    """
    cols = key_columns(key)
    if labels is None:
        labels = _label_map(old_groups, new_groups, cols=cols)
    diagnoses: list[Diagnosis] = []
    for side, idents, groups, other_groups in (
        ("old", removed, old_groups, new_groups),
        ("new", added, new_groups, old_groups),
    ):
        if not idents:
            # Nothing to diagnose on this side; do not build indexes over
            # the whole other file (this alone cost seconds at 100k rows
            # even for identical files).
            continue
        other_idents = sorted(other_groups,
                              key=lambda i: _ident_sort_key(labels, i))
        other_rows = [other_groups[i][0] for i in other_idents]
        other_label_by_row = {id(other_groups[i][0]): labels[i]
                              for i in other_idents}

        def values(row):
            return tuple(row.get(c) for c in cols)

        def decimal_key(vals, texts):
            out = []
            for v, t in zip(vals, texts):
                d = to_decimal(v)
                out.append(_decimal_identity(d) if d is not None else t)
            return tuple(out)

        def bool_key(vals, texts):
            return tuple(str(int(v)) if isinstance(v, bool) else t
                         for v, t in zip(vals, texts))

        transforms = [
            lambda vals, texts: texts,
            lambda vals, texts: tuple(_cleaned(t) for t in texts),
            lambda vals, texts: tuple(t.strip().casefold() for t in texts),
            lambda vals, texts: tuple(_nfc(t) for t in texts),
            decimal_key,
            bool_key,
            lambda vals, texts: tuple(" ".join(t.split()) for t in texts),
            lambda vals, texts: tuple(
                " ".join(_nfc(_cleaned(t)).casefold().split()) for t in texts),
            lambda vals, texts: tuple(
                (_as_date_text(v) or t) for v, t in zip(vals, texts)),
        ]
        # One pass over the other side builds every index; display text is
        # computed once per row instead of once per transform.
        indexes: list[dict[Any, list[Any]]] = [defaultdict(list) for _ in transforms]
        for r in other_rows:
            vals = values(r)
            texts = tuple(display(v) for v in vals)
            for fn, idx in zip(transforms, indexes):
                idx[fn(vals, texts)].append(r)
        for ident in sorted(idents, key=lambda i: _ident_sort_key(labels, i)):
            row = groups[ident][0]
            vals = values(row)
            texts = tuple(display(v) for v in vals)
            found: Optional[Diagnosis] = None
            seen: set[int] = set()
            for fn, idx in zip(transforms, indexes):
                if found:
                    break
                for candidate_row in idx.get(fn(vals, texts), []):
                    if id(candidate_row) in seen:
                        continue
                    seen.add(id(candidate_row))
                    cand_vals = values(candidate_row)
                    # Every differing component must be explained, and
                    # every explanation is reported: naming only the
                    # first would leave the user fixing one column and
                    # still not matching.
                    parts: list[tuple[str, str]] = []
                    explained = True
                    for pos, (v, cv) in enumerate(zip(vals, cand_vals)):
                        if key_identity(v) == key_identity(cv):
                            continue
                        result = _classify(v, cv)
                        if result is None:
                            explained = False
                            break
                        reason, detail = result
                        if len(cols) > 1:
                            detail = f"key column {cols[pos]!r}: {detail}"
                        parts.append((reason, detail))
                    if explained and parts:
                        reasons = {r for r, _ in parts}
                        reason = (parts[0][0] if len(reasons) == 1
                                  else "multiple-differences")
                        found = Diagnosis(
                            labels[ident], side, reason,
                            "; ".join(d for _, d in parts),
                            other_label_by_row[id(candidate_row)])
                        break
            diagnoses.append(found or Diagnosis(
                labels[ident], side, "not-present",
                "no similar key exists on the other side; the record is genuinely absent"))
    return diagnoses


_SAFE_FIX_REASONS = {"extra-whitespace", "invisible-character", "case-difference",
                     "unicode-normalization", "leading-zeros",
                     "internal-whitespace", "multiple-differences"}


def fixed_key_suggestions(comparison: Comparison) -> list[dict[str, str]]:
    """Suggested cleaned key for unmatched keys with a safe near match.

    Currency, type and empty/null differences are never suggested as
    fixes: changing them is a business decision, not formatting. When
    several keys would collapse onto one suggestion, or the suggestion
    already exists as a key in the same file, the note says so:
    applying it would create a duplicate.
    """
    raw = [d for d in comparison.diagnoses
           if d.candidate is not None and d.reason in _SAFE_FIX_REASONS]
    target_counts: dict[str, int] = {}
    for d in raw:
        target_counts[d.candidate] = target_counts.get(d.candidate, 0) + 1
    existing = {"old": set(comparison.key_labels_old),
                "new": set(comparison.key_labels_new)}
    suggestions = []
    for d in raw:
        notes = []
        if target_counts.get(d.candidate, 0) > 1:
            notes.append("warning: multiple keys map to this suggestion; "
                         "applying all would create duplicates")
        if d.candidate in existing.get(d.side, set()):
            notes.append(
                f"warning: suggested key already exists in the {d.side} "
                f"file; applying this fix would create a duplicate key")
        note = "; ".join(notes)
        suggestions.append({
            "side": d.side,
            "original_key": d.key,
            "suggested_key": d.candidate,
            "reason": d.reason,
            "note": note,
        })
    return suggestions



def diff_rows(comparison: Comparison) -> list[dict[str, str]]:
    """Tabular diff: added/removed records, changed cells, column changes,
    and duplicate-group total movements that cell diff cannot attribute."""
    out: list[dict[str, str]] = []
    cols = comparison.keys or key_columns(comparison.key)
    for col in comparison.columns_added:
        out.append({"type": "column-added", "key": "", "column": col,
                    "old_value": "", "new_value": col})
    for col in comparison.columns_removed:
        out.append({"type": "column-removed", "key": "", "column": col,
                    "old_value": col, "new_value": ""})
    added_labels = comparison.added_row_labels or [
        _key_label(row, cols) for row in comparison.added_rows]
    removed_labels = comparison.removed_row_labels or [
        _key_label(row, cols) for row in comparison.removed_rows]
    for row, label in zip(comparison.added_rows, added_labels):
        out.append({"type": "added", "key": label, "column": "",
                    "old_value": "", "new_value": _row_text(row)})
    for row, label in zip(comparison.removed_rows, removed_labels):
        out.append({"type": "removed", "key": label, "column": "",
                    "old_value": _row_text(row), "new_value": ""})
    for ch in comparison.changed:
        out.append({"type": "changed", "key": ch.key, "column": ch.column,
                    "old_value": display(ch.old), "new_value": display(ch.new)})
    import json as _json
    for change in comparison.duplicate_group_changes:
        out.append({"type": "duplicate-group-changed", "key": change.key,
                    "column": change.column,
                    "old_value": _json.dumps(list(change.old_values),
                                             ensure_ascii=False),
                    "new_value": _json.dumps(list(change.new_values),
                                             ensure_ascii=False)})
    for b in comparison.bridges:
        if b.duplicate_delta != 0:
            out.append({"type": "duplicate-group-delta", "key": "",
                        "column": b.column, "old_value": "",
                        "new_value": str(b.duplicate_delta)})
    return out


def _row_text(row: dict[str, Any]) -> str:
    import json as _json
    return _json.dumps({k: (None if v is None else display(v))
                        for k, v in row.items()}, ensure_ascii=False, sort_keys=True)
