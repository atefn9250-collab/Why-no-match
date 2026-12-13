"""why-no-match: deterministic reconciliation for Excel/CSV files."""
from .core import Comparison, compare, fixed_key_suggestions, join_check, read_table

__version__ = "0.1.0"
__all__ = ["Comparison", "compare", "fixed_key_suggestions", "join_check", "read_table", "__version__"]
