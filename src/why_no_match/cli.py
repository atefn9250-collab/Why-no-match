"""Command line interface."""
from __future__ import annotations

import argparse
import csv
import io
import re
import os
import stat
import sys
import tempfile
from decimal import Decimal, InvalidOperation
from pathlib import Path

from . import __version__
from .core import compare, diff_rows, fixed_key_suggestions, read_table
from .report import DEFAULT_LIMIT, render_html, render_markdown, render_text


def _csv_safe(value: str) -> str:
    """Neutralise spreadsheet formula injection in exported cells.

    Leading whitespace/invisible characters do not make a formula safe.
    A plain negative number (-5) is data, not a formula, and stays numeric.
    """
    stripped = value.lstrip(" \t\r\n\x0b\x0c\ufeff\u00a0\u200b")
    if stripped[:1] in {"=", "+", "@", "|"}:
        return "'" + value
    if stripped[:1] == "-" and not re.fullmatch(r"-\d+(\.\d+)?", stripped):
        return "'" + value
    if value[:1] in {"\t", "\r", "\x0b", "\x0c"}:
        return "'" + value
    return value


def _parse_keys(raw_keys: list[str]) -> list[str]:
    """--key accepts comma-separated columns and/or repetition:
    --key branch,invoice, --key branch --key invoice, and mixes of both.
    Empty parts (``--key branch,`` / ``--key ,``) are a clear error."""
    cols: list[str] = []
    for raw in raw_keys:
        for part in raw.split(","):
            part = part.strip()
            if not part:
                raise ValueError(
                    f"empty column name in --key {raw!r}; expected e.g. "
                    f"--key branch,invoice or --key branch --key invoice")
            cols.append(part)
    return cols


def _non_negative_int(raw: str) -> int:
    try:
        value = int(raw)
    except ValueError:
        raise argparse.ArgumentTypeError(f"must be an integer, got {raw!r}")
    if value < 0:
        raise argparse.ArgumentTypeError(
            "must be >= 0 (0 means no limit / show all)")
    return value


