"""Regression tests for audit 3 (45 defects) and audit 4 (new defects)."""
import datetime
import os
import zipfile
from decimal import Decimal, getcontext

import pytest

from why_no_match.cli import _csv_safe, main
from why_no_match.core import (Table, compare, diff_rows,
                               fixed_key_suggestions, join_check, key_identity,
                               read_table, to_decimal)
from why_no_match.report import render_html, render_markdown, render_text


def T(rows, headers=None, name="t"):
    headers = headers or list(rows[0].keys())
    return Table(name, headers, rows)


# --- audit 3 high: Decimal context, exponent, xlsx corrupt, hardlink ---

def test_decimal_identity_beyond_28_digits():
    a = key_identity(123456789012345678901234567890)
    b = key_identity(123456789012345678901234567891)
    assert a != b
    old = T([{"id": 123456789012345678901234567890, "amt": "1e28"},
             {"id": 2, "amt": "1"}, {"id": 3, "amt": "-1e28"}])
    new = T([{"id": 123456789012345678901234567891, "amt": "1e28"},
             {"id": 2, "amt": "1"}, {"id": 3, "amt": "-1e28"}])
    r = compare(old, new, "id", ["amt"])
    assert r.bridges[0].closes
    assert r.bridges[0].old_total == 1


def test_decimal_context_of_host_does_not_change_results():
    ctx = getcontext()
    old_prec = ctx.prec
    try:
        ctx.prec = 6
        assert key_identity(123456789) != key_identity(123457000)
        r = compare(T([{"id": 1, "amt": "123456789"}]),
                    T([{"id": 1, "amt": "123456790"}]), "id", ["amt"])
        assert r.bridges[0].delta == 1 and r.bridges[0].closes
    finally:
        ctx.prec = old_prec


def test_huge_exponent_is_not_an_amount_and_report_bounded():
    assert to_decimal("1e1000000") is None
    assert to_decimal("1e100000") is None
    r = compare(T([{"id": "1e100000", "amt": "1e100000"}]),
                T([{"id": "2", "amt": "5"}]), "id", ["amt"])
    assert len(render_text(r, "o", "n", summary_only=True)) < 5000


def test_corrupt_xlsx_clean_error_exit_2(tmp_path, capsys):
    bad = tmp_path / "bad.xlsx"
    bad.write_text("not a zip")
    good = tmp_path / "g.csv"
    good.write_text("id\n1\n")
    assert main([str(bad), str(good), "--key", "id"]) == 2
    assert "Traceback" not in capsys.readouterr().err


def test_hardlink_output_refused(tmp_path):
    src = tmp_path / "in.csv"
    src.write_text("id\n1\n")
    link = tmp_path / "link.md"
    os.link(src, link)
    other = tmp_path / "o.csv"
    other.write_text("id\n1\n")
    assert main([str(src), str(other), "--key", "id", "--report", str(link)]) == 2
    assert src.read_text() == "id\n1\n"


# --- audit 3 medium ---

def test_join_check_validates_columns_and_counts_bad():
    left = T([{"id": 1, "amt": "abc"}, {"id": None, "amt": 100}])
    right = T([{"id": 1}, {"id": None}], headers=["id"])
    with pytest.raises(ValueError):
        join_check(left, right, "idd")
    with pytest.raises(ValueError):
        join_check(left, right, "id", "amtt")
    j = join_check(left, right, "id", "amt")
    assert j.measures[0].non_numeric == 1
    assert any("blank key" in w for w in j.warnings)


def test_report_byte_bound_huge_cell_and_columns():
    big = "x" * 500_000
    r = compare(T([{"id": 1, "v": big}]), T([{"id": 1, "v": "y"}]), "id")
    assert len(render_text(r, "o", "n", limit=1)) < 5000
    many_old = T([{f"c{i}": 1 for i in range(2000)} | {"id": 1}])
    many_new = T([{"id": 1}])
    r2 = compare(many_old, many_new, "id")
    assert len(render_text(r2, "o", "n", summary_only=True)) < 5000


