"""Regression tests for defects found by the 170-case stress harness."""
import pytest

from why_no_match import compare
from why_no_match.core import Table


def table(rows):
    return Table("mem", ["id", "amount"], rows)


def test_null_vs_empty_key_diagnosis():
    result = compare(table([{"id": None, "amount": 1}]),
                     table([{"id": "", "amount": 1}]),
                     key="id", amount_columns=["amount"])
    assert {d.reason for d in result.diagnoses} == {"empty-vs-null"}


def test_duplicate_keys_display_collision():
    rows = ([{"id": 123, "amount": 1}] * 2) + ([{"id": "123", "amount": 1}] * 3)
    result = compare(table(rows), table([{"id": "x", "amount": 1}]), key="id")
    assert result.duplicate_keys_old == {"123 (number)": 2, "123 (text)": 3}


def test_missing_amount_column_raises():
    with pytest.raises(ValueError, match="Amount column"):
        compare(table([{"id": "a", "amount": 5}]),
                table([{"id": "a", "amount": 9}]),
                key="id", amount_columns=["amout"])


def test_amount_column_only_in_new_warns_join_only():
    # Audit 4: amount on one side only is the join-preflight scenario;
    # it warns and skips the bridge instead of raising.
    old = Table("old", ["id"], [{"id": "a"}])
    r = compare(old, table([{"id": "a", "amount": 9}]),
                key="id", amount_columns=["amount"])
    assert r.bridges == []
    assert any("only in the new" in w for w in r.warnings)


# --- defects from external review, verified before fixing ---

def test_decimal_comma_not_read_as_thousands():
    from decimal import Decimal
    from why_no_match.core import to_decimal
    assert to_decimal("1,5") == Decimal("1.5")
    assert to_decimal("1.234,56") == Decimal("1234.56")
    assert to_decimal("1,000") == Decimal("1000")
    assert to_decimal("12,345,678.90") == Decimal("12345678.90")


def test_blank_amount_cells_counted_and_warned():
    from why_no_match.report import render_text
    old = table([{"id": "a", "amount": None}, {"id": "b", "amount": 10}])
    result = compare(old, old, key="id", amount_columns=["amount"])
    bridge = result.bridges[0]
    assert bridge.missing_old == 1 and bridge.missing_new == 1
    assert "WARNING blank/missing" in render_text(result, "old", "new")


def test_infinity_amount_is_non_numeric_not_crash():
    result = compare(table([{"id": "a", "amount": "Infinity"}]),
                     table([{"id": "a", "amount": "Infinity"}]),
                     key="id", amount_columns=["amount"])
    assert result.bridges[0].non_numeric_old == 1
    assert result.bridges[0].closes


def test_join_effects_separated():
    from decimal import Decimal
    old = table([{"id": "a", "amount": 100}, {"id": "gone", "amount": 50}])
    new = table([{"id": "a", "amount": 0}] * 3)
    join = compare(old, new, key="id", amount_columns=["amount"]).join_check
    assert join.measure_inflation == Decimal(150)
    assert join.duplication_effect == Decimal(200)
    assert join.disappearance_effect == Decimal(-50)


def test_fixed_keys_csv_injection_safe(tmp_path):
    from why_no_match.cli import main
    old = tmp_path / "old.csv"; new = tmp_path / "new.csv"; out = tmp_path / "fixed.csv"
    old.write_text("id,amount\n=2+5,1\n", encoding="utf-8")
    new.write_text("id,amount\n=2+5 ,1\n", encoding="utf-8")
    main([str(old), str(new), "--key", "id", "--fixed-keys", str(out)])
    text = out.read_text(encoding="utf-8")
    assert "'=2+5" in text


def test_diagnosis_scales():
    import time
    old = table([{"id": f"OLD{i}", "amount": 1} for i in range(1500)])
    new = table([{"id": f"NEW{i}", "amount": 1} for i in range(1500)])
    start = time.time()
    result = compare(old, new, key="id", amount_columns=["amount"])
    assert len(result.diagnoses) == 3000
    assert time.time() - start < 5
