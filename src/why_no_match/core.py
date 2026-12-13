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
from collections import defaultdict
from dataclasses import dataclass, field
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
        try:
            return raw.decode(encoding), encoding, []
        except (UnicodeDecodeError, LookupError) as exc:
            raise ValueError(
                f"Cannot decode {path} with encoding {encoding!r}: {exc}. "
                f"Try --encoding utf-8, utf-16 or cp1252.") from exc
    for bom, enc in ((codecs.BOM_UTF32_LE, "utf-32"), (codecs.BOM_UTF32_BE, "utf-32"),
                     (codecs.BOM_UTF8, "utf-8-sig"), (codecs.BOM_UTF16_LE, "utf-16"),
                     (codecs.BOM_UTF16_BE, "utf-16")):
        if raw.startswith(bom):
            return raw.decode(enc), enc, []
    if b"\x00" in raw[:4096]:
        sample = raw[:4096]
        enc = "utf-16-le" if sample[1::2].count(0) > sample[0::2].count(0) else "utf-16-be"
        try:
            return raw.decode(enc), enc, [f"{path.name}: detected {enc} encoding (no BOM)"]
        except UnicodeDecodeError:
            pass
    try:
        return raw.decode("utf-8-sig"), "utf-8-sig", []
    except UnicodeDecodeError:
        return raw.decode("cp1252"), "cp1252", [
            f"{path.name}: not valid UTF-8; decoded as cp1252 (Windows/Latin-1). "
            f"Pass --encoding to override."]


def _check_headers(headers: list[str], path: Path) -> list[str]:
    headers = [h.strip() for h in headers]
    if not headers or all(h == "" for h in headers):
        raise ValueError(f"{path} is empty or has no header row")
    blank = [i + 1 for i, h in enumerate(headers) if h == ""]
    if blank:
        raise ValueError(f"{path}: blank column name(s) at position(s) {blank}; "
                         f"name every column so no data is dropped silently")
    seen: dict[str, int] = {}
    for h in headers:
        seen[h] = seen.get(h, 0) + 1
    dups = sorted(h for h, n in seen.items() if n > 1)
    if dups:
        raise ValueError(
            f"Duplicate column name(s) in {path}: {dups}. Rename them so each "
            f"column is unique; comparing would silently drop one of them.")
    return headers


def read_table(path: str | Path, sheet: Optional[str] = None,
               encoding: Optional[str] = None) -> Table:
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix in {".csv", ".tsv", ".txt"}:
        raw = p.read_bytes()
        if not raw.strip():
            raise ValueError(f"{p} is empty (no header row, no rows)")
        text, used_encoding, warnings = _decode(raw, p, encoding)
        if "\x00" in text:
            raise ValueError(f"{p} contains NUL bytes; it is probably not a text "
                             f"CSV (check the encoding, e.g. --encoding utf-16)")
        delimiter = "\t" if suffix == ".tsv" else ","
        if suffix == ".csv":
            try:
                delimiter = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|").delimiter
            except csv.Error:
                delimiter = ","
        csv.field_size_limit(min(sys.maxsize, 2**31 - 1))
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
        try:
            raw_rows = list(reader)
        except csv.Error as exc:
            raise ValueError(
                f"Invalid CSV in {p}: {exc}. Check for an unclosed quote; "
                f"refusing to compare a file that may be truncated.") from exc
        raw_rows = [r for r in raw_rows if r and any(c != "" for c in r)]
        if not raw_rows:
            raise ValueError(f"{p} is empty (no header row, no rows)")
        headers = _check_headers(raw_rows[0], p)
        rows = []
        for lineno, raw_row in enumerate(raw_rows[1:], start=2):
            if len(raw_row) != len(headers):
                raise ValueError(
                    f"{p} line {lineno}: row has {len(raw_row)} fields but the "
                    f"header has {len(headers)}; refusing to drop or invent values")
            rows.append(dict(zip(headers, raw_row)))
        return Table(str(p), headers, rows, encoding=used_encoding, warnings=warnings)
    if suffix in {".xlsx", ".xlsm"}:
        from openpyxl import load_workbook
        from openpyxl.utils.exceptions import InvalidFileException

        try:
            wb = load_workbook(p, read_only=True, data_only=True)
        except (InvalidFileException, KeyError, OSError, ValueError) as exc:
            raise ValueError(f"Cannot read workbook {p}: {exc}") from exc
        if sheet is not None and sheet not in wb.sheetnames:
            raise ValueError(f"Sheet {sheet!r} not found in {p} "
                             f"(sheets: {wb.sheetnames})")
        ws = wb[sheet] if sheet else wb[wb.sheetnames[0]]
        warnings: list[str] = []
        try:
            merged = list(ws.merged_cells.ranges)
        except Exception:
            merged = []
        if merged:
            warnings.append(
                f"{p.name}: {len(merged)} merged cell range(s); only the top-left "
                f"cell of each merge holds a value, the rest read as blank")
        it = ws.iter_rows(values_only=True)
        try:
            header_row = next(it)
        except StopIteration:
            wb.close()
            raise ValueError(f"{p} sheet {ws.title!r} is empty (no header row)")
        raw_data = [r for r in it if not all(v is None for v in r)]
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
    raise ValueError(f"Unsupported file type: {suffix} (expected .csv, .tsv or .xlsx)")


