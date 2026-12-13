"""Command line interface."""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

from .core import compare, fixed_key_suggestions, read_table
from .report import render_html, render_markdown, render_text


def _csv_safe(value: str) -> str:
    """Neutralise spreadsheet formula injection in exported keys.

    A key like "=2+5" or "@SUM(A1:A9)" must open as text, not execute.
    """
    if value[:1] in {"=", "+", "-", "@", "\t", "\r"}:
        return "'" + value
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="why-no-match",
        description="Compare two Excel/CSV files and explain exactly why their "
                    "rows, keys and totals do not match. Deterministic: counts, "
                    "sums and set operations only.",
    )
    parser.add_argument("old", help="old / left file (.csv, .tsv, .xlsx)")
    parser.add_argument("new", help="new / right file (.csv, .tsv, .xlsx)")
    parser.add_argument("--key", required=True, help="key column present in both files")
    parser.add_argument("--amount", action="append", default=[],
                        help="numeric column to build a totals bridge for (repeatable)")
    parser.add_argument("--sheet-old", default=None, help="sheet name for the old .xlsx file")
    parser.add_argument("--sheet-new", default=None, help="sheet name for the new .xlsx file")
    parser.add_argument("--report", default=None, help="write a Markdown report to this path")
    parser.add_argument("--html", default=None, help="write an HTML report to this path")
    parser.add_argument("--fixed-keys", default=None,
                        help="write suggested key fixes (CSV) to this path")
    args = parser.parse_args(argv)

    try:
        old = read_table(args.old, sheet=args.sheet_old)
        new = read_table(args.new, sheet=args.sheet_new)
        result = compare(old, new, key=args.key, amount_columns=args.amount)
    except (ValueError, FileNotFoundError, ArithmeticError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(render_text(result, Path(args.old).name, Path(args.new).name), end="")

    if args.report:
        Path(args.report).write_text(
            render_markdown(result, Path(args.old).name, Path(args.new).name), encoding="utf-8")
    if args.html:
        Path(args.html).write_text(
            render_html(result, Path(args.old).name, Path(args.new).name), encoding="utf-8")
    if args.fixed_keys:
        suggestions = fixed_key_suggestions(result)
        with Path(args.fixed_keys).open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=["side", "original_key", "suggested_key", "reason"])
            writer.writeheader()
            writer.writerows({k: _csv_safe(str(v)) for k, v in row.items()} for row in suggestions)

    # Exit 1 when the files do not fully match, so scripts and CI can gate on it.
    clean = not (result.added_keys or result.removed_keys or result.changed
                 or result.duplicate_keys_old or result.duplicate_keys_new)
    return 0 if clean else 1


if __name__ == "__main__":
    raise SystemExit(main())
