# Changelog

All notable changes to why-no-match are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/); versions
follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.3.1] - 2026-12-16

### Fixed
- No more silent false matches: unread Excel sheets (visible or hidden)
  are named in a warning, and formula cells without a cached value warn
  as unknown instead of reading as clean blanks.
- A match under `--tolerance` is labelled as such, and an amount total
  that still moves by more than the tolerance warns and exits `1`.
- When totals coincide (delta 0) but few or no keys matched, the summary
  warns that the agreement is arithmetic, not evidence the files match.
- An `--amount` column present only in the new file no longer claims a
  join preflight measure that was never taken; `--fixed-keys`
  suggestions that would collide with an existing key say so.
- Value differences inside duplicate-key groups are reported as sorted
  multisets in the reports and `--diffs`.
- Same-label keys of different types are distinguished in reports and
  ordering is deterministic; huge totals print exactly (rounding, when
  unavoidable, is marked); currency is compared canonically (`$100`
  equals neither `100` nor `€100`, even under tolerance); composite-key
  diagnosis names every differing component.

## [0.3.0] - 2026-12-13

### Fixed
- Exact decimal arithmetic at any magnitude: sums accumulate as
  fractions, key identity never rounds, and bridges close even beyond
  28 digits or under a hostile host Decimal context. Absurd exponents
  are rejected with a warning instead of crashing or exploding reports.
- Corrupt .xlsx files are clean errors (exit 2), never tracebacks.
  A lying worksheet dimension no longer truncates rows; duplicate zip
  entries and oversized expansions are refused; hidden sheets, merged
  cells, currency number formats and hyperlinks warn explicitly.
- Output guard also refuses hardlinks to inputs and non-regular files
  (FIFO); outputs are written atomically before printing.
- Diagnosis recognises combined causes and currency differences (never
  suggested as a formatting fix); fixed-key suggestions warn when they
  would create duplicates.
- Duplicate-key group movements are reported separately from changed
  cells in bridges, reports and the diff export.
- Reports: Markdown/HTML match the text report's sections, link/bidi/
  terminal injection is escaped, cell text is length-capped, HTML gets
  lang/dir from content. Diff/fixed-keys CSVs carry a UTF-8 BOM.
- Amount formats: -$100, +1,000, 12% EGP, Arabic separators/percent,
  100 LE / جنيه, more ISO codes; two currency markers are rejected.
- Join preflight validates its columns and counts bad/missing measures;
  an amount column in only one file still gets preflight (join-only).
- Blank rows are counted with a warning and CSV errors carry true line
  numbers; per-file --encoding-old/--encoding-new; --version;
  python -m why_no_match; warnings make the result not clean (exit 1).

## [0.2.1] - 2026-12-13

### Fixed
- The documented composite-key form `--key branch,invoice` now works in
  the CLI (it previously failed with "column not found"); repeated
  `--key` and mixed forms also work, and empty parts (`--key branch,`)
  are a clear error.
- Mixed currencies in one `--amount` column (e.g. `$100` and `€100`, in
  one file or across both) now produce an explicit WARNING in the
  terminal, Markdown and HTML reports; totals are flagged as not being
  one unit instead of silently adding different currencies. A symbol and
  its usual code (`$` / `USD`) count as the same currency.
- Markdown reports escape raw HTML from cell values (`<script>` can no
  longer pass through) and escape pipes/newlines so tables cannot break.
- Two output flags pointing at the same file (`--report X --diffs X`,
  including via symlink) are rejected with exit code 2 before anything
  is printed or written; output paths are validated up front, so a bad
  `--report` path errors before the text report instead of after it.
- `--limit` with a negative value is a clear error (0 still means all);
  duplicate `--amount` columns are de-duplicated instead of printing the
  same bridge twice.
- A file containing a stray NUL byte now reports a clear
  corrupt/binary-file error instead of garbled columns from a mistaken
  UTF-16 detection (genuine UTF-16 without BOM is still detected).

### Performance
- Large files: parsed amounts are cached, bridge/join sums are computed
  in one pass per column instead of re-summing per key group, cell
  comparison short-circuits identical/text cells, and unmatched-key
  diagnosis no longer builds indexes when nothing is unmatched.
  100k x 100k rows: identical files ~32s -> ~2.3s, half-unmatched
  ~22s -> ~7.8s in the audit environment, with lower peak memory.
  Semantics unchanged.

## [0.2.0] - 2026-12-13

### Added
- Composite keys: `--key branch,invoice` or repeated `--key`.
- `--tolerance` for rounding differences in numeric cells.
- `--encoding` plus auto-detection of UTF-8, UTF-16/32 and cp1252/Latin-1.
- `--diffs` tabular CSV export of added/removed/changed rows.
- `--limit` / `--summary`: reports lead with an executive summary and cap
  detail lists, stating how many entries were omitted.
- Join preflight now measures every `--amount` column, not just the first.
- Amount formats: accounting negatives `(500)`, currency symbols/codes
  (`$1,000`, `1000 EGP`), percentages as fractions (`12%` = 0.12),
  `1_000` thousands, Arabic-Indic digits, Unicode minus.
- Blank-key row warnings; merged-cell warnings for xlsx.
- CI on GitHub Actions (Python 3.9-3.12), CONTRIBUTING, SECURITY and
  issue templates.

### Fixed
- Duplicate column names, rows wider/narrower than the header, and
  unclosed CSV quotes are now clear errors instead of silently dropped data.
- Header whitespace is normalised; missing-column errors suggest the
  closest matching name.
- Reports can no longer overwrite an input file; all CLI errors are clean
  messages with exit code 2 (never a traceback).
- Column-only changes now exit 1 instead of 0.
- Excel dates compare equal to ISO date text; boolean vs number keys are
  diagnosed instead of "not-present".
- CSV formula-injection guard also covers leading-whitespace and `|` cells.
- Markdown and HTML reports are structured tables, not a text dump.

## [0.1.0] - 2026-12-13

### Added
- Initial release: row diff by key, totals bridge that closes exactly,
  join/fan-out preflight with duplication vs disappearance effects,
  key-mismatch diagnosis, terminal/Markdown/HTML reports, fixed-keys CSV,
  exit codes 0/1/2, 27 tests and a 180-case stress suite.

[Unreleased]: https://github.com/atefn9250-collab/Why-no-match/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/atefn9250-collab/Why-no-match/releases/tag/v0.3.0
[0.2.1]: https://github.com/atefn9250-collab/Why-no-match/releases/tag/v0.2.1
[0.2.0]: https://github.com/atefn9250-collab/Why-no-match/releases/tag/v0.2.0
[0.1.0]: https://github.com/atefn9250-collab/Why-no-match/releases/tag/v0.1.0