def key_columns(key: KeyArg) -> list[str]:
    """Normalise a key argument: 'id', 'branch,invoice' or ['branch', 'invoice']."""
    if isinstance(key, str):
        cols = [c.strip() for c in key.split(",") if c.strip()]
    else:
        cols = [str(c).strip() for c in key if str(c).strip()]
    if not cols:
        raise ValueError("At least one key column is required")
    return cols


def _date_text(value: Any) -> str:
    if isinstance(value, datetime.datetime):
        if value.time() == datetime.time(0, 0):
            return value.date().isoformat()
        return value.isoformat(sep=" ")
    return value.isoformat()


def key_identity(value: Any) -> tuple[str, str]:
    """Exact identity of a key value, including its type.

    123 (number) and "123" (text) are different identities, because Excel
    VLOOKUP and most joins treat them as different. That difference is one
    of the mismatch causes this tool diagnoses.
    """
    if value is None:
        return ("null", "")
    if isinstance(value, bool):
        return ("bool", str(value).lower())
    if isinstance(value, (datetime.datetime, datetime.date)):
        return ("date", _date_text(value))
    if isinstance(value, (int, float, Decimal)):
        return ("num", format(Decimal(str(value)).normalize(), "f"))
    return ("str", str(value))


def display(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (datetime.datetime, datetime.date)):
        return _date_text(value)
    return str(value)


