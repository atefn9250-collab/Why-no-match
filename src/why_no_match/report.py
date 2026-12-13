"""Human-readable reports: terminal text, Markdown and HTML."""
from __future__ import annotations

import html
from decimal import Decimal

from .core import Comparison, display


def _fmt(value: Decimal) -> str:
    return format(value.normalize(), ",f") if value == value.to_integral() else format(value, ",f")


def render_text(c: Comparison, old_name: str, new_name: str) -> str:
    lines: list[str] = []
    lines.append(f"Why don't these match?  {old_name}  vs  {new_name}  (key: {c.key})")
    lines.append("=" * 72)
    lines.append(f"Rows: {c.old_rows} -> {c.new_rows}")
    lines.append(f"Matched keys: {len(c.matched_keys)}   Added keys: {len(c.added_keys)}   "
                 f"Removed keys: {len(c.removed_keys)}   Changed cells: {len(c.changed)}")
    if c.columns_added:
        lines.append(f"Columns added: {', '.join(c.columns_added)}")
    if c.columns_removed:
        lines.append(f"Columns removed: {', '.join(c.columns_removed)}")
    if c.duplicate_keys_old:
        lines.append(f"Duplicate keys in old file: {c.duplicate_keys_old}")
    if c.duplicate_keys_new:
        lines.append(f"Duplicate keys in new file: {c.duplicate_keys_new}")

    for b in c.bridges:
        lines.append("")
        lines.append(f"Totals bridge for '{b.column}':")
        lines.append(f"  old total        {_fmt(b.old_total)}")
        lines.append(f"  + added rows     {_fmt(b.added_total)}")
        lines.append(f"  - removed rows   {_fmt(b.removed_total)}")
        lines.append(f"  + changed rows   {_fmt(b.changed_delta)}")
        lines.append(f"  = new total      {_fmt(b.new_total)}   "
                     f"(delta {_fmt(b.delta)}, bridge {'closes exactly' if b.closes else 'DOES NOT CLOSE'})")
        if b.non_numeric_old or b.non_numeric_new:
            lines.append(f"  WARNING non-numeric amount cells ignored: old={b.non_numeric_old}, new={b.non_numeric_new}")
        if b.missing_old or b.missing_new:
            lines.append(f"  WARNING blank/missing amount cells counted as 0: old={b.missing_old}, new={b.missing_new} "
                         f"(totals may be unreliable, e.g. Excel formulas without cached values)")

    if c.changed:
        lines.append("")
        lines.append("Changed cells (key, column, old -> new):")
        for ch in c.changed:
            lines.append(f"  {ch.key}  {ch.column}: {display(ch.old)!r} -> {display(ch.new)!r}")
    if c.added_keys:
        lines.append(f"\nAdded keys: {', '.join(c.added_keys)}")
    if c.removed_keys:
        lines.append(f"Removed keys: {', '.join(c.removed_keys)}")

    if c.diagnoses:
        lines.append("")
        lines.append("Why unmatched keys did not match:")
        for d in c.diagnoses:
            cand = f"  (near match on other side: {d.candidate!r})" if d.candidate else ""
            lines.append(f"  [{d.side}] {d.key!r}: {d.reason} — {d.detail}{cand}")

    j = c.join_check
    if j:
        lines.append("")
        lines.append("Join preflight (old JOIN new on key):")
        lines.append(f"  inner join would produce {j.inner_join_rows} rows "
                     f"from {j.left_rows} x {j.right_rows} input rows")
        lines.append(f"  left join would produce {j.left_join_rows} rows; "
                     f"{j.left_unmatched_rows} left rows and {j.right_unmatched_rows} right rows have no match")
        if j.measure_column and j.measure_before is not None:
            lines.append(f"  sum of '{j.measure_column}' before join: {_fmt(j.measure_before)}; "
                         f"after inner join: {_fmt(j.measure_after_inner_join)}; "
                         f"net change: {_fmt(j.measure_inflation)}")
            lines.append(f"    of which duplication effect (duplicate keys): {_fmt(j.duplication_effect)}; "
                         f"disappearance effect (unmatched left rows): {_fmt(j.disappearance_effect)}")
    return "\n".join(lines) + "\n"


def render_markdown(c: Comparison, old_name: str, new_name: str) -> str:
    text = render_text(c, old_name, new_name)
    return "# Why don't these match?\n\n```text\n" + text + "```\n"


def render_html(c: Comparison, old_name: str, new_name: str) -> str:
    text = html.escape(render_text(c, old_name, new_name))
    return (
        "<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<title>Why don't these match?</title>"
        "<style>body{font-family:system-ui,sans-serif;margin:2rem;background:#0f172a;color:#e2e8f0}"
        "pre{background:#1e293b;padding:1.5rem;border-radius:12px;overflow:auto;line-height:1.55}</style>"
        f"</head><body><h1>Why don't these match?</h1><pre>{text}</pre></body></html>\n"
    )
