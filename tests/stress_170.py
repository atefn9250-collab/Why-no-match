"""180-case stress harness for why-no-match.

Run:  python tests/stress_170.py
Writes tests/STRESS_REPORT.md and exits non-zero if any case fails.

Real datasets (downloaded 2026-12-13, public, no login):
- tips.csv       https://raw.githubusercontent.com/plotly/datasets/master/tips.csv
- titanic.csv    https://raw.githubusercontent.com/mwaskom/seaborn-data/master/titanic.csv
- gapminder.csv  https://raw.githubusercontent.com/plotly/datasets/master/gapminderDataFiveYear.csv
- population.csv https://raw.githubusercontent.com/datasets/population/master/data/population.csv
- iris.csv       https://raw.githubusercontent.com/mwaskom/seaborn-data/master/iris.csv

Each real dataset gets a synthetic unique key R00000... (documented, since
the source files have no unique id column) and its real numeric column as
the amount. 20 documented mutations per dataset = 100 cases, plus 70
seeded generated cases + 10 external-review cases = 180 exactly.
Cases build Table objects directly; file reading is covered by pytest.
"""
from __future__ import annotations

import csv
import random
import re
import sys
import unicodedata
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))
from why_no_match.core import Table, compare  # noqa: E402

DATA = Path(__file__).parent / "data"
RESULTS: list[tuple[str, bool, str]] = []


def ident(v):
    if v is None:
        return ("null", "")
    if isinstance(v, bool):
        return ("bool", str(v).lower())
    if isinstance(v, (int, float, Decimal)):
        return ("num", format(Decimal(str(v)).normalize(), "f"))
    return ("str", str(v))


def dec(v):
    """Oracle amount parsing: thousands commas, decimal comma, no inf/nan."""
    if v is None or isinstance(v, bool):
        return None
    text = str(v).strip()
    percent = text.endswith("%")
    if percent:
        text = text[:-1].strip()
    if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", text):
        text = text.replace(",", "")
    elif re.fullmatch(r"-?\d{1,3}(\.\d{3})+,\d+", text):
        text = text.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"-?\d+,\d+", text):
        text = text.replace(",", ".")
    elif "," in text:
        return None
    try:
        result = Decimal(text)
    except InvalidOperation:
        return None
    if not result.is_finite():
        return None
    if percent:
        sign, digits, exp = result.as_tuple()
        result = Decimal((sign, digits, exp - 2))
    return result


def oracle(old_rows, new_rows):
    """Independent brute-force expectations."""
    old_keys = Counter(ident(r["id"]) for r in old_rows)
    new_keys = Counter(ident(r["id"]) for r in new_rows)
    matched = set(old_keys) & set(new_keys)
    inner = sum(old_keys[k] * new_keys[k] for k in matched)
    left_unmatched = sum(c for k, c in old_keys.items() if k not in matched)
    measure_before = sum((dec(r["amount"]) or Decimal(0)) for r in old_rows)
    measure_after = Decimal(0)
    for r in old_rows:
        k = ident(r["id"])
        if k in matched:
            measure_after += (dec(r["amount"]) or Decimal(0)) * new_keys[k]
    return {
        "matched": len(matched),
        "added": len(set(new_keys) - set(old_keys)),
        "removed": len(set(old_keys) - set(new_keys)),
        "inner": inner,
        "left_join": inner + left_unmatched,
        "old_total": measure_before,
        "new_total": sum((dec(r["amount"]) or Decimal(0)) for r in new_rows),
        "measure_after": measure_after,
    }


def run_case(name, old_rows, new_rows, expect_reason=None, expect_changed=None):
    errors = []
    try:
        old = Table("old", ["id", "amount"], [dict(r) for r in old_rows])
        new = Table("new", ["id", "amount"], [dict(r) for r in new_rows])
        res = compare(old, new, key="id", amount_columns=["amount"])
        exp = oracle(old_rows, new_rows)
        bridge = res.bridges[0]
        checks = [
            (len(res.matched_keys) == exp["matched"], f"matched {len(res.matched_keys)}!={exp['matched']}"),
            (len(res.added_keys) == exp["added"], f"added {len(res.added_keys)}!={exp['added']}"),
            (len(res.removed_keys) == exp["removed"], f"removed {len(res.removed_keys)}!={exp['removed']}"),
            (bridge.closes, "bridge does not close"),
            (bridge.old_total == exp["old_total"], f"old_total {bridge.old_total}!={exp['old_total']}"),
            (bridge.new_total == exp["new_total"], f"new_total {bridge.new_total}!={exp['new_total']}"),
            (res.join_check.inner_join_rows == exp["inner"], "inner join rows wrong"),
            (res.join_check.left_join_rows == exp["left_join"], "left join rows wrong"),
            (res.join_check.measure_after_inner_join == exp["measure_after"], "join measure wrong"),
            (len(res.diagnoses) == exp["added"] + exp["removed"], "diagnosis count wrong"),
        ]
        if expect_reason:
            reasons = {d.reason for d in res.diagnoses}
            wanted = expect_reason if isinstance(expect_reason, tuple) else (expect_reason,)
            checks.append((any(w in reasons for w in wanted),
                           f"reason {wanted} not in {reasons}"))
        if expect_changed is not None:
            checks.append((len(res.changed) == expect_changed,
                           f"changed {len(res.changed)}!={expect_changed}"))
        errors = [msg for ok, msg in checks if not ok]
    except Exception as exc:  # noqa: BLE001
        errors = [f"{type(exc).__name__}: {exc}"]
    RESULTS.append((name, not errors, "; ".join(errors)))


