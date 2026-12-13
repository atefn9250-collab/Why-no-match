"""Deterministic comparison and diagnosis for two tabular files.

Every number produced here is a count, a sum, or a set operation over the
input files. There is no guessing: a key either matches exactly or it does
not, and when it does not, the reason is classified by exact rules.
"""
from __future__ import annotations

import csv
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterable, Optional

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


@dataclass
class Table:
    path: str
    headers: list[str]
    rows: list[dict[str, Any]]


def read_table(path: str | Path, sheet: Optional[str] = None) -> Table:
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix in {".csv", ".tsv", ".txt"}:
        delimiter = "\t" if suffix == ".tsv" else ","
        # utf-8-sig strips a BOM if present; the BOM is reported by diagnosis
        # only when it appears inside values, not as a file signature.
        with p.open(newline="", encoding="utf-8-sig") as fh:
            sample = fh.read(8192)
            fh.seek(0)
            if suffix == ".csv":
                try:
                    delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
                except csv.Error:
                    delimiter = ","
            reader = csv.DictReader(fh, delimiter=delimiter)
            headers = [h for h in (reader.fieldnames or []) if h is not None]
            rows = [{h: row.get(h) for h in headers} for row in reader]
        return Table(str(p), headers, rows)
    if suffix in {".xlsx", ".xlsm"}:
        from openpyxl import load_workbook

        wb = load_workbook(p, read_only=True, data_only=True)
        ws = wb[sheet] if sheet else wb[wb.sheetnames[0]]
        it = ws.iter_rows(values_only=True)
        try:
            header_row = next(it)
        except StopIteration:
            return Table(str(p), [], [])
        headers = [str(h) if h is not None else f"column_{i+1}" for i, h in enumerate(header_row)]
        rows = []
        for raw in it:
            if all(v is None for v in raw):
                continue
            rows.append({h: raw[i] if i < len(raw) else None for i, h in enumerate(headers)})
        wb.close()
        return Table(str(p), headers, rows)
    raise ValueError(f"Unsupported file type: {suffix} (expected .csv, .tsv or .xlsx)")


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
    if isinstance(value, (int, float, Decimal)):
        return ("num", format(Decimal(str(value)).normalize(), "f"))
    return ("str", str(value))


def display(value: Any) -> str:
    if value is None:
        return ""
    return str(value)


def to_decimal(value: Any) -> Optional[Decimal]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float, Decimal)):
        try:
            result = Decimal(str(value))
        except InvalidOperation:
            return None
        return result if result.is_finite() else None
    text = str(value).strip()
    if text in {"", "-", "—"}:
        return None
    if text.endswith("%"):
        text = text[:-1].strip()
    # Thousands separators: 1,000 / 12,345,678.90
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", text):
        text = text.replace(",", "")
    # European decimal comma: 1,5 / 1.234,56 (a lone comma that is not a
    # thousands separator is a decimal point, never silently dropped:
    # "1,5" must read as 1.5, not 15).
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
    # Infinity/NaN are not amounts; count them as non-numeric instead of
    # crashing or producing a meaningless bridge.
    return result if result.is_finite() else None


def group_rows(table: Table, key: str) -> dict[tuple[str, str], list[dict[str, Any]]]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in table.rows:
        groups[key_identity(row.get(key))].append(row)
    return dict(groups)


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
    side: str  # "old" or "new": the side where the unmatched key appears
    reason: str
    detail: str
    candidate: Optional[str] = None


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
    measure_column: Optional[str] = None
    measure_before: Optional[Decimal] = None
    measure_after_inner_join: Optional[Decimal] = None
    measure_matched_before: Optional[Decimal] = None

    @property
    def measure_inflation(self) -> Optional[Decimal]:
        """Net change; mixes duplication gain with unmatched-row loss."""
        if self.measure_before is None or self.measure_after_inner_join is None:
            return None
        return self.measure_after_inner_join - self.measure_before

    @property
    def duplication_effect(self) -> Optional[Decimal]:
        """Extra measure created purely by duplicate keys on the right."""
        if self.measure_matched_before is None or self.measure_after_inner_join is None:
            return None
        return self.measure_after_inner_join - self.measure_matched_before

    @property
    def disappearance_effect(self) -> Optional[Decimal]:
        """Measure lost because left rows have no match (negative or zero)."""
        if self.measure_before is None or self.measure_matched_before is None:
            return None
        return self.measure_matched_before - self.measure_before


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


