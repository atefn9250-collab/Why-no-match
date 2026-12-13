"""Regression tests for the second audit (AUDIT_REPORT_2.md)."""
import os

import pytest

from why_no_match import compare
from why_no_match.cli import main
from why_no_match.core import Table, read_table
from why_no_match.report import render_html, render_markdown, render_text


def write(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return str(path)


COMPOSITE_OLD = "branch,invoice,amount\nNorth,INV-1,100\nNorth,INV-2,200\nSouth,INV-1,300\n"
COMPOSITE_NEW = "branch,invoice,amount\nNorth,INV-1,100\nNorth,INV-2,250\nSouth,INV-1,300\n"


# --- 1. documented --key branch,invoice comma form -------------------------

def test_cli_composite_key_comma_form(tmp_path, capsys):
    old = write(tmp_path, "old.csv", COMPOSITE_OLD)
    new = write(tmp_path, "new.csv", COMPOSITE_NEW)
    code = main([old, new, "--key", "branch,invoice", "--amount", "amount"])
    out = capsys.readouterr().out
    assert code == 1
    assert "key: branch, invoice" in out
    assert "North | INV-2" in out  # the one changed composite key


def test_cli_composite_key_repeated_and_mixed_forms(tmp_path, capsys):
    old = write(tmp_path, "old.csv", COMPOSITE_OLD)
    for key_args in (["--key", "branch", "--key", "invoice"],
                     ["--key", "branch, invoice"],          # spaces tolerated
                     ["--key", "branch", "--key", "invoice"]):
        code = main([old, old, *key_args])
        capsys.readouterr()
        assert code == 0, key_args


@pytest.mark.parametrize("bad", ["branch,", ",invoice", "branch,,invoice", ",", ""])
def test_cli_composite_key_empty_part_is_clear_error(tmp_path, capsys, bad):
    old = write(tmp_path, "old.csv", COMPOSITE_OLD)
    code = main([old, old, "--key", bad])
    captured = capsys.readouterr()
    assert code == 2
    assert "empty column name in --key" in captured.err


# --- 3. mixed currencies ----------------------------------------------------

def table(rows, path="t.csv"):
    return Table(path, ["id", "amount"], rows)


def test_mixed_currency_across_files_warns():
    old = table([{"id": "A", "amount": "$100"}])
    new = table([{"id": "A", "amount": "€100"}])
    result = compare(old, new, key="id", amount_columns=["amount"])
    assert result.bridges[0].mixed_currency
    assert result.bridges[0].currencies == ["EUR", "USD"]
    assert any("mixed currencies" in w for w in result.warnings)
    for rendered in (render_text(result, "o", "n"),
                     render_markdown(result, "o", "n"),
                     render_html(result, "o", "n")):
        assert "WARNING" in rendered and "mixed currencies" in rendered


def test_mixed_currency_within_one_file_warns_even_when_swapped():
    # $/€ swapped between rows: totals look identical, still not one unit.
    old = table([{"id": "A", "amount": "$100"}, {"id": "B", "amount": "€100"}])
    new = table([{"id": "A", "amount": "€100"}, {"id": "B", "amount": "$100"}])
    result = compare(old, new, key="id", amount_columns=["amount"])
    assert result.bridges[0].delta == 0
    assert result.bridges[0].mixed_currency
    assert any("mixed currencies" in w for w in result.warnings)


def test_single_currency_and_no_currency_do_not_warn():
    for old_amt, new_amt in [("$100", "100 USD"), ("100 EGP", "EGP 120"),
                             ("100", "120"), ("$100", "120")]:
        result = compare(table([{"id": "A", "amount": old_amt}]),
                         table([{"id": "A", "amount": new_amt}]),
                         key="id", amount_columns=["amount"])
        assert not result.bridges[0].mixed_currency, (old_amt, new_amt)
        assert not any("mixed currencies" in w for w in result.warnings)


# --- 4. Markdown escaping ---------------------------------------------------

def test_markdown_escapes_html_pipe_and_newline():
    evil = "<script>alert(1)</script>"
    old = Table("o.csv", ["id", "note"],
                [{"id": evil, "note": "a|b\nc"}, {"id": "gone|x", "note": "n"}])
    new = Table("n.csv", ["id", "note"],
                [{"id": evil, "note": "changed|v\n2"}])
    md = render_markdown(compare(old, new, key="id"), "o<x>.csv", "n.csv")
    assert "<script>" not in md
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in md
    assert "a\\|b c" in md or "changed\\|v 2" in md
    # No table row is split by an embedded newline or raw pipe.
    for line in md.splitlines():
        if line.startswith("|") and "---" not in line:
            assert line.count("|") - line.count("\\|") in (3, 5, 6), line


# --- 5. conflicting output paths ---------------------------------------------

def test_conflicting_outputs_rejected_before_writing(tmp_path, capsys):
    old = write(tmp_path, "old.csv", "id,amount\nA,1\n")
    new = write(tmp_path, "new.csv", "id,amount\nA,2\n")
    out = tmp_path / "out.txt"
    code = main([old, new, "--key", "id", "--report", str(out),
                 "--diffs", str(out)])
    captured = capsys.readouterr()
    assert code == 2
    assert "same output file" in captured.err
    assert not out.exists()          # nothing written
    assert "Why don't" not in captured.out  # nothing printed first


def test_conflicting_outputs_via_symlink_and_fixed_keys(tmp_path, capsys):
    old = write(tmp_path, "old.csv", "id,amount\nA,1\n")
    new = write(tmp_path, "new.csv", "id,amount\nA,2\n")
    real = tmp_path / "real.md"
    real.write_text("keep me")
    link = tmp_path / "link.csv"
    os.symlink(real, link)
    code = main([old, new, "--key", "id", "--report", str(real),
                 "--fixed-keys", str(link)])
    captured = capsys.readouterr()
    assert code == 2 and "same output file" in captured.err
    assert real.read_text() == "keep me"


def test_output_overwriting_input_still_rejected(tmp_path, capsys):
    old = write(tmp_path, "old.csv", "id,amount\nA,1\n")
    code = main([old, old, "--key", "id", "--diffs", old])
    assert code == 2
    assert "Refusing to overwrite input" in capsys.readouterr().err


# --- 6. loose flags ----------------------------------------------------------

def test_negative_limit_is_clear_error(tmp_path, capsys):
    old = write(tmp_path, "old.csv", "id,amount\nA,1\n")
    with pytest.raises(SystemExit) as excinfo:
        main([old, old, "--key", "id", "--limit", "-5"])
    assert excinfo.value.code == 2
    assert "--limit" in capsys.readouterr().err


def test_limit_zero_means_all(tmp_path, capsys):
    old = write(tmp_path, "old.csv", "id,amount\nA,1\nB,2\n")
    new = write(tmp_path, "new.csv", "id,amount\nA,9\nB,9\n")
    assert main([old, new, "--key", "id", "--limit", "0"]) == 1
    assert capsys.readouterr().out.count("amount:") == 2


def test_duplicate_amount_deduplicated(tmp_path, capsys):
    old = write(tmp_path, "old.csv", "id,amount\nA,1\n")
    new = write(tmp_path, "new.csv", "id,amount\nA,2\n")
    code = main([old, new, "--key", "id",
                 "--amount", "amount", "--amount", "amount"])
    out = capsys.readouterr().out
    assert code == 1
    assert out.count("Totals bridge for 'amount'") == 1
    result = compare(table([{"id": "A", "amount": "1"}]),
                     table([{"id": "A", "amount": "2"}]),
                     key="id", amount_columns=["amount", "amount"])
    assert len(result.bridges) == 1


# --- 6b. partial audit-1 items ----------------------------------------------

def test_nul_byte_file_gives_clear_corrupt_error(tmp_path):
    path = tmp_path / "nul.csv"
    path.write_bytes(b"id,amount\nA,100\nB,2\x0000\n")
    with pytest.raises(ValueError, match="NUL bytes and looks corrupt"):
        read_table(path)


def test_utf16_without_bom_still_detected(tmp_path):
    path = tmp_path / "u16.csv"
    path.write_bytes("id,amount\nA,100\n".encode("utf-16-le"))
    assert read_table(path).rows == [{"id": "A", "amount": "100"}]


def test_bad_report_path_errors_before_printing(tmp_path, capsys):
    old = write(tmp_path, "old.csv", "id,amount\nA,1\n")
    bad = tmp_path / "no-such-dir" / "report.md"
    code = main([old, old, "--key", "id", "--report", str(bad)])
    captured = capsys.readouterr()
    assert code == 2
    assert "does not exist" in captured.err
    assert captured.out == ""  # text report not printed before the error