def test_tolerance_validation_and_zero_is_exact():
    a, b = T([{"id": 1, "v": "$100"}]), T([{"id": 1, "v": "€100"}])
    assert compare(a, b, "id", tolerance=Decimal(0)).changed
    for bad in (Decimal(-1), Decimal("NaN"), Decimal("Infinity"), "0.1", True):
        with pytest.raises(ValueError):
            compare(a, b, "id", tolerance=bad)


def test_diagnosis_combined_causes_and_currency():
    r = compare(T([{"id": "ABC\u200b"}]), T([{"id": "abc"}]), "id")
    assert r.diagnoses[0].reason == "multiple-differences"
    r2 = compare(T([{"id": "€100"}]), T([{"id": "$100"}]), "id")
    assert {d.reason for d in r2.diagnoses} == {"currency-difference"}
    assert fixed_key_suggestions(r2) == []


def test_diagnosis_classifications():
    cases = [("-001", "-01", "leading-zeros"),
             (True, "True", "boolean-vs-text"),
             (None, " ", "empty-vs-whitespace")]
    for a, b, reason in cases:
        r = compare(T([{"id": a}]), T([{"id": b}]), "id")
        assert reason in {d.reason for d in r.diagnoses}, (a, b, r.diagnoses)


def test_fixed_suggestions_duplicate_warning():
    r = compare(T([{"id": "ABC"}, {"id": "Abc"}]), T([{"id": "abc"}]), "id")
    sugg = fixed_key_suggestions(r)
    assert sugg and all("duplicates" in s["note"] for s in sugg if s["side"] == "old")


def test_composite_label_unambiguous():
    old = T([{"a": "x | y", "b": "z"}, {"a": "x | y", "b": "z"},
             {"a": "x", "b": "y | z"}, {"a": "x", "b": "y | z"}])
    r = compare(old, old, ["a", "b"])
    assert len(r.duplicate_keys_old) == 2


def test_bridge_duplicate_delta_not_changed():
    old = T([{"id": 1, "amt": 100}])
    new = T([{"id": 1, "amt": 100}, {"id": 1, "amt": 50}])
    r = compare(old, new, "id", ["amt"])
    b = r.bridges[0]
    assert b.changed_delta == 0 and b.duplicate_delta == 50 and b.closes
    assert any(d["type"] == "duplicate-group-delta" for d in diff_rows(r))


def test_md_html_complete_sections():
    old = T([{"id": 1, "amt": 5}, {"id": 1, "amt": 5}, {"id": 2, "amt": "x"}])
    new = T([{"id": 1, "amt": 5}, {"id": 3, "amt": 7}])
    r = compare(old, new, "id", ["amt"], tolerance=Decimal("0.01"))
    for out in (render_markdown(r, "o", "n"), render_html(r, "o", "n")):
        assert "Duplicate keys" in out and "Added" in out and "tolerance" in out.lower()
        assert "Join preflight" in out


def test_decode_errors_clean(tmp_path):
    p = tmp_path / "a.csv"
    p.write_bytes(b"id\n\x81\n")
    t = read_table(p)  # latin-1 fallback with warning, no raw charmap error
    assert t.warnings
    p2 = tmp_path / "b.csv"
    p2.write_bytes(b"\xff\xfe\x69")  # truncated UTF-16 BOM
    with pytest.raises(ValueError, match="Cannot decode"):
        read_table(p2)
    p3 = tmp_path / "c.csv"
    p3.write_bytes(b"\xef\xbb\xbfid\n1\n")
    assert read_table(p3, encoding="utf-8").headers == ["id"]


