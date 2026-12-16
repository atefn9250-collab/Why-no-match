<p align="center">
  <img src="assets/banner.svg" alt="why-no-match — exact reconciliation for Excel and CSV files" width="100%">
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT"></a>
  <a href="pyproject.toml"><img src="https://img.shields.io/badge/python-3.9%2B-blue.svg" alt="Python 3.9+"></a>
  <img src="https://img.shields.io/badge/tests-145%20passing-brightgreen.svg" alt="145 tests passing">
  <img src="https://img.shields.io/badge/stress-180%2F180-brightgreen.svg" alt="180 of 180 stress cases">
</p>

<p align="center">
  <a href="#example"><strong>Example</strong></a> ·
  <a href="#install"><strong>Install</strong></a> ·
  <a href="#usage"><strong>Usage</strong></a> ·
  <a href="#honest-limits"><strong>Honest limits</strong></a> ·
  <a href="docs/audits/"><strong>Audits</strong></a>
</p>

**Sales says 1,200 active accounts. Finance says 980. The meeting spends forty
minutes on whose number is real.**

`why-no-match` compares two Excel/CSV files and explains — row by row and
unit by unit — why their rows, keys and totals do not match. Every number
it prints is a count, an exact decimal sum or a set operation over your
files. No AI, no probability, no sampling: the same input always produces
the same output, and every figure can be checked by hand. Where input
cannot be read exactly, it errors or warns instead of guessing.

Built for data and business analysts who live in Excel, Power Query and
Power BI, in any industry and any country.

![why-no-match demo: totals bridge closing exactly and unmatched-key diagnosis](assets/demo.svg)

## What it does

Given an old and a new file and the key column they share, it reports:

1. **Row diff** — matched, added and removed keys, and every changed cell
   (`old -> new`).
2. **Totals bridge** — for any numeric column, the difference between the
   two totals decomposed so it closes to the unit:
   `old total + added − removed + changed = new total`.
3. **Join preflight** — before you merge: duplicate keys on each side and how
   often, the exact number of rows an inner/left join will produce, and how
   much a measure will inflate after the join (the silent fan-out that turns
   revenue of 4,230 into 6,830).
4. **Key mismatch diagnosis** — for every key that did not match, the exact
   reason: trailing whitespace, an invisible character (named, with its
   Unicode code point — NBSP, zero-width space, BOM…), case difference,
   number stored as text, leading zeros, different Unicode normalization,
   repeated internal whitespace, or genuinely not present.
5. **Reports** — an executive summary first, then capped detail in the
   terminal, Markdown or HTML; a full tabular diff CSV (`--diffs`) and
   suggested key fixes (`--fixed-keys`) for working on the result. Exit
   code `1` when files differ (including column changes), `2` on error,
   so scripts and CI can gate on it.

## Example

```console
$ why-no-match orders_old.csv orders_new.csv --key order_id --amount amount
Why don't these match?  orders_old.csv  vs  orders_new.csv  (key: order_id)
========================================================================
Summary:
  files differ: 2 matched, 2 added, 2 removed, 1 changed cells
  'amount' total 2,550 -> 3,200 (delta 650)
Rows: 4 -> 4
Matched keys: 2   Added keys: 2   Removed keys: 2   Changed cells: 1

Totals bridge for 'amount':
  old total        2,550
  + added rows     1,650
  - removed rows   1,050
  + changed rows   50
  = new total      3,200   (delta 650, bridge closes exactly)

Changed cells (key, column, old -> new):
  A-2  amount: '500' -> '550'

Why unmatched keys did not match:
  [old] 'A-3': extra-whitespace — differs only by leading/trailing whitespace  (near match on other side: 'A-3 ')
  [old] 'A-4': not-present — no similar key exists on the other side; the record is genuinely absent
  ...
```

And the fan-out check, before a merge silently inflates a measure
(every `--amount` column is measured, with the duplication gain separated
from the loss of unmatched rows):

```console
$ why-no-match examples/orders_by_customer.csv examples/customers.csv \
    --key customer --amount amount
Join preflight (old JOIN new on key):
  inner join would produce 11 rows from 6 x 6 input rows
  sum of 'amount' before join: 4,230; after inner join: 6,830; net change: 2,600
    of which duplication effect (duplicate keys): 3,600; disappearance effect (unmatched left rows): -1,000
```

The example files are in [`examples/`](examples/).

## Install

Not on PyPI yet — install from source:

```bash
git clone https://github.com/atefn9250-collab/why-no-match
cd why-no-match && pip install .
```

Requires Python 3.9+. The only dependency is `openpyxl` (for `.xlsx` files);
CSV/TSV handling is standard library. Everything runs locally — your data
never leaves your machine.

## Usage

```bash
why-no-match OLD NEW --key COLUMN [--key COLUMN ...]   # composite keys
             [--amount COLUMN] [--amount COLUMN ...] [--tolerance 0.01]
             [--encoding utf-16] [--encoding-old ENC] [--encoding-new ENC]
             [--limit 50] [--summary] [--version]
             [--report report.md] [--html report.html]
             [--diffs diffs.csv] [--fixed-keys fixes.csv]
             [--sheet-old NAME] [--sheet-new NAME]
```

