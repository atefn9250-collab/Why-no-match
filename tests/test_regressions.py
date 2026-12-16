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


def test_coinciding_totals_no_matched_keys_warns():
    # External feedback (Francois, iLands): same rows under different
    # keys give delta 0 and an exactly closing bridge, which a skimming
    # reader can mistake for agreement.
    from why_no_match.report import render_markdown, render_text
    old = table([{"id": "K01", "amount": "1,234.50"},
                 {"id": "K02", "amount": 10}])
    new = table([{"id": 1, "amount": 1234.5},
                 {"id": 2, "amount": 10}])
    result = compare(old, new, key="id", amount_columns=["amount"])
    assert result.matched_keys == []
    assert result.bridges[0].delta == 0
    for rendered in (render_text(result, "old", "new"),
                     render_markdown(result, "old", "new")):
        assert "WARNING totals coincide" in rendered
        assert "no keys matched" in rendered
        assert "arithmetic, not evidence" in rendered


def test_coinciding_totals_warning_stays_quiet_when_most_keys_match():
    from why_no_match.report import render_text
    rows = [{"id": f"K{i}", "amount": 10} for i in range(9)]
    old = table(rows + [{"id": "gone", "amount": 10}])
    new = table(rows + [{"id": "extra", "amount": 10}])
    result = compare(old, new, key="id", amount_columns=["amount"])
    assert result.bridges[0].delta == 0
    assert "totals coincide" not in render_text(result, "old", "new")
    identical = compare(old, old, key="id", amount_columns=["amount"])
    assert "totals coincide" not in render_text(identical, "old", "new")


# --- audit 2026-12-16 evening: ten confirmed defects -----------------------

def test_extra_visible_sheet_warns_and_blocks_clean_match(tmp_path):
    from openpyxl import Workbook
    from why_no_match import read_table
    wb = Workbook(); ws = wb.active; ws.title = "First"
    ws.append(["id", "amount"]); ws.append(["a", 1])
    ws2 = wb.create_sheet("Second")
    ws2.append(["id", "amount"]); ws2.append(["b", 999])
    two = tmp_path / "two.xlsx"; wb.save(two)
    wb = Workbook(); ws = wb.active; ws.title = "First"
    ws.append(["id", "amount"]); ws.append(["a", 1])
    one = tmp_path / "one.xlsx"; wb.save(one)
    result = compare(read_table(two), read_table(one), key="id",
                     amount_columns=["amount"])
    assert not result.is_clean
    assert any("Second" in w and "not read" in w for w in result.warnings)
    # Explicit sheet choice warns about the rest too.
    explicit = read_table(two, sheet="Second")
    assert any("First" in w and "not read" in w for w in explicit.warnings)


def test_uncached_formula_warns_and_blocks_clean_match(tmp_path):
    from openpyxl import Workbook
    from why_no_match import read_table
    wb = Workbook(); ws = wb.active
    ws.append(["id", "amount"]); ws.append(["a", "=1+2"])
    formula = tmp_path / "formula.xlsx"; wb.save(formula)
    wb = Workbook(); ws = wb.active
    ws.append(["id", "amount"]); ws.append(["a", None])
    blank = tmp_path / "blank.xlsx"; wb.save(blank)
    result = compare(read_table(formula), read_table(blank), key="id")
    assert not result.is_clean
    assert any("formula" in w and "no cached value" in w
               for w in result.warnings)


def test_tolerance_aggregate_delta_warns_and_verdict_qualified():
    from decimal import Decimal
    from why_no_match.report import render_text
    old = table([{"id": i, "amount": 100} for i in range(100)])
    new = table([{"id": i, "amount": "100.01"} for i in range(100)])
    result = compare(old, new, key="id", amount_columns=["amount"],
                     tolerance=Decimal("0.01"))
    assert result.changed == []
    assert result.bridges[0].delta == 1
    assert not result.is_clean
    assert any("per-cell" in w and "more than the tolerance" in w
               for w in result.warnings)
    # Within tolerance in aggregate too: clean, but verdict is qualified.
    small = compare(table([{"id": 1, "amount": 100}]),
                    table([{"id": 1, "amount": "100.01"}]),
                    key="id", amount_columns=["amount"],
                    tolerance=Decimal("0.01"))
    assert small.is_clean
    assert "files match within tolerance" in render_text(small, "o", "n")


def test_amount_only_in_new_does_not_claim_join_measured():
    old = Table("old", ["id"], [{"id": "a"}])
    result = compare(old, table([{"id": "a", "amount": 9}]),
                     key="id", amount_columns=["amount"])
    assert any("no join preflight measure" in w for w in result.warnings)
    assert not any("still measured" in w for w in result.warnings)
    assert result.join_check.measures == []
    # Only in old: join preflight really is measured.
    old_only = compare(table([{"id": "a", "amount": 9}]), old,
                       key="id", amount_columns=["amount"])
    assert any("still measured" in w for w in old_only.warnings)
    assert old_only.join_check.measures


