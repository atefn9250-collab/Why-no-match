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
    """Exact display: every figure can be checked by hand.

    Only absurd magnitudes (exact text over 72 characters) fall back to
    scientific notation, marked with ≈ and the exact digit count so the
    rounding is never silent.
    """
    if value is None:
        return "-"
    if value == 0:
        return "0"
    text = format(value, ",f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if len(text) <= 72:
        return text
    digits = len(value.as_tuple().digits)
    return f"≈{format(value, '.12e')} (rounded; exact value has {digits} digits)"


_CONTROL = {chr(c) for c in range(0x20)} - {"\n", "\t"}
_BIDI = {"\u202a", "\u202b", "\u202c", "\u202d", "\u202e",
         "\u2066", "\u2067", "\u2068", "\u2069", "\u200e", "\u200f"}


def _safe(text: str, limit: int = 200) -> str:
    """Neutralise terminal/bidi control characters and cap cell length so
    one huge or hostile cell cannot explode or spoof a report."""
    out = []
    for ch in text:
        if ch in _CONTROL or ch in _BIDI or ch == "\x7f":
            out.append(f"\\u{ord(ch):04x}")
        else:
            out.append(ch)
    text = "".join(out)
    if len(text) > limit:
        text = text[:limit] + f"…[{len(text) - limit} more chars]"
    return text


def _group_values(values: tuple) -> str:
    shown = [_safe(v, 60) for v in values[:10]]
    text = "[" + ", ".join(repr(v) for v in shown)
    if len(values) > 10:
        text += f", and {len(values) - 10} more"
    return text + "]"


def _capped(items: list, limit: int) -> tuple[list, int]:
    if limit < 0:
        raise ValueError("limit must be >= 0 (0 means no cap)")
    if limit and len(items) > limit:
        return items[:limit], len(items) - limit
    return items, 0


def _summary_lines(c: Comparison) -> list[str]:
    if c.is_clean and c.tolerance is not None:
        # A tolerance verdict is never an unqualified match: per-cell
        # differences up to the tolerance were counted as equal.
        verdict = f"files match within tolerance {_fmt(c.tolerance)}"
    elif c.is_clean:
        verdict = "files match"
    else:
        verdict = "files differ"
    lines = [
        "Summary:",
        f"  {verdict}: {len(c.matched_keys)} matched, {len(c.added_keys)} added, "
        f"{len(c.removed_keys)} removed, {len(c.changed)} changed cells",
    ]
    if c.duplicate_group_changes:
        lines.append(
            f"  {len(c.duplicate_group_changes)} duplicate-key group "
            f"change(s): values inside duplicated keys differ "
            f"(reported as group multisets, not single rows)")
    for b in c.bridges:
        mixed = (f"  WARNING mixed currencies ({', '.join(b.currencies)}): "
                 f"totals are not one unit" if b.mixed_currency else "")
        lines.append(f"  '{b.column}' total {_fmt(b.old_total)} -> {_fmt(b.new_total)} "
                     f"(delta {_fmt(b.delta)}){mixed}")
        # Coinciding totals must not read as agreement when few keys
        # actually matched: the same rows under different keys (or a
        # missing row cancelling an extra one) also give delta 0.
        matched = len(c.matched_keys)
        larger_side = max(matched + len(c.removed_keys),
                          matched + len(c.added_keys))
        if (b.delta == 0 and (c.added_keys or c.removed_keys)
                and larger_side and matched * 2 < larger_side):
            matched_text = ("no keys matched" if matched == 0 else
                            f"only {matched} of {larger_side} keys matched")
            lines.append(
                f"  WARNING totals coincide for '{b.column}' (delta 0), but "
                f"{matched_text}; the agreement is arithmetic, not evidence "
                f"the files match")
    if c.columns_added or c.columns_removed:
        def cap(cols):
            shown = ", ".join(_safe(x, 60) for x in cols[:10])
            return shown + (f", and {len(cols) - 10} more" if len(cols) > 10 else "") or "-"
        lines.append(f"  columns added: {cap(c.columns_added)}; "
                     f"removed: {cap(c.columns_removed)}")
    return lines


def render_text(c: Comparison, old_name: str, new_name: str,
                limit: int = DEFAULT_LIMIT, summary_only: bool = False) -> str:
    lines: list[str] = []
    lines.append(f"Why don't these match?  {_safe(old_name)}  vs  {_safe(new_name)}  (key: {_safe(c.key)})")
    lines.append("=" * 72)
    lines.extend(_summary_lines(c))
    lines.append(f"Rows: {c.old_rows} -> {c.new_rows}")
    lines.append(f"Matched keys: {len(c.matched_keys)}   Added keys: {len(c.added_keys)}   "
                 f"Removed keys: {len(c.removed_keys)}   Changed cells: {len(c.changed)}")
    if c.columns_added:
        lines.append(f"Columns added: {', '.join(_safe(x, 60) for x in c.columns_added[:20])}")
    if c.columns_removed:
        lines.append(f"Columns removed: {', '.join(_safe(x, 60) for x in c.columns_removed[:20])}")
    for label, dups in (("old", c.duplicate_keys_old), ("new", c.duplicate_keys_new)):
        if dups:
            shown, omitted = _capped(sorted(dups.items()), limit)
            text = ", ".join(f"{_safe(k)} x{v}" for k, v in shown)
            if omitted:
                text += f", and {omitted} more duplicate keys"
            lines.append(f"Duplicate keys in {label} file: {text}")
    for warning in c.warnings:
        lines.append(f"WARNING {_safe(warning, 500)}")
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
        if b.duplicate_delta != 0:
            lines.append(f"  + duplicate-key groups {_fmt(b.duplicate_delta)}"
                         f"  (matched keys with duplicate rows; not attributed to single cells)")
        lines.append(f"  = new total      {_fmt(b.new_total)}   "
                     f"(delta {_fmt(b.delta)}, bridge {'closes exactly' if b.closes else 'DOES NOT CLOSE'})")
        if b.non_numeric_old or b.non_numeric_new:
            lines.append(f"  WARNING non-numeric amount cells ignored: old={b.non_numeric_old}, new={b.non_numeric_new}")
        if b.missing_old or b.missing_new:
            lines.append(f"  WARNING blank/missing amount cells counted as 0: old={b.missing_old}, new={b.missing_new} "
                         f"(totals may be unreliable, e.g. Excel formulas without cached values)")
        if b.mixed_currency:
            lines.append(f"  WARNING mixed currencies in '{b.column}': "
                         f"{', '.join(b.currencies)}; these totals add different "
                         f"currencies as if they were one unit")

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
            lines.append(f"  {_safe(ch.key)}  {_safe(ch.column)}: {_safe(display(ch.old))!r} -> {_safe(display(ch.new))!r}")
        if omitted:
            lines.append(f"  ... and {omitted} more changed cells "
                         f"(raise --limit or export --diffs for the full list)")
    if c.duplicate_group_changes:
        shown, omitted = _capped(c.duplicate_group_changes, limit)
        lines.append("")
        lines.append("Duplicate-key group changes (key, column, old values -> new values; "
                     "rows inside a group are not paired):")
        for change in shown:
            lines.append(f"  {_safe(change.key)}  {_safe(change.column)}: "
                         f"{_group_values(change.old_values)} -> "
                         f"{_group_values(change.new_values)}")
        if omitted:
            lines.append(f"  ... and {omitted} more duplicate-key group changes "
                         f"(raise --limit or export --diffs for the full list)")
    for label, keys in (("Added", c.added_keys), ("Removed", c.removed_keys)):
        if keys:
            shown, omitted = _capped(keys, limit)
            text = ", ".join(_safe(k) for k in shown)
            if omitted:
                text += f", and {omitted} more"
            lines.append(f"\n{label} keys: {text}")
    if c.diagnoses:
        shown, omitted = _capped(c.diagnoses, limit)
        lines.append("")
        lines.append("Why unmatched keys did not match:")
        for d in shown:
            cand = f"  (near match on other side: {_safe(d.candidate)!r})" if d.candidate else ""
            lines.append(f"  [{d.side}] {_safe(d.key)!r}: {d.reason} — {_safe(d.detail, 500)}{cand}")
        if omitted:
            lines.append(f"  ... and {omitted} more diagnoses "
                         f"(raise --limit for the full list)")
    return "\n".join(lines) + "\n"


def render_markdown(c: Comparison, old_name: str, new_name: str,
                    limit: int = DEFAULT_LIMIT, summary_only: bool = False) -> str:
    lines = [f"# Why don't these match? {_md(old_name)} vs {_md(new_name)}", ""]
    lines.append(f"Key: {_md(c.key)} · Rows: {c.old_rows} -> {c.new_rows} · "
                 f"Matched: {len(c.matched_keys)} · Added: {len(c.added_keys)} · "
                 f"Removed: {len(c.removed_keys)} · Changed cells: {len(c.changed)}")
    lines.append("")
    lines.extend(f"- {_md(line.strip())}" for line in _summary_lines(c)[1:])
    for warning in c.warnings:
        lines.append(f"- **WARNING** {_md(warning)}")
    for b in c.bridges:
        lines += ["", f"## Totals bridge for {_md(b.column)}", "",
                  "| | amount |", "| --- | ---: |",
                  f"| old total | {_fmt(b.old_total)} |",
                  f"| + added rows | {_fmt(b.added_total)} |",
                  f"| - removed rows | {_fmt(b.removed_total)} |",
                  f"| + changed rows | {_fmt(b.changed_delta)} |",
                  f"| + duplicate-key groups | {_fmt(b.duplicate_delta)} |",
                  f"| = new total | {_fmt(b.new_total)} |", "",
                  f"Delta {_fmt(b.delta)}; bridge "
                  f"{'closes exactly' if b.closes else 'DOES NOT CLOSE'}."]
        if b.non_numeric_old or b.non_numeric_new:
            lines.append(f"**WARNING** non-numeric amount cells ignored: "
                         f"old={b.non_numeric_old}, new={b.non_numeric_new}")
        if b.missing_old or b.missing_new:
            lines.append(f"**WARNING** blank/missing amount cells counted as 0: "
                         f"old={b.missing_old}, new={b.missing_new}")
        if b.mixed_currency:
            lines.append(f"**WARNING** mixed currencies in {_md(b.column)}: "
                         f"{', '.join(b.currencies)}; these totals add different "
                         f"currencies as if they were one unit")
    if c.tolerance is not None:
        lines.append(f"- Numeric tolerance: {_fmt(c.tolerance)}")
    for label, dups in (("old", c.duplicate_keys_old), ("new", c.duplicate_keys_new)):
        if dups:
            shown, omitted = _capped(sorted(dups.items()), limit)
            lines += ["", f"## Duplicate keys in {label} file", ""]
            lines += [f"- {_md(k)} x{v}" for k, v in shown]
            if omitted:
                lines.append(f"- ... and {omitted} more")
    if not summary_only:
        for label, keys in (("Added", c.added_keys), ("Removed", c.removed_keys)):
            if keys:
                shown, omitted = _capped(keys, limit)
                lines += ["", f"## {label} keys", "",
                          ", ".join(_md(k) for k in shown)
                          + (f", and {omitted} more" if omitted else "")]
    if c.join_check:
        lines += ["", "## Join preflight", "",
                  f"Inner join: {c.join_check.inner_join_rows} rows; "
                  f"left join: {c.join_check.left_join_rows} rows; "
                  f"left unmatched: {c.join_check.left_unmatched_rows}; "
                  f"right unmatched: {c.join_check.right_unmatched_rows}."]
    if c.join_check and c.join_check.measures:
        lines += ["",
                  "| measure | before | after inner join | duplication | disappearance |",
                  "| --- | ---: | ---: | ---: | ---: |"]
        for m in c.join_check.measures:
            lines.append(f"| {_md(m.column)} | {_fmt(m.before)} | {_fmt(m.after_inner_join)} | "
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
    if not summary_only and c.duplicate_group_changes:
        shown, omitted = _capped(c.duplicate_group_changes, limit)
        lines += ["", "## Duplicate-key group changes", "",
                  "Values inside duplicated keys, as sorted multisets; "
                  "rows inside a group are not paired.", "",
                  "| key | column | old values | new values |",
                  "| --- | --- | --- | --- |"]
        for change in shown:
            lines.append(f"| {_md(change.key)} | {_md(change.column)} | "
                         f"{_md(_group_values(change.old_values))} | "
                         f"{_md(_group_values(change.new_values))} |")
        if omitted:
            lines.append(f"\n... and {omitted} more duplicate-key group changes.")
    if not summary_only and c.diagnoses:
        shown, omitted = _capped(c.diagnoses, limit)
        lines += ["", "## Why unmatched keys did not match", "",
                  "| side | key | reason | detail | near match |",
                  "| --- | --- | --- | --- | --- |"]
        for d in shown:
            lines.append(f"| {_md(d.side)} | {_md(d.key)} | {_md(d.reason)} | {_md(d.detail)} | "
                         f"{_md(d.candidate or '')} |")
        if omitted:
            lines.append(f"\n... and {omitted} more diagnoses.")
    return "\n".join(lines) + "\n"


def _md(text: str) -> str:
    """Escape user data for Markdown: raw HTML must never pass through
    (many Markdown viewers render embedded HTML), and pipes/newlines must
    not break tables."""
    text = _safe(text, 500)
    escaped = (text.replace("\\", "\\\\")
               .replace("|", "\\|").replace("[", "\\[").replace("]", "\\]")
               .replace("`", "\\`").replace("*", "\\*").replace("_", "\\_")
               .replace("\r\n", " ").replace("\r", " ").replace("\n", " "))
    return html.escape(escaped, quote=False)


def render_html(c: Comparison, old_name: str, new_name: str,
                limit: int = DEFAULT_LIMIT, summary_only: bool = False) -> str:
    esc = html.escape
    parts = [f"<h1>Why don't these match?</h1>",
             f"<p>{esc(old_name)} vs {esc(new_name)} · key: {esc(c.key)} · "
             f"rows {c.old_rows} -&gt; {c.new_rows}</p>",
             "<h2>Summary</h2><ul>"]
    parts += [f"<li>{esc(_safe(line.strip(), 500))}</li>" for line in _summary_lines(c)[1:]]
    parts.append("</ul>")
    for warning in c.warnings:
        parts.append(f"<p><strong>WARNING</strong> {esc(_safe(warning, 500))}</p>")
    for b in c.bridges:
        parts.append(f"<h2>Totals bridge for {esc(b.column)}</h2><table>"
                     f"<tr><th></th><th>amount</th></tr>"
                     f"<tr><td>old total</td><td>{_fmt(b.old_total)}</td></tr>"
                     f"<tr><td>+ added rows</td><td>{_fmt(b.added_total)}</td></tr>"
                     f"<tr><td>- removed rows</td><td>{_fmt(b.removed_total)}</td></tr>"
                     f"<tr><td>+ changed rows</td><td>{_fmt(b.changed_delta)}</td></tr>"
                     f"<tr><td>+ duplicate-key groups</td><td>{_fmt(b.duplicate_delta)}</td></tr>"
                     f"<tr><td>= new total</td><td>{_fmt(b.new_total)}</td></tr></table>"
                     f"<p>Delta {_fmt(b.delta)}; bridge "
                     f"{'closes exactly' if b.closes else 'DOES NOT CLOSE'}.</p>")
        if b.non_numeric_old or b.non_numeric_new:
            parts.append(f"<p><strong>WARNING</strong> non-numeric amount cells ignored: "
                         f"old={b.non_numeric_old}, new={b.non_numeric_new}</p>")
        if b.missing_old or b.missing_new:
            parts.append(f"<p><strong>WARNING</strong> blank/missing amount cells counted as 0: "
                         f"old={b.missing_old}, new={b.missing_new}</p>")
        if b.mixed_currency:
            parts.append(f"<p><strong>WARNING</strong> mixed currencies in "
                         f"{esc(b.column)}: {esc(', '.join(b.currencies))}; "
                         f"these totals add different currencies as if they "
                         f"were one unit</p>")
    if c.tolerance is not None:
        parts.append(f"<p>Numeric tolerance: {_fmt(c.tolerance)}</p>")
    for label, dups in (("old", c.duplicate_keys_old), ("new", c.duplicate_keys_new)):
        if dups:
            shown, omitted = _capped(sorted(dups.items()), limit)
            items = "".join(f"<li>{esc(_safe(k))} x{v}</li>" for k, v in shown)
            parts.append(f"<h2>Duplicate keys in {label} file</h2><ul>{items}</ul>"
                         + (f"<p>... and {omitted} more</p>" if omitted else ""))
    if not summary_only:
        for label, keys in (("Added", c.added_keys), ("Removed", c.removed_keys)):
            if keys:
                shown, omitted = _capped(keys, limit)
                parts.append(f"<h2>{label} keys</h2><p>"
                             + ", ".join(esc(_safe(k)) for k in shown)
                             + (f", and {omitted} more" if omitted else "") + "</p>")
    if c.join_check:
        parts.append(f"<h2>Join preflight</h2><p>Inner join: {c.join_check.inner_join_rows} rows; "
                     f"left join: {c.join_check.left_join_rows} rows; "
                     f"left unmatched: {c.join_check.left_unmatched_rows}; "
                     f"right unmatched: {c.join_check.right_unmatched_rows}.</p>")
    if c.join_check and c.join_check.measures:
        rows = "".join(
            f"<tr><td>{esc(m.column)}</td><td>{_fmt(m.before)}</td>"
            f"<td>{_fmt(m.after_inner_join)}</td><td>{_fmt(m.duplication_effect)}</td>"
            f"<td>{_fmt(m.disappearance_effect)}</td></tr>"
            for m in c.join_check.measures)
        parts.append("<table><tr><th>measure</th><th>before</th>"
                     "<th>after inner join</th><th>duplication</th><th>disappearance</th></tr>"
                     + rows + "</table>")
    if not summary_only and c.changed:
        shown, omitted = _capped(c.changed, limit)
        rows = "".join(f"<tr><td>{esc(ch.key)}</td><td>{esc(ch.column)}</td>"
                       f"<td>{esc(_safe(display(ch.old)))}</td><td>{esc(_safe(display(ch.new)))}</td></tr>"
                       for ch in shown)
        parts.append("<h2>Changed cells</h2><table><tr><th>key</th><th>column</th>"
                     "<th>old</th><th>new</th></tr>" + rows + "</table>")
        if omitted:
            parts.append(f"<p>... and {omitted} more changed cells.</p>")
    if not summary_only and c.duplicate_group_changes:
        shown, omitted = _capped(c.duplicate_group_changes, limit)
        rows = "".join(
            f"<tr><td>{esc(change.key)}</td><td>{esc(change.column)}</td>"
            f"<td>{esc(_group_values(change.old_values))}</td>"
            f"<td>{esc(_group_values(change.new_values))}</td></tr>"
            for change in shown)
        parts.append("<h2>Duplicate-key group changes</h2>"
                     "<p>Values inside duplicated keys, as sorted multisets; "
                     "rows inside a group are not paired.</p>"
                     "<table><tr><th>key</th><th>column</th>"
                     "<th>old values</th><th>new values</th></tr>"
                     + rows + "</table>")
        if omitted:
            parts.append(f"<p>... and {omitted} more duplicate-key group changes.</p>")
    if not summary_only and c.diagnoses:
        shown, omitted = _capped(c.diagnoses, limit)
        rows = "".join(f"<tr><td>{esc(d.side)}</td><td>{esc(_safe(d.key))}</td>"
                       f"<td>{esc(d.reason)}</td><td>{esc(_safe(d.detail, 500))}</td>"
                       f"<td>{esc(_safe(d.candidate or ''))}</td></tr>" for d in shown)
        parts.append("<h2>Why unmatched keys did not match</h2><table><tr><th>side</th>"
                     "<th>key</th><th>reason</th><th>detail</th><th>near match</th></tr>"
                     + rows + "</table>")
        if omitted:
            parts.append(f"<p>... and {omitted} more diagnoses.</p>")
    body = "\n".join(parts)
    rtl = any("\u0590" <= ch <= "\u08ff" for ch in body)
    lang, direction = ("ar", "rtl") if rtl else ("en", "ltr")
    return (f"<!DOCTYPE html>\n<html lang=\"{lang}\" dir=\"{direction}\"><head><meta charset=\"utf-8\">"
            "<title>Why don't these match?</title>"
            "<style>body{font-family:system-ui,sans-serif;margin:2rem;background:#0f172a;color:#e2e8f0}"
            "table{border-collapse:collapse;margin:1rem 0}th,td{border:1px solid #334155;"
            "padding:.4rem .7rem;text-align:left}</style>"
            f"</head><body>{body}</body></html>\n")
