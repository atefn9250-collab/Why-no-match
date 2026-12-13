from pathlib import Path

from why_no_match.cli import main

EXAMPLES = Path(__file__).parent.parent / "examples"


def test_cli_reports_and_exit_code(tmp_path, capsys):
    report = tmp_path / "report.md"
    html = tmp_path / "report.html"
    fixed = tmp_path / "fixed.csv"
    code = main([
        str(EXAMPLES / "orders_old.csv"), str(EXAMPLES / "orders_new.csv"),
        "--key", "order_id", "--amount", "amount",
        "--report", str(report), "--html", str(html), "--fixed-keys", str(fixed),
    ])
    out = capsys.readouterr().out
    assert code == 1  # files differ
    assert "bridge closes exactly" in out
    assert report.exists() and "Why don't these match?" in report.read_text()
    assert html.exists()
    assert "A-3" in fixed.read_text()


def test_cli_identical_files_exit_zero(capsys):
    code = main([str(EXAMPLES / "orders_old.csv"), str(EXAMPLES / "orders_old.csv"),
                 "--key", "order_id"])
    assert code == 0