def test_blank_rows_warned_and_line_numbers_true(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text("id,amt\n1,5\n,,\n2\n")
    with pytest.raises(ValueError, match="line 4"):
        read_table(p)
    p.write_text("id,amt\n1,5\n,,\n2,6\n")
    t = read_table(p)
    assert len(t.rows) == 2 and any("blank row" in w for w in t.warnings)


def test_encoding_and_sheet_flag_mismatch(tmp_path):
    csvp = tmp_path / "a.csv"
    csvp.write_text("id\n1\n")
    with pytest.raises(ValueError, match="sheet"):
        read_table(csvp, sheet="Nope")
    assert main([str(csvp), str(csvp), "--key", "id",
                 "--sheet-old", "Nope"]) == 2


def test_xlsx_merged_hidden_and_currency_format(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "secret"
    ws.sheet_state = "hidden"
    ws.append(["id", "amt"])
    ws.append([9, 9])
    data = wb.create_sheet("Data")
    data.append(["id", "amt"])
    data.append([1, 100])
    data["B2"].number_format = '"$"#,##0.00'
    data.merge_cells("A3:B3")
    path = tmp_path / "a.xlsx"
    wb.save(path)
    t = read_table(path)
    assert t.rows[0]["id"] == 1
    assert any("hidden" in w for w in t.warnings)
    assert any("merged" in w for w in t.warnings)
    assert any("currency" in w for w in t.warnings)


def test_cells_equal_consistency():
    pairs = [(None, ""), (True, "True"), (float("nan"), "nan")]
    for a, b in pairs:
        r = compare(T([{"id": 1, "v": a}]), T([{"id": 1, "v": b}]), "id")
        assert r.changed, (a, b)
    r = compare(T([{"id": 1, "v": "2026-01-01T00:00:00.500"}]),
                T([{"id": 1, "v": datetime.datetime(2026, 1, 1, 0, 0, 0, 500000)}]), "id")
    assert not r.changed


def test_key_identity_timezone_and_bytes():
    tz = datetime.timezone(datetime.timedelta(hours=2))
    a = key_identity(datetime.datetime(2026, 1, 1, 2, tzinfo=tz))
    b = key_identity(datetime.datetime(2026, 1, 1, 0, tzinfo=datetime.timezone.utc))
    assert a == b
    assert key_identity(b"123") != key_identity("b'123'")


def test_to_decimal_sign_currency_percent_combos():
    assert to_decimal("-$100") == -100
    assert to_decimal("+1,000") == 1000
    assert to_decimal("12% EGP") == Decimal("0.12")
    assert to_decimal("$100€") is None
    assert to_decimal("USD100EUR") is None
    assert to_decimal("(-500)") == -500
    assert to_decimal("٥٠٠٫٥٠") == Decimal("500.50")
    assert to_decimal("500 جنيه") == 500
    assert to_decimal("100 CNY") == 100


def test_compare_input_validation():
    a = T([{"id": 1, "amt": 5}])
    with pytest.raises(ValueError):
        compare(a, a, "id", amount_columns="amt")
    with pytest.raises(ValueError):
        compare(a, a, ["id", "id"])
    with pytest.raises(ValueError):
        compare(a, a, b"id")


def test_missing_classification_and_warnings_not_clean():
    old = T([{"id": 1, "amt": "N/A"}, {"id": 2, "amt": "-"}])
    r = compare(old, old, "id", ["amt"])
    assert r.bridges[0].missing_old == 2
    assert not r.is_clean  # warnings mean not clean


def test_diff_rows_column_only_and_row_text():
    r = compare(T([{"id": 1, "v": None}]), T([{"id": 1, "w": ""}]), "id")
    types = {d["type"] for d in diff_rows(r)}
    assert {"column-added", "column-removed"} <= types


def test_csv_safe_variants_and_negative_number():
    assert _csv_safe("\x0b=2+5").startswith("'")
    assert _csv_safe("\ufeff=2+5").startswith("'")
    assert _csv_safe("-5") == "-5"
    assert _csv_safe("-2+5").startswith("'")


def test_terminal_injection_escaped():
    r = compare(T([{"id": "\x1b[2Jx"}]), T([{"id": "y"}]), "id")
    out = render_text(r, "o", "n")
    assert "\x1b" not in out


def test_error_messages_bounded(tmp_path):
    headers = [f"c{i}" for i in range(500)]
    p = tmp_path / "a.csv"
    p.write_text(",".join(headers) + "\n" + ",".join(["1"] * 500) + "\n")
    q = tmp_path / "b.csv"
    q.write_text("id\n1\n")
    assert main([str(p), str(q), "--key", "nope"]) == 2


def test_version_and_no_abbrev(capsys):
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    assert "why-no-match" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main(["a", "b", "--key", "id", "--summ"])


def test_amount_strip_and_tolerance_nan_message(tmp_path, capsys):
    p = tmp_path / "a.csv"
    p.write_text("id,amt\n1,5\n")
    assert main([str(p), str(p), "--key", "id", "--amount", " amt"]) == 0
    assert main([str(p), str(p), "--key", "id", "--tolerance", "nan"]) == 2
    assert "finite" in capsys.readouterr().err


def test_join_only_amount_one_side():
    old = T([{"id": 1, "amt": 100}, {"id": 1, "amt": 100}])
    new = T([{"id": 1}, {"id": 1}], headers=["id"])
    r = compare(old, new, "id", ["amt"])
    assert r.bridges == []
    assert r.join_check.measures[0].after_inner_join == 400
    assert any("only in the old" in w for w in r.warnings)


# --- audit 4 new ---

def test_xlsx_dimension_lie_not_truncated(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["id", "amt"])
    for i in range(5):
        ws.append([i, i * 10])
    path = tmp_path / "a.xlsx"
    wb.save(path)
    # Rewrite sheet XML with a lying dimension.
    with zipfile.ZipFile(path) as zf:
        items = {n: zf.read(n) for n in zf.namelist()}
    sheet = [n for n in items if n.startswith("xl/worksheets/")][0]
    xml = items[sheet].decode()
    import re
    xml = re.sub(r'<dimension ref="[^"]*"/>', '<dimension ref="A1:B2"/>', xml)
    items[sheet] = xml.encode()
    with zipfile.ZipFile(path, "w") as zf:
        for n, data in items.items():
            zf.writestr(n, data)
    assert len(read_table(path).rows) == 5


def test_xlsx_duplicate_zip_entries_rejected(tmp_path):
    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    wb.active.append(["id"])
    path = tmp_path / "a.xlsx"
    wb.save(path)
    with zipfile.ZipFile(path, "a") as zf:
        zf.writestr("xl/worksheets/sheet1.xml", "<x/>")
    with pytest.raises(ValueError, match="duplicate zip"):
        read_table(path)


def test_markdown_link_injection_escaped():
    r = compare(T([{"id": "![track](https://example.invalid/p.png)"}]),
                T([{"id": "y"}]), "id")
    out = render_markdown(r, "o", "n")
    assert "![track]" not in out and "\\[track\\]" in out


def test_bidi_escaped_everywhere():
    r = compare(T([{"id": "abc\u202edef"}]), T([{"id": "y"}]), "id")
    for out in (render_text(r, "o", "n"), render_markdown(r, "o", "n"),
                render_html(r, "o", "n")):
        assert "\u202e" not in out


def test_fifo_output_refused(tmp_path):
    if not hasattr(os, "mkfifo"):
        pytest.skip("no fifo")
    src = tmp_path / "a.csv"
    src.write_text("id\n1\n")
    fifo = tmp_path / "out.md"
    os.mkfifo(fifo)
    assert main([str(src), str(src), "--key", "id", "--report", str(fifo)]) == 2


def test_diffs_csv_has_bom(tmp_path):
    p = tmp_path / "a.csv"
    p.write_text("id,city\n1,قاهرة\n", encoding="utf-8")
    q = tmp_path / "b.csv"
    q.write_text("id,city\n1,جيزة\n", encoding="utf-8")
    out = tmp_path / "diffs.csv"
    main([str(p), str(q), "--key", "id", "--diffs", str(out)])
    assert out.read_bytes().startswith(b"\xef\xbb\xbf")