Composite keys: `--key branch,invoice` or `--key branch --key invoice`
(both forms can be mixed). `--amount` may be repeated for several
columns; naming the same column twice is de-duplicated. An `--amount`
column present only in the old file still gets join preflight (the
fact-table × dimension-table case) with a warning and no bridge; present
only in the new file it gets neither, and the warning says so.
Inputs may be `.csv`, `.tsv`, `.txt`, `.xlsx` or `.xlsm`; CSV delimiters
(`,`, `;`, tab, `|`) are sniffed. `--limit 0`
shows all detail entries; a negative limit is an error. `--tolerance`
applies per numeric cell, not only `--amount` columns; a match under
tolerance is labelled as such, and if an amount total still moves by
more than the tolerance the report warns and exits `1`. Each output
flag (`--report`, `--html`, `--diffs`, `--fixed-keys`) needs its own
path: two outputs pointing at the same file, or an output overwriting
an input, are rejected before anything is printed or written.

As a library:

```python
from why_no_match import compare, join_check, read_table

result = compare(read_table("old.xlsx"), read_table("new.xlsx"),
                 key="order_id", amount_columns=["amount"])
print(result.bridges[0].closes)   # True: the totals bridge closes exactly
```

## How this differs from existing tools

Table diffing itself is a solved problem, and this project does not pretend
otherwise:

| Tool | What it does well | What it does not do |
| --- | --- | --- |
| [csv-diff](https://github.com/simonw/csv-diff) | Clean CSV/JSON row diff by key | No Excel, no totals bridge, no join/fan-out check, no mismatch diagnosis |
| [daff](https://github.com/paulfitz/daff) | Table alignment, diffs and patches, many languages | Developer/git oriented; no totals bridge, fan-out prediction or key diagnosis |
| [data-diff](https://github.com/datafold/data-diff) (archived 2024) / [reladiff](https://github.com/erezsh/reladiff) | Fast diffing of large tables across databases | Database/warehouse tools for engineers; not Excel/CSV files, no bridge or diagnosis |
| [ExcelMerge](https://github.com/skanmera/ExcelMerge) / [ExcelCompare](https://github.com/na-ka-na/ExcelCompare) | Visual/CLI workbook diff | Cell diff only; no reconciliation bridge, fan-out check or key diagnosis |
| Power Query anti-joins / XLOOKUP, pandas `merge(validate=)`, DuckDB | Already in your stack, zero install | You assemble the checks yourself; no bridge decomposition or per-key reason |

`why-no-match` exists for the analyst's question those tools do not answer:
*why* don't these match — which rows, which keys, for what exact reason, and
where did the difference in the total come from, to the unit.

## Amount formats it reads

Plain and signed numbers; thousands separators (`1,000`, `1_000`);
European decimal comma (`1,5` = 1.5, `1.234,56`); accounting negatives
(`(500)` = -500); currency symbols and codes (`$1,000`, `1000 EGP`);
percentages as fractions (`12%` = 0.12, as Excel stores them);
Arabic-Indic digits (`٥٠٠` = 500, `٥٠٠٫٥٠`, `١٬٠٠٠`, `١٢٪`);
`100 LE` / `500 جنيه`; Unicode minus; trailing minus (`100-`). Anything else is
counted and warned about, never silently treated as zero. Note `1,234`
reads as 1234 (thousands), the common business-file convention. If one
`--amount` column mixes currencies (`$100` next to `€100`, within a file
or across both files), the report warns explicitly that its totals add
different currencies as if they were one unit; a symbol and its usual
code (`$` / `USD`, `€` / `EUR`) count as the same currency.

Files are read strictly: duplicate column names, rows wider or narrower
than the header, and unclosed CSV quotes are errors, not silently dropped
data. UTF-8, UTF-16/32 and cp1252/Latin-1 encodings are auto-detected
(`--encoding` overrides). Reports never overwrite an input file. For
Excel files only one sheet is read (the first visible, or `--sheet-old` /
`--sheet-new`); every other sheet, visible or hidden, is named in a
warning. Formula cells without a cached value (common in
script-generated files) are unknown, not blank, and warn likewise.

## Honest limits

- **Choosing the key is your responsibility.** The arithmetic is exact, but
  if you pick the wrong key column, you get exact answers about the wrong
  comparison.
- **Data already destroyed at the source cannot be recovered.** If Excel
  truncated a 16-digit ID before the file reached this tool, the tool can
  flag the damage; it cannot invent the lost digits.
- **Cell-by-cell changes are reported for unique keys.** When a key is
  duplicated, the tool reports the duplicates, still closes the totals
  bridge, and reports value differences inside the group as sorted
  multisets (in the report and `--diffs`), but does not guess which
  duplicate row changed. Duplicated
  keys count as "files differ" (exit code `1`) even if the two files are
  identical, because a duplicated key is itself a reconciliation problem.
  Any warning (blank keys, mixed currencies, merged cells, encoding
  fallback) also exits `1`: a warning means the comparison needs a human
  look before the numbers are trusted.
  Using the same column as both `--key` and `--amount` is allowed.
- **Decimals are exact** (arbitrary-precision sums, no context rounding),
  so bridges close to the unit at any magnitude. Absurd exponents
  (`1e1000000`) are rejected as non-numeric with a warning.
  Values that do not parse as numbers are counted and reported, never
  silently treated as zero without a note.
- Large files are loaded in memory. This is an analyst tool for files, not a
  warehouse engine; for billion-row database diffs use reladiff.
- It is a command-line tool: you need Python installed. There is no
  standalone executable or web UI yet.

## Development

```bash
pip install -e ".[dev]"
pytest
```

## Quality

145 unit and regression tests, a 180-case stress suite, and the audit
reports behind the current release live in [`docs/audits/`](docs/audits/).

## License

MIT — see [LICENSE](LICENSE).