def _guard_outputs(inputs: list[str],
                   outputs: list[tuple[str, str | None]]) -> None:
    """Validate every output path before anything is read or printed:
    outputs must not overwrite an input, must not overwrite each other
    (including via symlink/hardlink), and must be writable locations."""
    resolved_inputs = {Path(p).resolve() for p in inputs}
    seen: dict[Path, str] = {}
    for flag, out in outputs:
        if not out:
            continue
        path = Path(out)
        resolved = path.resolve()
        if resolved in resolved_inputs or any(
                path.exists() and Path(inp).exists() and os.path.samefile(path, inp)
                for inp in inputs):
            raise ValueError(
                f"Refusing to overwrite input file {out!r} with {flag}; "
                f"choose a different output path")
        if resolved in seen:
            raise ValueError(
                f"{seen[resolved]} and {flag} point to the same output "
                f"file {out!r}; each output needs its own path so one "
                f"does not silently overwrite the other")
        for other_flag, other in outputs:
            if other and other is not out and Path(other).exists() \
                    and path.exists() and os.path.samefile(path, other):
                raise ValueError(
                    f"{other_flag} and {flag} point to the same output "
                    f"file {out!r}; each output needs its own path so one "
                    f"does not silently overwrite the other")
        seen[resolved] = flag
        if path.exists() and not stat.S_ISREG(path.stat().st_mode):
            raise ValueError(f"{flag} path {out!r} is not a regular file")
        parent = resolved.parent
        if not parent.is_dir():
            raise ValueError(
                f"{flag} path {out!r}: directory {str(parent)!r} does not exist")
        if not os.access(parent, os.W_OK):
            raise ValueError(
                f"{flag} path {out!r}: directory {str(parent)!r} is not writable")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="why-no-match", allow_abbrev=False,
        description="Compare two Excel/CSV files and explain exactly why their "
                    "rows, keys and totals do not match. Deterministic: counts, "
                    "sums and set operations only.",
    )
    parser.add_argument("--version", action="version",
                        version=f"why-no-match {__version__}")
    parser.add_argument("old", help="old / left file (.csv, .tsv, .txt, .xlsx, .xlsm)")
    parser.add_argument("new", help="new / right file (.csv, .tsv, .txt, .xlsx, .xlsm)")
    parser.add_argument("--key", required=True, action="append",
                        help="key column present in both files; for a composite "
                             "key comma-separate (--key branch,invoice) or "
                             "repeat the flag (--key branch --key invoice)")
    parser.add_argument("--amount", action="append", default=[],
                        help="numeric column to build a totals bridge for "
                             "(repeatable; duplicates are de-duplicated)")
    parser.add_argument("--tolerance", default=None,
                        help="numeric differences up to this amount count as equal, "
                             "e.g. --tolerance 0.01")
    parser.add_argument("--encoding", default=None,
                        help="text encoding for both CSV files (default: auto-detect "
                             "UTF-8/UTF-16/UTF-32/cp1252)")
    parser.add_argument("--encoding-old", default=None,
                        help="text encoding for the old file only")
    parser.add_argument("--encoding-new", default=None,
                        help="text encoding for the new file only")
    parser.add_argument("--sheet-old", default=None, help="sheet name for the old .xlsx file")
    parser.add_argument("--sheet-new", default=None, help="sheet name for the new .xlsx file")
    parser.add_argument("--limit", type=_non_negative_int, default=DEFAULT_LIMIT,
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
        keys = _parse_keys(args.key)
        # Output paths are validated up front, before reading inputs or
        # printing the report, so a bad/conflicting path fails cleanly
        # with nothing half-printed and nothing overwritten.
        _guard_outputs([args.old, args.new],
                       [("--report", args.report), ("--html", args.html),
                        ("--diffs", args.diffs),
                        ("--fixed-keys", args.fixed_keys)])
        tolerance = None
        if args.tolerance is not None:
            try:
                tolerance = Decimal(args.tolerance)
            except InvalidOperation:
                raise ValueError(f"--tolerance must be a number, got {args.tolerance!r}")
            if not tolerance.is_finite() or tolerance < 0:
                raise ValueError("--tolerance must be a finite number >= 0")
        old = read_table(args.old, sheet=args.sheet_old,
                         encoding=args.encoding_old or args.encoding)
        new = read_table(args.new, sheet=args.sheet_new,
                         encoding=args.encoding_new or args.encoding)
        result = compare(old, new, key=keys, amount_columns=[a.strip() for a in args.amount],
                         tolerance=tolerance)
        # Render and write every output atomically before printing, so a
        # late write failure never leaves a printed report with partial
        # files, and a stdout encoding failure never loses the reports.
        outputs: list[tuple[str, str, str]] = []  # path, content, encoding
        if args.report:
            outputs.append((args.report, render_markdown(
                result, Path(args.old).name, Path(args.new).name,
                limit=args.limit, summary_only=args.summary), "utf-8"))
        if args.html:
            outputs.append((args.html, render_html(
                result, Path(args.old).name, Path(args.new).name,
                limit=args.limit, summary_only=args.summary), "utf-8"))
        if args.diffs:
            buf = io.StringIO(newline="")
            writer = csv.DictWriter(
                buf, fieldnames=["type", "key", "column", "old_value", "new_value"])
            writer.writeheader()
            writer.writerows({k: _csv_safe(str(v)) for k, v in row.items()}
                             for row in diff_rows(result))
            outputs.append((args.diffs, buf.getvalue(), "utf-8-sig"))
        if args.fixed_keys:
            buf = io.StringIO(newline="")
            writer = csv.DictWriter(
                buf, fieldnames=["side", "original_key", "suggested_key", "reason", "note"])
            writer.writeheader()
            writer.writerows({k: _csv_safe(str(v)) for k, v in row.items()}
                             for row in fixed_key_suggestions(result))
            outputs.append((args.fixed_keys, buf.getvalue(), "utf-8-sig"))
        temps: list[tuple[str, str]] = []
        try:
            for out_path, content, enc in outputs:
                fd, tmp = tempfile.mkstemp(dir=str(Path(out_path).resolve().parent),
                                           prefix=".why-no-match-")
                temps.append((tmp, out_path))
                with os.fdopen(fd, "w", encoding=enc, newline="") as fh:
                    fh.write(content)
            for tmp, out_path in temps:
                os.replace(tmp, out_path)
        except BaseException:
            for tmp, _ in temps:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
            raise
        try:
            print(render_text(result, Path(args.old).name, Path(args.new).name,
                              limit=args.limit, summary_only=args.summary), end="")
        except (UnicodeEncodeError, BrokenPipeError) as exc:
            print(f"error: cannot print report to stdout: {exc}; "
                  f"file outputs were still written", file=sys.stderr)
            return 2
    except (ValueError, OSError, ArithmeticError, csv.Error, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    # Exit 1 when the files do not fully match (including column changes),
    # so scripts and CI can gate on it. Exit 2 is an error, never a diff.
    return 0 if result.is_clean else 1


if __name__ == "__main__":
    raise SystemExit(main())