_CURRENCY = r"(?:[$€£¥₹]|EGP|USD|EUR|GBP|SAR|AED|KWD|QAR|JPY|CHF|CAD|AUD)"
_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def to_decimal(value: Any) -> Optional[Decimal]:
    """Parse an amount exactly, or return None when it is not a number.

    Documented formats: plain and signed numbers; thousands separators
    (1,000 / 1_000); European decimal comma (1,5 / 1.234,56); accounting
    negatives in parentheses ((500) = -500); a currency symbol or code on
    either side ($1,000, 1000 EGP); percentages as fractions (12% = 0.12,
    matching how Excel stores them); Arabic-Indic digits (٥٠٠ = 500); and
    the Unicode minus sign. Infinity/NaN are not amounts.
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        try:
            result = Decimal(str(value))
        except InvalidOperation:
            return None
        return result if result.is_finite() else None
    text = str(value).strip().translate(_ARABIC_DIGITS).replace("\u2212", "-")
    if text in {"", "-", "—"}:
        return None
    percent = text.endswith("%")
    if percent:
        text = text[:-1].strip()
    negative = False
    text = re.sub(rf"^{_CURRENCY}\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(rf"\s*{_CURRENCY}$", "", text, flags=re.IGNORECASE)
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1].strip()
        text = re.sub(rf"^{_CURRENCY}\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(rf"\s*{_CURRENCY}$", "", text, flags=re.IGNORECASE)
    if re.fullmatch(r"-?\d{1,3}(_\d{3})+(\.\d+)?", text):
        text = text.replace("_", "")
    elif "_" in text:
        return None
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", text):
        text = text.replace(",", "")
    elif re.fullmatch(r"-?\d{1,3}(\.\d{3})+,\d+", text):
        text = text.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d+,\d+", text):
        text = text.replace(",", ".")
    elif "," in text:
        return None
    try:
        result = Decimal(text)
    except InvalidOperation:
        return None
    if not result.is_finite():
        return None
    if negative:
        result = -abs(result)
    if percent:
        result = result / Decimal(100)
    return result


def group_rows(table: Table, key: KeyArg) -> dict[tuple, list[dict[str, Any]]]:
    cols = key_columns(key)
    groups: dict[tuple, list[dict[str, Any]]] = defaultdict(list)
    for row in table.rows:
        groups[tuple(key_identity(row.get(c)) for c in cols)].append(row)
    return dict(groups)


def _key_label(row: dict[str, Any], cols: list[str]) -> str:
    return " | ".join(display(row.get(c)) for c in cols)


@dataclass
class CellChange:
    key: str
    column: str
    old: Any
    new: Any


@dataclass
class Bridge:
    column: str
    old_total: Decimal
    new_total: Decimal
    added_total: Decimal
    removed_total: Decimal
    changed_delta: Decimal
    non_numeric_old: int = 0
    non_numeric_new: int = 0
    missing_old: int = 0
    missing_new: int = 0

    @property
    def delta(self) -> Decimal:
        return self.new_total - self.old_total

    @property
    def closes(self) -> bool:
        return self.old_total + self.added_total - self.removed_total + self.changed_delta == self.new_total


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

    @property
    def net_change(self) -> Decimal:
        return self.after_inner_join - self.before

    @property
    def duplication_effect(self) -> Decimal:
        return self.after_inner_join - self.matched_before

    @property
    def disappearance_effect(self) -> Decimal:
        return self.matched_before - self.before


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

    @property
    def is_clean(self) -> bool:
        return not (self.added_keys or self.removed_keys or self.changed
                    or self.duplicate_keys_old or self.duplicate_keys_new
                    or self.columns_added or self.columns_removed)


def _duplicates(groups: dict[tuple, list[dict[str, Any]]], cols: list[str]) -> dict[str, int]:
    dup = [(ident, rows) for ident, rows in groups.items() if len(rows) > 1]
    labels = [_key_label(rows[0], cols) for _, rows in dup]
    out: dict[str, int] = {}
    for (ident, rows), label in zip(dup, labels):
        if labels.count(label) > 1:
            kinds = {"num": "number", "str": "text", "bool": "boolean",
                     "null": "null", "date": "date"}
            suffix = ", ".join(kinds.get(part[0], part[0]) for part in ident)
            label = f"{label} ({suffix})"
        out[label] = len(rows)
    return out


def _require_column(table: Table, column: str, kind: str) -> None:
    if column in table.headers:
        return
    hint = ""
    for h in table.headers:
        if h.strip().casefold() == column.strip().casefold():
            hint = f"; did you mean {h!r}?"
            break
    raise ValueError(f"{kind} column {column!r} not found in {table.path} "
                     f"(columns: {table.headers}){hint}")


def _is_blank_key(row: dict[str, Any], cols: list[str]) -> bool:
    return any(row.get(c) is None or (isinstance(row.get(c), str) and row.get(c).strip() == "")
               for c in cols)


def compare(old: Table, new: Table, key: KeyArg,
            amount_columns: Iterable[str] = (),
            tolerance: Optional[Decimal] = None) -> Comparison:
    cols = key_columns(key)
    amount_columns = list(amount_columns)
    for col in cols:
        _require_column(old, col, "Key")
        _require_column(new, col, "Key")
    for col in amount_columns:
        if col not in old.headers or col not in new.headers:
            raise ValueError(
                f"Amount column {col!r} must exist in both files "
                f"(old columns: {old.headers}, new columns: {new.headers})")

    old_groups = group_rows(old, cols)
    new_groups = group_rows(new, cols)
    old_keys, new_keys = set(old_groups), set(new_groups)
    matched = old_keys & new_keys
    added = new_keys - old_keys
    removed = old_keys - new_keys

    def label(ident: tuple, groups) -> str:
        return _key_label(groups[ident][0], cols)

    common_columns = [c for c in old.headers if c in new.headers and c not in cols]
    changed: list[CellChange] = []
    for ident in sorted(matched, key=lambda i: label(i, old_groups)):
        old_rows, new_rows = old_groups[ident], new_groups[ident]
        if len(old_rows) != 1 or len(new_rows) != 1:
            continue
        for col in common_columns:
            ov, nv = old_rows[0].get(col), new_rows[0].get(col)
            if not _cells_equal(ov, nv, tolerance):
                changed.append(CellChange(label(ident, old_groups), col, ov, nv))

    bridges = [_bridge(old, new, col, old_groups, new_groups, matched, added, removed)
               for col in amount_columns]
    diagnoses = diagnose_unmatched(old, new, cols, removed, added, old_groups, new_groups)
    join = join_check(old, new, cols, amount_columns)

    warnings = list(old.warnings) + list(new.warnings)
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
        matched_keys=sorted(label(i, old_groups) for i in matched),
        added_keys=sorted(label(i, new_groups) for i in added),
        removed_keys=sorted(label(i, old_groups) for i in removed),
        changed=changed,
        columns_added=[c for c in new.headers if c not in old.headers],
        columns_removed=[c for c in old.headers if c not in new.headers],
        duplicate_keys_old=_duplicates(old_groups, cols),
        duplicate_keys_new=_duplicates(new_groups, cols),
        bridges=bridges,
        diagnoses=diagnoses,
        join_check=join,
        blank_key_rows_old=blank_old,
        blank_key_rows_new=blank_new,
        warnings=warnings,
        added_rows=[r for i in sorted(added, key=lambda i: label(i, new_groups))
                    for r in new_groups[i]],
        removed_rows=[r for i in sorted(removed, key=lambda i: label(i, old_groups))
                      for r in old_groups[i]],
        tolerance=tolerance,
    )


def _as_date_text(value: Any) -> Optional[str]:
    if isinstance(value, (datetime.datetime, datetime.date)):
        return _date_text(value)
    if isinstance(value, str):
        text = value.strip()
        for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                parsed = datetime.datetime.strptime(text, fmt)
            except ValueError:
                continue
            return _date_text(parsed)
    return None


def _cells_equal(a: Any, b: Any, tolerance: Optional[Decimal] = None) -> bool:
    da_text, db_text = _as_date_text(a), _as_date_text(b)
    if da_text is not None and db_text is not None and (
            isinstance(a, (datetime.datetime, datetime.date))
            or isinstance(b, (datetime.datetime, datetime.date))):
        return da_text == db_text
    da, db = to_decimal(a), to_decimal(b)
    if da is not None and db is not None and not (isinstance(a, str) and isinstance(b, str)):
        if tolerance is not None:
            return abs(da - db) <= tolerance
        return da == db
    if tolerance is not None and da is not None and db is not None:
        return abs(da - db) <= tolerance
    return display(a) == display(b)


def _sum_column(rows: list[dict[str, Any]], column: str) -> tuple[Decimal, int, int]:
    total, bad, missing = Decimal(0), 0, 0
    for row in rows:
        raw = row.get(column)
        value = to_decimal(raw)
        if value is None:
            if raw in (None, ""):
                missing += 1
            else:
                bad += 1
        else:
            total += value
    return total, bad, missing


def _bridge(old, new, column, old_groups, new_groups, matched, added, removed) -> Bridge:
    old_total, bad_old, miss_old = _sum_column(old.rows, column)
    new_total, bad_new, miss_new = _sum_column(new.rows, column)
    added_total = sum((_sum_column(new_groups[i], column)[0] for i in added), Decimal(0))
    removed_total = sum((_sum_column(old_groups[i], column)[0] for i in removed), Decimal(0))
    changed_delta = Decimal(0)
    for ident in matched:
        changed_delta += _sum_column(new_groups[ident], column)[0] - _sum_column(old_groups[ident], column)[0]
    return Bridge(column, old_total, new_total, added_total, removed_total, changed_delta,
                  bad_old, bad_new, miss_old, miss_new)


def join_check(left: Table, right: Table, key: KeyArg,
               measure_column: Union[None, str, Iterable[str]] = None) -> JoinCheck:
    cols = key_columns(key)
    if measure_column is None:
        measures_cols: list[str] = []
    elif isinstance(measure_column, str):
        measures_cols = [measure_column]
    else:
        measures_cols = list(measure_column)
    left_groups = group_rows(left, cols)
    right_groups = group_rows(right, cols)
    matched = set(left_groups) & set(right_groups)
    inner_rows = sum(len(left_groups[i]) * len(right_groups[i]) for i in matched)
    left_unmatched = sum(len(rows) for ident, rows in left_groups.items() if ident not in matched)
    right_unmatched = sum(len(rows) for ident, rows in right_groups.items() if ident not in matched)

    measures: list[MeasureCheck] = []
    for col in measures_cols:
        if col not in left.headers:
            continue
        before, _, _ = _sum_column(left.rows, col)
        after = Decimal(0)
        matched_before = Decimal(0)
        for ident in matched:
            left_sum, _, _ = _sum_column(left_groups[ident], col)
            matched_before += left_sum
            after += left_sum * len(right_groups[ident])
        measures.append(MeasureCheck(col, before, after, matched_before))

    return JoinCheck(
        left_rows=len(left.rows),
        right_rows=len(right.rows),
        inner_join_rows=inner_rows,
        left_join_rows=inner_rows + left_unmatched,
        matched_keys=len(matched),
        left_unmatched_rows=left_unmatched,
        right_unmatched_rows=right_unmatched,
        duplicate_keys_left=_duplicates(left_groups, cols),
        duplicate_keys_right=_duplicates(right_groups, cols),
        measures=measures,
    )


def _strip_invisible(text: str) -> str:
    return "".join(ch for ch in text if ch not in INVISIBLE)


def _cleaned(text: str) -> str:
    return _strip_invisible(text).strip()


def _classify(value: Any, candidate_value: Any) -> Optional[tuple[str, str]]:
    """Return (reason, detail) if candidate explains value, else None."""
    text, cand = display(value), display(candidate_value)
    if (value is None) != (candidate_value is None) and text == cand:
        return ("empty-vs-null",
                "one side is an empty cell (null) and the other is empty text; "
                "they look identical but do not match")
    if isinstance(value, bool) != isinstance(candidate_value, bool):
        other = candidate_value if isinstance(value, bool) else value
        flag = value if isinstance(value, bool) else candidate_value
        if isinstance(other, (int, float)) and int(flag) == other:
            return ("boolean-vs-number",
                    f"{flag!r} is stored as a boolean on one side and the "
                    f"number {other!r} on the other")
    if text == cand:
        if type(value) is not type(candidate_value):
            return ("text-vs-number",
                    f"{text!r} is stored as {type(value).__name__} on one side and "
                    f"{type(candidate_value).__name__} on the other")
        return None
    if _cleaned(text) == _cleaned(cand):
        found = [ch for ch in text + cand if ch in INVISIBLE]
        if found:
            names = ", ".join(sorted({f"{INVISIBLE[ch]} (U+{ord(ch):04X})" for ch in found}))
            return ("invisible-character", f"differs only by invisible character(s): {names}")
        return ("extra-whitespace", "differs only by leading/trailing whitespace")
    if text.strip().casefold() == cand.strip().casefold():
        return ("case-difference", "differs only by letter case")
    if unicodedata.normalize("NFC", text) == unicodedata.normalize("NFC", cand):
        return ("unicode-normalization",
                "same text in different Unicode normalization forms (NFC/NFD)")
    dv, dc = to_decimal(value), to_decimal(candidate_value)
    if dv is not None and dc is not None and dv == dc:
        stripped_v = text.strip().lstrip("0")
        stripped_c = cand.strip().lstrip("0")
        if stripped_v == stripped_c and text.strip() != cand.strip():
            return ("leading-zeros", "same number, different leading zeros")
        return ("text-vs-number", "same numeric value stored in different forms")
    if " ".join(text.split()) == " ".join(cand.split()):
        return ("internal-whitespace", "differs only by repeated internal whitespace")
    return None


def diagnose_unmatched(old, new, key, removed, added, old_groups, new_groups) -> list[Diagnosis]:
    """Classify each unmatched key against near matches on the other side.

    Candidate lookup is indexed by each normalisation the classifier uses,
    so this stays near-linear instead of comparing every unmatched key
    against every key on the other side. Composite keys are diagnosed
    component by component.
    """
    cols = key_columns(key)
    diagnoses: list[Diagnosis] = []
    for side, idents, groups, other_groups in (
        ("old", removed, old_groups, new_groups),
        ("new", added, new_groups, old_groups),
    ):
        other_rows = [rows[0] for rows in other_groups.values()]

        def values(row):
            return tuple(row.get(c) for c in cols)

        def index(fn):
            idx: dict[Any, list[Any]] = defaultdict(list)
            for r in other_rows:
                k = fn(values(r))
                if k is not None:
                    idx[k].append(r)
            return idx

        def decimal_key(vals):
            out = []
            for v in vals:
                d = to_decimal(v)
                out.append(format(d.normalize(), "f") if d is not None else display(v))
            return tuple(out)

        def bool_key(vals):
            return tuple(str(int(v)) if isinstance(v, bool) else display(v) for v in vals)

        transforms = [
            lambda vals: tuple(display(v) for v in vals),
            lambda vals: tuple(_cleaned(display(v)) for v in vals),
            lambda vals: tuple(display(v).strip().casefold() for v in vals),
            lambda vals: tuple(unicodedata.normalize("NFC", display(v)) for v in vals),
            decimal_key,
            bool_key,
            lambda vals: tuple(" ".join(display(v).split()) for v in vals),
        ]
        indexes = [index(fn) for fn in transforms]
        for ident in sorted(idents, key=lambda i: _key_label(groups[i][0], cols)):
            row = groups[ident][0]
            vals = values(row)
            found: Optional[Diagnosis] = None
            seen: set[int] = set()
            for fn, idx in zip(transforms, indexes):
                if found:
                    break
                for candidate_row in idx.get(fn(vals), []):
                    if id(candidate_row) in seen:
                        continue
                    seen.add(id(candidate_row))
                    cand_vals = values(candidate_row)
                    for pos, (v, cv) in enumerate(zip(vals, cand_vals)):
                        if key_identity(v) == key_identity(cv):
                            continue
                        result = _classify(v, cv)
                        if result:
                            reason, detail = result
                            if len(cols) > 1:
                                detail = f"key column {cols[pos]!r}: {detail}"
                            found = Diagnosis(_key_label(row, cols), side, reason,
                                              detail, _key_label(candidate_row, cols))
                            break
                    if found:
                        break
            diagnoses.append(found or Diagnosis(
                _key_label(row, cols), side, "not-present",
                "no similar key exists on the other side; the record is genuinely absent"))
    return diagnoses


def fixed_key_suggestions(comparison: Comparison) -> list[dict[str, str]]:
    """Suggested cleaned key for every unmatched key that has a near match."""
    suggestions = []
    for d in comparison.diagnoses:
        if d.candidate is not None:
            suggestions.append({
                "side": d.side,
                "original_key": d.key,
                "suggested_key": d.candidate,
                "reason": d.reason,
            })
    return suggestions


def diff_rows(comparison: Comparison) -> list[dict[str, str]]:
    """Tabular diff for export: one row per added/removed record or changed cell."""
    out: list[dict[str, str]] = []
    cols = comparison.keys or key_columns(comparison.key)
    for row in comparison.added_rows:
        out.append({"type": "added", "key": _key_label(row, cols), "column": "",
                    "old_value": "", "new_value": _row_text(row)})
    for row in comparison.removed_rows:
        out.append({"type": "removed", "key": _key_label(row, cols), "column": "",
                    "old_value": _row_text(row), "new_value": ""})
    for ch in comparison.changed:
        out.append({"type": "changed", "key": ch.key, "column": ch.column,
                    "old_value": display(ch.old), "new_value": display(ch.new)})
    return out


def _row_text(row: dict[str, Any]) -> str:
    return "; ".join(f"{k}={display(v)}" for k, v in row.items())