def test_fixed_key_suggestion_colliding_with_existing_key_notes():
    from why_no_match.core import fixed_key_suggestions
    old = Table("o", ["id"], [{"id": "A-1"}, {"id": "A-1 "}])
    new = Table("n", ["id"], [{"id": "A-1"}])
    sugg = fixed_key_suggestions(compare(old, new, key="id"))
    assert sugg and sugg[0]["suggested_key"] == "A-1"
    assert "already exists in the old file" in sugg[0]["note"]
    assert "duplicate" in sugg[0]["note"]


def test_duplicate_group_change_visible_everywhere():
    import json
    from why_no_match.core import diff_rows
    from why_no_match.report import render_html, render_markdown, render_text
    old = Table("o", ["id", "v"], [{"id": 1, "v": 2}, {"id": 1, "v": 3}])
    new = Table("n", ["id", "v"], [{"id": 1, "v": 99}, {"id": 1, "v": 3}])
    result = compare(old, new, key="id")
    assert result.changed == []
    assert len(result.duplicate_group_changes) == 1
    change = result.duplicate_group_changes[0]
    assert change.old_values == ("2", "3")
    assert change.new_values == ("3", "99")
    for rendered in (render_text(result, "o", "n"),
                     render_markdown(result, "o", "n"),
                     render_html(result, "o", "n")):
        assert "duplicate-key group" in rendered.lower()
        assert "99" in rendered
    rows = [d for d in diff_rows(result)
            if d["type"] == "duplicate-group-changed"]
    assert len(rows) == 1
    assert json.loads(rows[0]["old_value"]) == ["2", "3"]
    assert json.loads(rows[0]["new_value"]) == ["3", "99"]


def test_same_label_keys_disambiguated_and_order_deterministic():
    import os
    import subprocess
    import sys
    old = Table("o", ["id", "v"], [
        {"id": 123, "v": 1}, {"id": "123", "v": 1},
        {"id": None, "v": 1}, {"id": "", "v": 1},
        {"id": True, "v": 1}, {"id": "True", "v": 1}])
    new = Table("n", ["id", "v"], [
        {"id": 123, "v": 2}, {"id": "123", "v": 2},
        {"id": None, "v": 2}, {"id": "", "v": 2},
        {"id": True, "v": 2}, {"id": "True", "v": 2}])
    result = compare(old, new, key="id")
    labels = [c.key for c in result.changed]
    assert len(labels) == len(set(labels)) == 6
    assert "123 (number)" in labels and "123 (text)" in labels
    assert "<blank> (null)" in labels and "<blank> (text)" in labels
    assert "True (boolean)" in labels and "True (text)" in labels
    code = (
        "from why_no_match.core import Table, compare\n"
        "rows=[{'id':k,'v':1} for k in (123,'123',None,'',True,'True')]\n"
        "rows2=[{'id':k,'v':2} for k in (123,'123',None,'',True,'True')]\n"
        "r=compare(Table('o',['id','v'],rows),Table('n',['id','v'],rows2),'id')\n"
        "print([c.key for c in r.changed])\n")
    outputs = []
    for seed in ("0", "1", "42"):
        env = dict(os.environ, PYTHONHASHSEED=seed,
                   PYTHONPATH="src")
        outputs.append(subprocess.check_output(
            [sys.executable, "-c", code], env=env, text=True,
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    assert len(set(outputs)) == 1


def test_huge_totals_displayed_exactly():
    from decimal import Decimal
    from why_no_match.report import _fmt, render_text
    old = table([{"id": 1, "amount": 10 ** 19}])
    new = table([{"id": 1, "amount": 10 ** 19 + 1}])
    text = render_text(compare(old, new, key="id",
                               amount_columns=["amount"]), "o", "n")
    assert "10,000,000,000,000,000,001" in text
    assert "1.000000e+19" not in text
    # Absurd magnitudes are marked as rounded, never silently.
    assert _fmt(Decimal("1e100")).startswith("≈")
    assert "rounded" in _fmt(Decimal("1e100"))


def test_currency_marker_is_part_of_the_value():
    from decimal import Decimal
    from why_no_match.core import fixed_key_suggestions
    plain = compare(table([{"id": 1, "amount": "$100"}]),
                    table([{"id": 1, "amount": 100}]),
                    key="id", amount_columns=["amount"])
    assert plain.changed and not plain.is_clean
    swapped = compare(table([{"id": 1, "amount": "$100"}]),
                      table([{"id": 1, "amount": "€100"}]),
                      key="id", amount_columns=["amount"],
                      tolerance=Decimal("0.01"))
    assert swapped.changed and not swapped.is_clean
    as_key = compare(Table("o", ["id"], [{"id": "$100"}]),
                     Table("n", ["id"], [{"id": 100}]), key="id")
    assert {d.reason for d in as_key.diagnoses} == {"currency-difference"}
    assert fixed_key_suggestions(as_key) == []


def test_composite_diagnosis_names_every_differing_component():
    old = Table("o", ["branch", "invoice"],
                [{"branch": "Cairo ", "invoice": "INV-1 "}])
    new = Table("n", ["branch", "invoice"],
                [{"branch": "Cairo", "invoice": "INV-1"}])
    result = compare(old, new, key=["branch", "invoice"])
    diagnosis = result.diagnoses[0]
    assert diagnosis.candidate == "Cairo | INV-1"
    assert "'branch'" in diagnosis.detail
    assert "'invoice'" in diagnosis.detail
