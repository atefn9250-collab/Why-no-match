"""Regression tests for every defect in AUDIT_REPORT.md (2026-12-13)."""
from decimal import Decimal

import pytest

from why_no_match import compare, read_table
from why_no_match.cli import main
from why_no_match.core import Table, to_decimal
from why_no_match.report import render_text


def write(tmp_path, name, text, encoding="utf-8"):
    p = tmp_path / name
    p.write_text(text, encoding=encoding)
    return p


# --- 1. silent data loss in reading -------------------------------------
def test_duplicate_headers_rejected(tmp_path):
    p = write(tmp_path, "a.csv", "id,id,amt\nA,B,10\n")
    with pytest.raises(ValueError, match="Duplicate column"):
        read_table(p)


def test_row_longer_than_header_rejected(tmp_path):
    p = write(tmp_path, "a.csv", "id,name,amt\nB,y,5,EXTRA\n")
    with pytest.raises(ValueError, match="fields"):
        read_table(p)


def test_row_shorter_than_header_rejected(tmp_path):
    p = write(tmp_path, "a.csv", "id,name,amt\nB,y\n")
    with pytest.raises(ValueError, match="fields"):
        read_table(p)


def test_unclosed_quote_rejected(tmp_path):
    p = write(tmp_path, "a.csv", 'id,amt\n"A,10\nB,20\n')
    with pytest.raises(ValueError, match="(?i)quote|csv"):
        read_table(p)


def test_empty_file_clear_error(tmp_path):
    p = write(tmp_path, "a.csv", "")
    with pytest.raises(ValueError, match="empty"):
        read_table(p)


def test_header_whitespace_normalised(tmp_path):
    p = write(tmp_path, "a.csv", "id , amt\nA,5\n")
    t = read_table(p)
    assert t.headers == ["id", "amt"]


def test_key_case_suggestion(tmp_path):
    old = Table("o", ["ID", "amt"], [{"ID": "a", "amt": 1}])
    with pytest.raises(ValueError, match="did you mean 'ID'"):
        compare(old, old, key="id")


def test_nul_byte_rejected(tmp_path):
    p = tmp_path / "a.csv"
    p.write_bytes(b"id,amt\nA\x00B,5\n")
    with pytest.raises(ValueError, match="NUL"):
        read_table(p)


def test_huge_field_clean_error(tmp_path):
    p = write(tmp_path, "a.csv", "id,amt\n" + "x" * 200000 + ",5\n")
    try:
        t = read_table(p)
        assert len(t.rows) == 1  # raising the limit is also acceptable
    except ValueError:
        pass  # clean error, not csv.Error traceback


# --- 2. amount formats ----------------------------------------------------
@pytest.mark.parametrize("raw,expected", [
    ("(500)", "-500"), ("(1,234.56)", "-1234.56"),
    ("$1,000", "1000"), ("1000 EGP", "1000"), ("€2.50", "2.50"),
    ("12%", "0.12"), ("1_000", "1000"), ("٥٠٠", "500"),
    ("−500", "-500"), ("  $ (1,000) ", "-1000"),
])
def test_amount_formats(raw, expected):
    assert to_decimal(raw) == Decimal(expected)


# --- 3. encodings ---------------------------------------------------------
def test_latin1_autodetected(tmp_path):
    p = write(tmp_path, "a.csv", "id,name\nA,café\n", encoding="latin-1")
    t = read_table(p)
    assert t.rows[0]["name"] == "café"


def test_utf16_autodetected(tmp_path):
    p = write(tmp_path, "a.csv", "id,amt\nA,5\n", encoding="utf-16")
    t = read_table(p)
    assert t.rows == [{"id": "A", "amt": "5"}]


def test_explicit_encoding(tmp_path):
    p = write(tmp_path, "a.csv", "id,name\nA,café\n", encoding="cp1252")
    assert read_table(p, encoding="cp1252").rows[0]["name"] == "café"


def test_bad_encoding_clean_error(tmp_path):
    p = write(tmp_path, "a.csv", "id,name\nA,café\n", encoding="latin-1")
    with pytest.raises(ValueError, match="encoding"):
        read_table(p, encoding="ascii")


# --- 4. report limits, summary, diff export -------------------------------
def big_tables(n=500):
    old = Table("o", ["id", "amt"], [{"id": f"K{i}", "amt": 1} for i in range(n)])
    new = Table("n", ["id", "amt"], [{"id": f"X{i}", "amt": 2} for i in range(n)])
    return old, new


def test_report_limited_with_summary():
    old, new = big_tables()
    text = render_text(compare(old, new, key="id", amount_columns=["amt"]), "o", "n")
    assert "Summary" in text
    assert len(text) < 20000
    assert "more" in text  # truncation is stated, not silent


def test_report_limit_zero_shows_all():
    old, new = big_tables(60)
    text = render_text(compare(old, new, key="id"), "o", "n", limit=0)
    assert "K59" in text and "X59" in text


