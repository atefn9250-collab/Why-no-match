"""Human-readable reports: terminal text, Markdown and HTML.

Reports lead with an executive summary and cap every detail list at ``limit``
entries (default 50; 0 means no cap), stating how many entries were omitted.
A 100k-row comparison must not produce a 12-million-character report; the
full detail belongs in the tabular diff export (``--diffs``).
"""
from __future__ import annotations

import html
from decimal import Decimal
from typing import Optional

from .core import Comparison, display

DEFAULT_LIMIT = 50


def _fmt(value: Optional[Decimal]) -> str:
    if value is None:
        return "-"
    return format(value.normalize(), ",f") if value == value.to_integral() else format(value, ",f")


def _capped(items: list, limit: int) -> tuple[list, int]:
    if limit and len(items) > limit:
        return items[:limit], len(items) - limit
    return items, 0


def _summary_lines(c: Comparison) -> list[str]:
    verdict = "files match" if c.is_clean else "files differ"
    lines = [
        "Summary:",
        f"  {verdict}: {len(c.matched_keys)} matched, {len(c.added_keys)} added, "
        f"{len(c.removed_keys)} removed, {len(c.changed)} changed cells",
    ]
    for b in c.bridges:
        lines.append(f"  '{b.column}' total {_fmt(b.old_total)} -> {_fmt(b.new_total)} "
                     f"(delta {_fmt(b.delta)})")
    if c.columns_added or c.columns_removed:
        lines.append(f"  columns added: {c.columns_added or '-'}; "
                     f"removed: {c.columns_removed or '-'}")
    return lines


def render_text(c: Comparison, old_name: str, new_name: str,
                limit: int = DEFAULT_LIMIT, summary_only: bool = False) -> str:
    lines: list[str] = []
    lines.append(f"Why don't these match?  {old_name}  vs  {new_name}  (key: {c.key})")
    lines.append("=" * 72)
    lines.extend(_summary_lines(c))
    lines.append(f"Rows: {c.old_rows} -> {c.new_rows}")
    lines.append(f"Matched keys: {len(c.matched_keys)}   Added keys: {len(c.added_keys)}   "
                 f"Removed keys: {len(c.removed_keys)}   Changed cells: {len(c.changed)}")
    if c.columns_added:
        lines.append(f"Columns added: {', '.join(c.columns_added)}")
    if c.columns_removed:
        lines.append(f"Columns removed: {', '.join(c.columns_removed)}")
    for label, dups in (("old", c.duplicate_keys_old), ("new", c.duplicate_keys_new)):
        if dups:
            shown, omitted = _capped(sorted(dups.items()), limit)
            text = ", ".join(f"{k} x{v}" for k, v in shown)
            if omitted:
                text += f", and {omitted} more duplicate keys"
            lines.append(f"Duplicate keys in {label} file: {text}")
    for warning in c.warnings:
        lines.append(f"WARNING {warning}")
    if c.tolerance is not None:
        lines.append(f"Numeric tolerance: differences up to {_fmt(c.tolerance)} "
                     f"count as equal")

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

    j = c.join_check
    if j:
        lines.append("")
        lines.append("Join preflight (old JOIN new on key):")
        lines.append(f"  inner join would produce {j.inner_join_rows} rows "
                     f"from {j.left_rows} x {j.right_rows} input rows")
        lines.append(f"  left join would produce {j.left_join_rows} rows; "
                     f"{j.left_unmatched_rows} left rows and {j.right_unmatched_rows} right rows have no match")
        for m in j.measures:
            lines.append(f"  sum of '{m.column}' before join: {_fmt(m.before)}; "
                         f"after inner join: {_fmt(m.after_inner_join)}; "
                         f"net change: {_fmt(m.net_change)}")
            lines.append(f"    of which duplication effect (duplicate keys): {_fmt(m.duplication_effect)}; "
                         f"disappearance effect (unmatched left rows): {_fmt(m.disappearance_effect)}")

    if summary_only:
        return "\n".join(lines) + "\n"

    if c.changed:
        shown, omitted = _capped(c.changed, limit)
        lines.append("")
        lines.append("Changed cells (key, column, old -> new):")
        for ch in shown:
            lines.append(f"  {ch.key}  {ch.column}: {display(ch.old)!r} -> {display(ch.new)!r}")
        if omitted:
            lines.append(f"  ... and {omitted} more changed cells "
                         f"(raise --limit or export --diffs for the full list)")
    for label, keys in (("Added", c.added_keys), ("Removed", c.removed_keys)):
        if keys:
            shown, omitted = _capped(keys, limit)
            text = ", ".join(shown)
            if omitted:
                text += f", and {omitted} more"
            lines.append(f"\n{label} keys: {text}")
    if c.diagnoses:
        shown, omitted = _capped(c.diagnoses, limit)
        lines.append("")
        lines.append("Why unmatched keys did not match:")
        for d in shown:
            cand = f"  (near match on other side: {d.candidate!r})" if d.candidate else ""
            lines.append(f"  [{d.side}] {d.key!r}: {d.reason} — {d.detail}{cand}")
        if omitted:
            lines.append(f"  ... and {omitted} more diagnoses "
                         f"(raise --limit or export --diffs for the full list)")
    return "\n".join(lines) + "\n"


