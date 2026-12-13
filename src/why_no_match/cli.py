"""Command line interface."""
from __future__ import annotations

import argparse
import csv
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .core import compare, diff_rows, fixed_key_suggestions, read_table
from .report import DEFAULT_LIMIT, render_html, render_markdown, render_text


def _csv_safe(value: str) -> str:
    """Neutralise spreadsheet formula injection in exported cells.

    A cell like "=2+5", " =2+5", "@SUM(A1:A9)" or "|calc" must open as text,
    not execute. Leading whitespace does not make a formula safe.
    """
    stripped = value.lstrip(" \t\r\n")
    if stripped[:1] in {"=", "+", "-", "@", "|"} or value[:1] in {"\t", "\r"}:
        return "'" + value
    return value


def _guard_outputs(inputs: list[str], outputs: list[str | None]) -> None:
    resolved_inputs = {Path(p).resolve() for p in inputs}
    for out in outputs:
        if out and Path(out).resolve() in resolved_inputs:
            raise ValueError(
                f"Refusing to overwrite input file {out!r} with a report; "
                f"choose a different output path")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="why-no-match",
        description="Compare two Excel/CSV files and explain exactly why their "
                    "rows, keys and totals do not match. Deterministic: counts, "
                    "sums and set operations only.",
    )
    parser.add_argument("old", help="old / left file (.csv, .tsv, .xlsx)")
    parser.add_argument("new", help="new / right file (.csv, .tsv, .xlsx)")
    parser.add_argument("--key", required=True, action="append",
                        help="key column present in both files; repeat for a "
                             "composite key, or comma-separate: --key branch,invoice")
    parser.add_argument("--amount", action="append", default=[],
                        help="numeric column to build a totals bridge for (repeatable)")
    parser.add_argument("--tolerance", default=None,
                        help="numeric differences up to this amount count as equal, "
                             "e.g. --tolerance 0.01")
    parser.add_argument("--encoding", default=None,
                        help="text encoding for CSV files (default: auto-detect "
                             "UTF-8/UTF-16/cp1252)")
    parser.add_argument("--sheet-old", default=None, help="sheet name for the old .xlsx file")
    parser.add_argument("--sheet-new", default=None, help="sheet name for the new .xlsx file")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT,
                        help=f"max detail entries per report section "
                             f"(default {DEFAULT_LIMIT}, 0 = all)")
    parser.add_argument("--summary", action="store_true",
                        help="print only the summary, bridges and join preflight")
    parser.add_argument("--report", default=None, help="write a Markdown report to this path")
    parser.add_argument("--html", default=None, help="write an HTML report to this path")
    parser.add_argument("--diffs", default=None,
                        help="write the full tabular diff (added/removed/changed) "
                             "as CSV to this path")
    parser.add_argument("--fixed-keys", default=None,
                        help="write suggested key fixes (CSV) to this path")
    args = parser.parse_args(argv)

    try:
        _guard_outputs([args.old, args.new],
                       [args.report, args.html, args.diffs, args.fixed_keys])
        tolerance = None
        if args.tolerance is not None:
            try:
                tolerance = Decimal(args.tolerance)
            except InvalidOperation:
                raise ValueError(f"--tolerance must be a number, got {args.tolerance!r}")
            if tolerance < 0 or not tolerance.is_finite():
                raise ValueError("--tolerance must be a finite number >= 0")
        old = read_table(args.old, sheet=args.sheet_old, encoding=args.encoding)
        new = read_table(args.new, sheet=args.sheet_new, encoding=args.encoding)
        result = compare(old, new, key=args.key, amount_columns=args.amount,
                         tolerance=tolerance)
        print(render_text(result, Path(args.old).name, Path(args.new).name,
                          limit=args.limit, summary_only=args.summary), end="")
        if args.report:
            Path(args.report).write_text(
                render_markdown(result, Path(args.old).name, Path(args.new).name,
                                limit=args.limit, summary_only=args.summary),
                encoding="utf-8")
        if args.html:
            Path(args.html).write_text(
                render_html(result, Path(args.old).name, Path(args.new).name,
                            limit=args.limit, summary_only=args.summary),
                encoding="utf-8")
        if args.diffs:
            with Path(args.diffs).open("w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(
                    fh, fieldnames=["type", "key", "column", "old_value", "new_value"])
                writer.writeheader()
                writer.writerows({k: _csv_safe(str(v)) for k, v in row.items()}
                                 for row in diff_rows(result))
        if args.fixed_keys:
            suggestions = fixed_key_suggestions(result)
            with Path(args.fixed_keys).open("w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(
                    fh, fieldnames=["side", "original_key", "suggested_key", "reason"])
                writer.writeheader()
                writer.writerows({k: _csv_safe(str(v)) for k, v in row.items()}
                                 for row in suggestions)
    except (ValueError, OSError, ArithmeticError, csv.Error, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    # Exit 1 when the files do not fully match (including column changes),
    # so scripts and CI can gate on it. Exit 2 is an error, never a diff.
    return 0 if result.is_clean else 1


if __name__ == "__main__":
    raise SystemExit(main())