def test_diffs_export(tmp_path):
    old = write(tmp_path, "old.csv", "id,amt\nA,1\nB,2\n")
    new = write(tmp_path, "new.csv", "id,amt\nA,9\nC,3\n")
    out = tmp_path / "diffs.csv"
    code = main([str(old), str(new), "--key", "id", "--amount", "amt",
                 "--diffs", str(out)])
    assert code == 1
    text = out.read_text()
    assert "added" in text and "removed" in text and "changed" in text
    assert "C" in text and "B" in text


# --- 5. CLI safety and clean errors ---------------------------------------
def test_report_cannot_overwrite_input(tmp_path, capsys):
    old = write(tmp_path, "old.csv", "id,amt\nA,1\n")
    new = write(tmp_path, "new.csv", "id,amt\nA,2\n")
    code = main([str(old), str(new), "--key", "id", "--report", str(old)])
    assert code == 2
    assert old.read_text() == "id,amt\nA,1\n"
    assert "overwrite" in capsys.readouterr().err


def test_report_bad_path_clean_error(tmp_path, capsys):
    old = write(tmp_path, "old.csv", "id,amt\nA,1\n")
    code = main([str(old), str(old), "--key", "id",
                 "--report", str(tmp_path / "nope" / "r.md")])
    assert code == 2
    assert "error:" in capsys.readouterr().err


def test_columns_only_change_exit_one(tmp_path):
    old = write(tmp_path, "old.csv", "id,amt\nA,1\n")
    new = write(tmp_path, "new.csv", "id,amt,extra\nA,1,x\n")
    assert main([str(old), str(new), "--key", "id"]) == 1


def test_wrong_sheet_clean_error(tmp_path, capsys):
    pytest.importorskip("openpyxl")
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active; ws.title = "Data"
    ws.append(["id", "amt"]); ws.append(["A", 1])
    x = tmp_path / "a.xlsx"; wb.save(x)
    code = main([str(x), str(x), "--key", "id", "--sheet-old", "Nope"])
    assert code == 2
    err = capsys.readouterr().err
    assert "Nope" in err and "Data" in err


def test_csv_injection_leading_space_and_pipe(tmp_path):
    old = write(tmp_path, "old.csv", "id,amt\n =2+5,1\n|calc,1\n")
    new = write(tmp_path, "new.csv", "id,amt\n =2+5 ,1\n|calc ,1\n")
    out = tmp_path / "fixed.csv"
    main([str(old), str(new), "--key", "id", "--fixed-keys", str(out)])
    text = out.read_text()
    assert "' =2+5" in text or "'=2+5" in text
    assert "'|calc" in text


# --- 6. semantics ----------------------------------------------------------
def test_blank_keys_warned():
    rows = [{"id": "", "amt": 1}, {"id": "", "amt": 2}, {"id": "a", "amt": 3}]
    t = Table("o", ["id", "amt"], rows)
    result = compare(t, t, key="id", amount_columns=["amt"])
    assert result.blank_key_rows_old == 2
    assert "blank key" in render_text(result, "o", "n").lower()


def test_xlsx_date_vs_iso_text_equal():
    import datetime
    old = Table("o", ["id", "d"], [{"id": "a", "d": datetime.datetime(2026, 1, 5)}])
    new = Table("n", ["id", "d"], [{"id": "a", "d": "2026-01-05"}])
    assert compare(old, new, key="id").changed == []


def test_bool_vs_number_diagnosis():
    old = Table("o", ["id", "amt"], [{"id": True, "amt": 1}])
    new = Table("n", ["id", "amt"], [{"id": 1, "amt": 1}])
    reasons = {d.reason for d in compare(old, new, key="id").diagnoses}
    assert reasons != {"not-present"}


def test_join_preflight_all_amount_columns():
    old = Table("o", ["id", "rev", "qty"],
                [{"id": "a", "rev": 100, "qty": 4}, {"id": "gone", "rev": 50, "qty": 1}])
    new = Table("n", ["id", "rev", "qty"], [{"id": "a", "rev": 0, "qty": 0}] * 3)
    result = compare(old, new, key="id", amount_columns=["rev", "qty"])
    text = render_text(result, "o", "n")
    assert "sum of 'rev'" in text and "sum of 'qty'" in text


def test_composite_key():
    old = Table("o", ["branch", "inv", "amt"],
                [{"branch": "Cairo", "inv": 1, "amt": 10},
                 {"branch": "Giza", "inv": 1, "amt": 20}])
    new = Table("n", ["branch", "inv", "amt"],
                [{"branch": "Cairo", "inv": 1, "amt": 10},
                 {"branch": "Giza", "inv": 1, "amt": 25}])
    result = compare(old, new, key=["branch", "inv"], amount_columns=["amt"])
    assert len(result.matched_keys) == 2
    assert len(result.changed) == 1
    assert result.bridges[0].closes


def test_tolerance():
    old = Table("o", ["id", "amt"], [{"id": "a", "amt": "100.004"}])
    new = Table("n", ["id", "amt"], [{"id": "a", "amt": "100.00"}])
    assert compare(old, new, key="id").changed
    assert compare(old, new, key="id", tolerance=Decimal("0.01")).changed == []
