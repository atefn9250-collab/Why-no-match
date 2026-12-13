# Changelog

All notable changes to why-no-match are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/); versions
follow [Semantic Versioning](https://semver.org/).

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