def _duplicates(groups: dict[tuple[str, str], list[dict[str, Any]]], key: str) -> dict[str, int]:
    dup = [(ident, rows) for ident, rows in groups.items() if len(rows) > 1]
    labels = [display(rows[0].get(key)) for _, rows in dup]
    out: dict[str, int] = {}
    for (ident, rows), label in zip(dup, labels):
        # 123 (number) and "123" (text) display identically; disambiguate
        # instead of silently overwriting one duplicate group with the other.
        if labels.count(label) > 1:
            kind = {"num": "number", "str": "text", "bool": "boolean", "null": "null"}.get(ident[0], ident[0])
            label = f"{label} ({kind})"
        out[label] = len(rows)
    return out


def compare(old: Table, new: Table, key: str, amount_columns: Iterable[str] = ()) -> Comparison:
    if key not in old.headers:
        raise ValueError(f"Key column {key!r} not found in {old.path} (columns: {old.headers})")
    if key not in new.headers:
        raise ValueError(f"Key column {key!r} not found in {new.path} (columns: {new.headers})")
    for col in amount_columns:
        if col not in old.headers or col not in new.headers:
            raise ValueError(
                f"Amount column {col!r} must exist in both files "
                f"(old columns: {old.headers}, new columns: {new.headers})")

    old_groups = group_rows(old, key)
    new_groups = group_rows(new, key)
    old_keys, new_keys = set(old_groups), set(new_groups)
    matched = old_keys & new_keys
    added = new_keys - old_keys
    removed = old_keys - new_keys

    def key_text(ident: tuple[str, str], groups) -> str:
        return display(groups[ident][0].get(key))

    common_columns = [c for c in old.headers if c in new.headers and c != key]
    changed: list[CellChange] = []
    for ident in sorted(matched, key=lambda i: key_text(i, old_groups)):
        old_rows, new_rows = old_groups[ident], new_groups[ident]
        # Cell-by-cell comparison is only unambiguous for unique keys.
        if len(old_rows) != 1 or len(new_rows) != 1:
            continue
        for col in common_columns:
            ov, nv = old_rows[0].get(col), new_rows[0].get(col)
            if not _cells_equal(ov, nv):
                changed.append(CellChange(key_text(ident, old_groups), col, ov, nv))

    bridges = [_bridge(old, new, key, col, old_groups, new_groups, matched, added, removed)
               for col in amount_columns]

    diagnoses = diagnose_unmatched(old, new, key, removed, added, old_groups, new_groups)
    join = join_check(old, new, key, next(iter(amount_columns), None))

    return Comparison(
        key=key,
        old_rows=len(old.rows),
        new_rows=len(new.rows),
        matched_keys=sorted(key_text(i, old_groups) for i in matched),
        added_keys=sorted(key_text(i, new_groups) for i in added),
        removed_keys=sorted(key_text(i, old_groups) for i in removed),
        changed=changed,
        columns_added=[c for c in new.headers if c not in old.headers],
        columns_removed=[c for c in old.headers if c not in new.headers],
        duplicate_keys_old=_duplicates(old_groups, key),
        duplicate_keys_new=_duplicates(new_groups, key),
        bridges=bridges,
        diagnoses=diagnoses,
        join_check=join,
    )


def _cells_equal(a: Any, b: Any) -> bool:
    da, db = to_decimal(a), to_decimal(b)
    if da is not None and db is not None and not isinstance(a, str) or (
        da is not None and db is not None and isinstance(a, str) and isinstance(b, str)
    ):
        # Numeric cells compare by value; text cells compare exactly below
        # unless both parse as numbers and at least one side is typed numeric.
        if not (isinstance(a, str) and isinstance(b, str)):
            return da == db
    return display(a) == display(b)


def _sum_column(rows: list[dict[str, Any]], column: str) -> tuple[Decimal, int, int]:
    """(total, non-numeric count, missing/blank count).

    Blank cells contribute 0 to the total but are counted separately so the
    report can warn: an Excel formula without a cached value reads as blank,
    and silently treating it as zero makes the bridge look exact when the
    underlying total is unknown.
    """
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