def load_real(fname, amount_col, limit):
    with (DATA / fname).open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))[:limit]
    out = []
    for i, r in enumerate(rows):
        amt = r[amount_col]
        if amt in (None, ""):
            amt = "0"
        out.append({"id": f"R{i:05d}", "amount": amt})
    return out


def clone(rows):
    return [dict(r) for r in rows]


def real_cases():
    datasets = [
        ("tips", "tips.csv", "total_bill", 244),
        ("titanic", "titanic.csv", "fare", 891),
        ("gapminder", "gapminder.csv", "pop", 500),
        ("population", "population.csv", "Value", 500),
        ("iris", "iris.csv", "sepal_length", 150),
    ]
    for name, fname, col, limit in datasets:
        base = load_real(fname, col, limit)
        n = len(base)

        def case(variant, new_rows, **kw):
            run_case(f"{name}:{variant}", base, new_rows, **kw)

        case("identical", clone(base), expect_changed=0)
        r = clone(base); r += [{"id": f"NEW{i}", "amount": str(i * 7)} for i in range(5)]
        case("add-5", r)
        case("remove-5", clone(base)[:-5])
        r = clone(base)
        for i in range(0, n, 37):
            r[i]["amount"] = str((dec(r[i]["amount"]) or 0) + Decimal("3.25"))
        case("change-amounts", r)
        r = clone(base)[3:] + [{"id": "NEWX", "amount": "99"}]
        r[0]["amount"] = str((dec(r[0]["amount"]) or 0) + 10)
        case("add-remove-change", r)
        r = clone(base); r[1]["id"] += " "
        case("trailing-space", r, expect_reason="extra-whitespace")
        r = clone(base); r[2]["id"] += "\u00a0"
        case("nbsp", r, expect_reason="invisible-character")
        r = clone(base); r[3]["id"] = r[3]["id"][:2] + "\u200b" + r[3]["id"][2:]
        case("zwsp", r, expect_reason="invisible-character")
        r = clone(base); r[4]["id"] = r[4]["id"].lower()
        case("case", r, expect_reason="case-difference")
        r = clone(base); r[5]["id"] = "00" + r[5]["id"][1:]
        # R00005 -> 0000005 style numeric-looking key vs R-key: not leading zeros;
        # use a dedicated numeric-key slice instead below via generated cases.
        case("key-replaced", r, expect_reason="not-present")
        r = clone(base); r += [dict(base[0]), dict(base[0]), dict(base[1])]
        case("duplicate-new-fanout", r)
        r = clone(base); r.reverse()
        case("shuffled", r, expect_changed=0)
        r = clone(base)
        for i in range(0, n, 53):
            r[i]["amount"] = ""
        case("blank-amounts", r)
        r = clone(base)
        for i in range(0, n, 61):
            r[i]["amount"] = "n/a"
        case("non-numeric-amounts", r)
        r = clone(base)
        for i in range(0, n, 43):
            r[i]["amount"] = str(-(dec(r[i]["amount"]) or 0))
        case("negative-amounts", r)
        r = clone(base); r[6]["id"] = "caf\u00e9-" + r[6]["id"]
        old2 = clone(base); old2[6]["id"] = "cafe\u0301-" + base[6]["id"]
        run_case(f"{name}:unicode-nfd", old2, r, expect_reason="unicode-normalization")
        r = clone(base); r[7]["id"] = r[7]["id"][:1] + "  " + r[7]["id"][1:]
        old3 = clone(base); old3[7]["id"] = base[7]["id"][:1] + " " + base[7]["id"][1:]
        run_case(f"{name}:internal-whitespace", old3, r, expect_reason="internal-whitespace")
        r = clone(base)
        for i in range(10):
            r[i]["amount"] = f"{(dec(r[i]['amount']) or 0):,.2f}"
        case("comma-formatted-amounts", r)
        r = clone(base)[: max(1, n // 2)]
        case("half-removed", r)
        r = clone(base) + clone(base)[:20]
        case("duplicate-block-20", r)


def generated_cases():
    for seed in range(70):
        rng = random.Random(10_000 + seed)
        n = rng.randint(1, 60)
        style = seed % 7
        old = []
        for i in range(n):
            if style == 0:
                key = f"{i:05d}"            # leading-zero numeric text
            elif style == 1:
                key = i                     # numeric keys
            elif style == 2:
                key = f"Key-{i % max(2, n // 3)}"  # duplicates
            else:
                key = f"K{i}"
            old.append({"id": key, "amount": str(rng.randint(-500, 5000))})
        new = clone(old)
        expect_reason = None
        action = seed % 10
        if action == 0 and new:
            new = new[:-1]
        elif action == 1:
            new.append({"id": "ADDED", "amount": "123"})
        elif action == 2 and new:
            new[0]["amount"] = str(int(new[0]["amount"]) + 77)
        elif action == 3 and new:
            new[0]["id"] = str(new[0]["id"]) + "\t"
            expect_reason = "invisible-character"
        elif action == 4 and new:
            new[0]["id"] = str(new[0]["id"]).swapcase()
            if new[0]["id"] != str(old[0]["id"]):
                expect_reason = "case-difference"
        elif action == 5 and new:
            # text vs number flip
            new[0]["id"] = int(old[0]["id"]) if str(old[0]["id"]).isdigit() else str(old[0]["id"])
            if ident(new[0]["id"]) != ident(old[0]["id"]):
                expect_reason = ("text-vs-number", "leading-zeros")
        elif action == 6:
            new += clone(old)[:5]
        elif action == 7 and new:
            new[0]["id"] = "\ufeff" + str(new[0]["id"])
            expect_reason = "invisible-character"
        elif action == 8:
            rng.shuffle(new)
        elif action == 9 and len(new) > 2:
            new = new[2:] + [{"id": "ZZZ", "amount": "-40"}]
            new[0]["amount"] = "1,000"
        run_case(f"generated:seed-{seed}", old, new, expect_reason=expect_reason)


def review_cases():
    # External-review claims, verified on the real code before fixing.
    run_case("review:decimal-comma", [{"id": "a", "amount": "1,5"}],
             [{"id": "a", "amount": "2,5"}])
    run_case("review:thousands", [{"id": "a", "amount": "1,000"}],
             [{"id": "a", "amount": "2,000"}])
    run_case("review:blank-amount", [{"id": "a", "amount": None}],
             [{"id": "a", "amount": 5}])
    run_case("review:infinity-amount", [{"id": "a", "amount": "Infinity"}],
             [{"id": "a", "amount": "Infinity"}])
    run_case("review:nan-amount", [{"id": "a", "amount": "NaN"}],
             [{"id": "a", "amount": 3}])
    run_case("review:join-mixing",
             [{"id": "a", "amount": 100}, {"id": "gone", "amount": 50}],
             [{"id": "a", "amount": 0}] * 3)
    run_case("review:formula-key", [{"id": "=2+5", "amount": 1}],
             [{"id": "=2+5 ", "amount": 1}], expect_reason="extra-whitespace")
    run_case("review:null-vs-empty", [{"id": None, "amount": 1}],
             [{"id": "", "amount": 1}], expect_reason="empty-vs-null")
    run_case("review:many-unmatched",
             [{"id": f"O{i}", "amount": 1} for i in range(400)],
             [{"id": f"N{i}", "amount": 1} for i in range(400)])
    run_case("review:european-amount", [{"id": "a", "amount": "1.234,56"}],
             [{"id": "a", "amount": "1.234,56"}])


def main():
    real_cases()
    generated_cases()
    review_cases()
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    lines = [
        "# why-no-match stress report",
        "",
        f"Cases: {len(RESULTS)}  Passed: {passed}  Failed: {len(RESULTS) - passed}",
        "",
        "Real datasets: tips (plotly/datasets), titanic + iris (mwaskom/seaborn-data),",
        "gapminder (plotly/datasets), population (datasets/population) — see stress_170.py header.",
        "100 real-data mutation cases + 70 seeded generated + 10 external-review cases.",
        "",
    ]
    for name, ok, err in RESULTS:
        lines.append(f"- {'PASS' if ok else 'FAIL'} {name}" + (f" — {err}" if err else ""))
    (Path(__file__).parent / "STRESS_REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{passed}/{len(RESULTS)} passed")
    for name, ok, err in RESULTS:
        if not ok:
            print("FAIL", name, err)
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
