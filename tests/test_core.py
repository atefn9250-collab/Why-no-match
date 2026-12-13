from decimal import Decimal
from pathlib import Path

import pytest

from why_no_match import compare, join_check, read_table
from why_no_match.core import Table

EXAMPLES = Path(__file__).parent.parent / "examples"


def table(headers, rows):
    return Table("mem", headers, [dict(zip(headers, r)) for r in rows])


def test_compare_added_removed_changed():
    old = read_table(EXAMPLES / "orders_old.csv")
    new = read_table(EXAMPLES / "orders_new.csv")
    result = compare(old, new, key="order_id", amount_columns=["amount"])
    assert result.matched_keys == ["A-1", "A-2"]
    assert result.added_keys == ["A-3 ", "A-5"]
    assert result.removed_keys == ["A-3", "A-4"]
    assert [(c.key, c.column, c.old, c.new) for c in result.changed] == [
        ("A-2", "amount", "500", "550")
    ]


def test_totals_bridge_closes_exactly():
    old = read_table(EXAMPLES / "orders_old.csv")
    new = read_table(EXAMPLES / "orders_new.csv")
    bridge = compare(old, new, key="order_id", amount_columns=["amount"]).bridges[0]
    assert bridge.old_total == Decimal(2550)
    assert bridge.new_total == Decimal(3200)
    assert bridge.added_total == Decimal(1650)      # A-3 (750) + A-5 (900)
    assert bridge.removed_total == Decimal(1050)    # A-3 (750) + A-4 (300)
    assert bridge.changed_delta == Decimal(50)      # A-2: 500 -> 550
    assert bridge.delta == Decimal(650)
    assert bridge.closes


def test_trailing_space_diagnosis():
    old = read_table(EXAMPLES / "orders_old.csv")
    new = read_table(EXAMPLES / "orders_new.csv")
    result = compare(old, new, key="order_id")
    by_key = {d.key: d for d in result.diagnoses}
    assert by_key["A-3"].reason in {"extra-whitespace", "invisible-character"}
    assert by_key["A-5"].reason == "not-present"
    assert by_key["A-4"].reason == "not-present"


@pytest.mark.parametrize("old_key,new_key,reason", [
    ("Cairo", "Cairo\u00a0", "invisible-character"),   # NBSP
    ("Cairo", "Cairo\u200b", "invisible-character"),   # zero width space
    ("ABC", "abc", "case-difference"),
    ("00123", "123", "leading-zeros"),
    ("A 1", "A  1", "internal-whitespace"),
    ("caf\u00e9", "cafe\u0301", "unicode-normalization"),  # NFC vs NFD
])
def test_diagnosis_reasons(old_key, new_key, reason):
    old = table(["id", "v"], [[old_key, 1]])
    new = table(["id", "v"], [[new_key, 1]])
    result = compare(old, new, key="id")
    reasons = {d.reason for d in result.diagnoses}
    assert reason in reasons


def test_text_vs_number_diagnosis():
    old = table(["id", "v"], [[123, 1]])
    new = table(["id", "v"], [["123", 1]])
    result = compare(old, new, key="id")
    assert result.matched_keys == []
    assert {d.reason for d in result.diagnoses} == {"text-vs-number"}


def test_join_fanout_prediction():
    orders = read_table(EXAMPLES / "orders_by_customer.csv")
    customers = read_table(EXAMPLES / "customers.csv")
    check = join_check(orders, customers, key="customer", measure_column="amount")
    assert check.left_rows == 6
    assert check.duplicate_keys_right == {"Acme": 2, "Beta": 3}
    # Acme 2x2 + Beta 2x3 + Gamma 1x1 = 11 rows; Zeta has no match.
    assert check.inner_join_rows == 11
    assert check.left_join_rows == 12
    assert check.left_unmatched_rows == 1
    assert check.measure_before == Decimal(4230)
    # Acme 1500*2 + Beta 1050*3 + Gamma 680 = 6830
    assert check.measure_after_inner_join == Decimal(6830)
    assert check.measure_inflation == Decimal(2600)


def test_duplicate_keys_reported():
    old = table(["id", "v"], [["A", 1], ["A", 2], ["B", 3]])
    new = table(["id", "v"], [["A", 1], ["B", 3]])
    result = compare(old, new, key="id", amount_columns=["v"])
    assert result.duplicate_keys_old == {"A": 2}
    assert result.bridges[0].closes


def test_identical_files_match_fully():
    old = read_table(EXAMPLES / "orders_old.csv")
    result = compare(old, old, key="order_id", amount_columns=["amount"])
    assert result.added_keys == result.removed_keys == []
    assert result.changed == []
    assert result.bridges[0].delta == 0
    assert result.bridges[0].closes


def test_missing_key_column_raises():
    old = table(["id"], [["A"]])
    new = table(["other"], [["A"]])
    with pytest.raises(ValueError):
        compare(old, new, key="id")


def test_xlsx_roundtrip(tmp_path):
    from openpyxl import Workbook

    for name, rows in [("old.xlsx", [["A", 100], ["B", 200]]),
                       ("new.xlsx", [["A", 100], ["B", 250], ["C", 50]])]:
        wb = Workbook()
        ws = wb.active
        ws.append(["id", "amount"])
        for row in rows:
            ws.append(row)
        wb.save(tmp_path / name)
    result = compare(read_table(tmp_path / "old.xlsx"), read_table(tmp_path / "new.xlsx"),
                     key="id", amount_columns=["amount"])
    assert result.added_keys == ["C"]
    assert result.bridges[0].old_total == Decimal(300)
    assert result.bridges[0].new_total == Decimal(400)
    assert result.bridges[0].closes