def render_markdown(c: Comparison, old_name: str, new_name: str,
                    limit: int = DEFAULT_LIMIT, summary_only: bool = False) -> str:
    lines = [f"# Why don't these match? {old_name} vs {new_name}", ""]
    lines.append(f"Key: `{c.key}` · Rows: {c.old_rows} -> {c.new_rows} · "
                 f"Matched: {len(c.matched_keys)} · Added: {len(c.added_keys)} · "
                 f"Removed: {len(c.removed_keys)} · Changed cells: {len(c.changed)}")
    lines.append("")
    lines.extend(f"- {line.strip()}" for line in _summary_lines(c)[1:])
    for warning in c.warnings:
        lines.append(f"- **WARNING** {warning}")
    for b in c.bridges:
        lines += ["", f"## Totals bridge for `{b.column}`", "",
                  "| | amount |", "| --- | ---: |",
                  f"| old total | {_fmt(b.old_total)} |",
                  f"| + added rows | {_fmt(b.added_total)} |",
                  f"| - removed rows | {_fmt(b.removed_total)} |",
                  f"| + changed rows | {_fmt(b.changed_delta)} |",
                  f"| = new total | {_fmt(b.new_total)} |", "",
                  f"Delta {_fmt(b.delta)}; bridge "
                  f"{'closes exactly' if b.closes else 'DOES NOT CLOSE'}."]
        if b.non_numeric_old or b.non_numeric_new:
            lines.append(f"**WARNING** non-numeric amount cells ignored: "
                         f"old={b.non_numeric_old}, new={b.non_numeric_new}")
        if b.missing_old or b.missing_new:
            lines.append(f"**WARNING** blank/missing amount cells counted as 0: "
                         f"old={b.missing_old}, new={b.missing_new}")
    if c.join_check and c.join_check.measures:
        lines += ["", "## Join preflight", "",
                  f"Inner join: {c.join_check.inner_join_rows} rows; "
                  f"left join: {c.join_check.left_join_rows} rows.", "",
                  "| measure | before | after inner join | duplication | disappearance |",
                  "| --- | ---: | ---: | ---: | ---: |"]
        for m in c.join_check.measures:
            lines.append(f"| {m.column} | {_fmt(m.before)} | {_fmt(m.after_inner_join)} | "
                         f"{_fmt(m.duplication_effect)} | {_fmt(m.disappearance_effect)} |")
    if not summary_only and c.changed:
        shown, omitted = _capped(c.changed, limit)
        lines += ["", "## Changed cells", "", "| key | column | old | new |",
                  "| --- | --- | --- | --- |"]
        for ch in shown:
            lines.append(f"| {_md(ch.key)} | {_md(ch.column)} | {_md(display(ch.old))} | "
                         f"{_md(display(ch.new))} |")
        if omitted:
            lines.append(f"\n... and {omitted} more changed cells.")
    if not summary_only and c.diagnoses:
        shown, omitted = _capped(c.diagnoses, limit)
        lines += ["", "## Why unmatched keys did not match", "",
                  "| side | key | reason | detail | near match |",
                  "| --- | --- | --- | --- | --- |"]
        for d in shown:
            lines.append(f"| {d.side} | {_md(d.key)} | {d.reason} | {_md(d.detail)} | "
                         f"{_md(d.candidate or '')} |")
        if omitted:
            lines.append(f"\n... and {omitted} more diagnoses.")
    return "\n".join(lines) + "\n"