def _bridge(old, new, key, column, old_groups, new_groups, matched, added, removed) -> Bridge:
    old_total, bad_old, miss_old = _sum_column(old.rows, column)
    new_total, bad_new, miss_new = _sum_column(new.rows, column)
    added_total = sum((_sum_column(new_groups[i], column)[0] for i in added), Decimal(0))
    removed_total = sum((_sum_column(old_groups[i], column)[0] for i in removed), Decimal(0))
    changed_delta = Decimal(0)
    for ident in matched:
        changed_delta += _sum_column(new_groups[ident], column)[0] - _sum_column(old_groups[ident], column)[0]
    return Bridge(column, old_total, new_total, added_total, removed_total, changed_delta, bad_old, bad_new, miss_old, miss_new)


def join_check(left: Table, right: Table, key: str, measure_column: Optional[str] = None) -> JoinCheck:
    left_groups = group_rows(left, key)
    right_groups = group_rows(right, key)
    matched = set(left_groups) & set(right_groups)
    inner_rows = sum(len(left_groups[i]) * len(right_groups[i]) for i in matched)
    left_unmatched = sum(len(rows) for ident, rows in left_groups.items() if ident not in matched)
    right_unmatched = sum(len(rows) for ident, rows in right_groups.items() if ident not in matched)

    measure_before = measure_after = measure_matched_before = None
    if measure_column and measure_column in left.headers:
        measure_before, _, _ = _sum_column(left.rows, measure_column)
        measure_after = Decimal(0)
        measure_matched_before = Decimal(0)
        for ident in matched:
            left_sum, _, _ = _sum_column(left_groups[ident], measure_column)
            measure_matched_before += left_sum
            measure_after += left_sum * len(right_groups[ident])

    return JoinCheck(
        left_rows=len(left.rows),
        right_rows=len(right.rows),
        inner_join_rows=inner_rows,
        left_join_rows=inner_rows + left_unmatched,
        matched_keys=len(matched),
        left_unmatched_rows=left_unmatched,
        right_unmatched_rows=right_unmatched,
        duplicate_keys_left=_duplicates(left_groups, key),
        duplicate_keys_right=_duplicates(right_groups, key),
        measure_column=measure_column,
        measure_before=measure_before,
        measure_after_inner_join=measure_after,
        measure_matched_before=measure_matched_before,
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
    if text == cand:
        # Same visible text but different identity: type difference.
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
    against every key on the other side.
    """
    diagnoses: list[Diagnosis] = []
    for side, idents, groups, other_groups in (
        ("old", removed, old_groups, new_groups),
        ("new", added, new_groups, old_groups),
    ):
        other_values = [rows[0].get(key) for rows in other_groups.values()]

        def index(fn):
            idx: dict[Any, list[Any]] = defaultdict(list)
            for v in other_values:
                k = fn(v)
                if k is not None:
                    idx[k].append(v)
            return idx

        def decimal_key(v):
            d = to_decimal(v)
            return format(d.normalize(), "f") if d is not None else None

        indexes = [
            index(lambda v: display(v)),
            index(lambda v: _cleaned(display(v))),
            index(lambda v: display(v).strip().casefold()),
            index(lambda v: unicodedata.normalize("NFC", display(v))),
            index(decimal_key),
            index(lambda v: " ".join(display(v).split())),
        ]
        probes = [
            lambda v: display(v),
            lambda v: _cleaned(display(v)),
            lambda v: display(v).strip().casefold(),
            lambda v: unicodedata.normalize("NFC", display(v)),
            decimal_key,
            lambda v: " ".join(display(v).split()),
        ]
        for ident in sorted(idents, key=lambda i: display(groups[i][0].get(key))):
            value = groups[ident][0].get(key)
            found: Optional[Diagnosis] = None
            seen: set[int] = set()
            for idx, probe in zip(indexes, probes):
                if found:
                    break
                for candidate in idx.get(probe(value), []):
                    if id(candidate) in seen:
                        continue
                    seen.add(id(candidate))
                    result = _classify(value, candidate)
                    if result:
                        reason, detail = result
                        found = Diagnosis(display(value), side, reason, detail, display(candidate))
                        break
            diagnoses.append(found or Diagnosis(
                display(value), side, "not-present",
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
