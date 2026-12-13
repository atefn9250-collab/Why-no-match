"""why-no-match: deterministic reconciliation for Excel/CSV files.

Library API:
    read_table(path, sheet=None, encoding=None) -> Table
    compare(old, new, key, amount_columns=(), tolerance=None) -> Comparison
    join_check(left, right, key, measure_column=None) -> JoinCheck
    fixed_key_suggestions(comparison) -> list[dict]
    diff_rows(comparison) -> list[dict]   # tabular diff for export

``key`` is a column name, a comma-separated string, or a list of column
names for a composite key. See README.md for the full guide.
"""
from .core import (Comparison, JoinCheck, Table, compare, diff_rows,
                   fixed_key_suggestions, join_check, read_table)

__version__ = "0.2.0"
__all__ = ["Comparison", "JoinCheck", "Table", "compare", "diff_rows",
           "fixed_key_suggestions", "join_check", "read_table", "__version__"]