def _md(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_html(c: Comparison, old_name: str, new_name: str,
                limit: int = DEFAULT_LIMIT, summary_only: bool = False) -> str:
    esc = html.escape
    parts = [f"<h1>Why don't these match?</h1>",
             f"<p>{esc(old_name)} vs {esc(new_name)} · key: {esc(c.key)} · "
             f"rows {c.old_rows} -&gt; {c.new_rows}</p>",
             "<h2>Summary</h2><ul>"]
    parts += [f"<li>{esc(line.strip())}</li>" for line in _summary_lines(c)[1:]]
    parts.append("</ul>")
    for warning in c.warnings:
        parts.append(f"<p><strong>WARNING</strong> {esc(warning)}</p>")
    for b in c.bridges:
        parts.append(f"<h2>Totals bridge for {esc(b.column)}</h2><table>"
                     f"<tr><th></th><th>amount</th></tr>"
                     f"<tr><td>old total</td><td>{_fmt(b.old_total)}</td></tr>"
                     f"<tr><td>+ added rows</td><td>{_fmt(b.added_total)}</td></tr>"
                     f"<tr><td>- removed rows</td><td>{_fmt(b.removed_total)}</td></tr>"
                     f"<tr><td>+ changed rows</td><td>{_fmt(b.changed_delta)}</td></tr>"
                     f"<tr><td>= new total</td><td>{_fmt(b.new_total)}</td></tr></table>"
                     f"<p>Delta {_fmt(b.delta)}; bridge "
                     f"{'closes exactly' if b.closes else 'DOES NOT CLOSE'}.</p>")
    if c.join_check and c.join_check.measures:
        rows = "".join(
            f"<tr><td>{esc(m.column)}</td><td>{_fmt(m.before)}</td>"
            f"<td>{_fmt(m.after_inner_join)}</td><td>{_fmt(m.duplication_effect)}</td>"
            f"<td>{_fmt(m.disappearance_effect)}</td></tr>"
            for m in c.join_check.measures)
        parts.append("<h2>Join preflight</h2><table><tr><th>measure</th><th>before</th>"
                     "<th>after inner join</th><th>duplication</th><th>disappearance</th></tr>"
                     + rows + "</table>")
    if not summary_only and c.changed:
        shown, omitted = _capped(c.changed, limit)
        rows = "".join(f"<tr><td>{esc(ch.key)}</td><td>{esc(ch.column)}</td>"
                       f"<td>{esc(display(ch.old))}</td><td>{esc(display(ch.new))}</td></tr>"
                       for ch in shown)
        parts.append("<h2>Changed cells</h2><table><tr><th>key</th><th>column</th>"
                     "<th>old</th><th>new</th></tr>" + rows + "</table>")
        if omitted:
            parts.append(f"<p>... and {omitted} more changed cells.</p>")
    if not summary_only and c.diagnoses:
        shown, omitted = _capped(c.diagnoses, limit)
        rows = "".join(f"<tr><td>{esc(d.side)}</td><td>{esc(d.key)}</td>"
                       f"<td>{esc(d.reason)}</td><td>{esc(d.detail)}</td>"
                       f"<td>{esc(d.candidate or '')}</td></tr>" for d in shown)
        parts.append("<h2>Why unmatched keys did not match</h2><table><tr><th>side</th>"
                     "<th>key</th><th>reason</th><th>detail</th><th>near match</th></tr>"
                     + rows + "</table>")
        if omitted:
            parts.append(f"<p>... and {omitted} more diagnoses.</p>")
    body = "\n".join(parts)
    return ("<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<title>Why don't these match?</title>"
            "<style>body{font-family:system-ui,sans-serif;margin:2rem;background:#0f172a;color:#e2e8f0}"
            "table{border-collapse:collapse;margin:1rem 0}th,td{border:1px solid #334155;"
            "padding:.4rem .7rem;text-align:left}</style>"
            f"</head><body>{body}</body></html>\n")
