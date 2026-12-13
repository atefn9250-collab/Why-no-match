# Contributing

Thanks for helping make reconciliation less painful.

## Setup

```bash
git clone https://github.com/atefn9250-collab/why-no-match
cd why-no-match
pip install -e ".[dev]"
pytest
python tests/stress_170.py
```

## Ground rules

- **Deterministic or it does not ship.** Every number must be a count, a
  sum, or a set operation over the input. No heuristics presented as facts.
- **Never drop data silently.** If input cannot be read exactly, fail with
  a clear error or warn explicitly in the report.
- **Every bug fix needs a regression test** that fails before the fix.
- Keep the dependency list at one (`openpyxl`); CSV handling is stdlib.
- Update `CHANGELOG.md` under "Unreleased" with your change.

## Reporting bugs

Use the bug report template. A minimal pair of files that reproduces the
problem (with fake data) is worth more than a long description.
