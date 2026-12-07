"""
Balance sheet data tests: every reasonableness check passes on the demo extracts, and the checks
catch the ledger errors raised in review (receivables aged 0-30 days above October sales).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.argv = sys.argv[:1]
import fai_bs_checks as bc  # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"
FILES = ["DDF_1100_ERP_Extract_FY2026_P10.xlsx", "MSF_1200_ERP_Extract_FY2026_P10.xlsx",
         "MSF_1200_ERP_Extract_FY2026_P10_v2.xlsx"]
RAW = {f: bc.load(DATA / f) for f in FILES}
results = []


def case(name, kind="Standard"):
    def deco(fn):
        try:
            fn()
            results.append((kind, name, "PASS", ""))
        except Exception as e:  # noqa: BLE001
            results.append((kind, name, "FAIL", f"{type(e).__name__}: {e}"))
        return fn
    return deco


def failed(raw):
    return [c["check"] for c in bc.run(raw) if not c["ok"]]


for f in FILES:
    @case(f"All reasonableness checks pass: {f}")
    def _(f=f):
        assert not failed(RAW[f]), failed(RAW[f])


@case("Review 7 Dec: receivables 0-30 days above October sales are caught", "Challenging")
def _():
    raw = dict(RAW[FILES[0]])
    ar = raw["AR_AGEING"].copy()
    ar.loc[0, "CURRENT_0_30_AED"] += 2_000_000
    ar.loc[0, "BALANCE_AED"] += 2_000_000
    raw["AR_AGEING"] = ar
    assert "Receivables 0-30 days vs October sales" in failed(raw)


@case("Payables 31-60 days above September purchases are caught", "Challenging")
def _():
    raw = dict(RAW[FILES[1]])
    ap = raw["AP_AGEING"].copy()
    ap.loc[0, "DAYS_31_60_AED"] += 3_500_000
    ap.loc[0, "BALANCE_AED"] += 3_500_000
    raw["AP_AGEING"] = ap
    assert "Payables 31-60 days vs September purchases" in failed(raw)


@case("A ledger row whose buckets do not add to its balance is caught", "Challenging")
def _():
    raw = dict(RAW[FILES[0]])
    ar = raw["AR_AGEING"].copy()
    ar.loc[2, "BALANCE_AED"] += 10_000
    raw["AR_AGEING"] = ar
    assert any(c.startswith("Receivables buckets add up") for c in failed(raw))


@case("Emirati share is between 20% and 25% in each company and the group", "Standard")
def _():
    em = tot = 0
    for f in FILES[:2]:
        hc = RAW[f]["HEADCOUNT_NATIONALITY"]
        assert 0.20 < hc.EMIRATI.sum() / hc.TOTAL.sum() < 0.25
        em, tot = em + hc.EMIRATI.sum(), tot + hc.TOTAL.sum()
    assert 0.20 < em / tot < 0.25


@case("Mirage Sips v1 and v2 close with the same cash (misposting only moves the 45k)", "Standard")
def _():
    c = [RAW[f]["BS_BALANCES"].query("BS_LINE == 'Cash and bank'")["BALANCE_2026-10-31"].sum() for f in FILES[1:]]
    assert abs(c[0] - c[1]) < 0.01, c


if __name__ == "__main__":
    w = max(len(r[1]) for r in results)
    for kind, name, status, detail in results:
        print(f"[{status}] {kind:<11} {name:<{w}} {detail}")
    n_pass = sum(r[2] == "PASS" for r in results)
    print(f"\n{n_pass}/{len(results)} passed")
    Path("out").mkdir(exist_ok=True)
    Path("out/test_log_bs_data.json").write_text(json.dumps(
        [dict(zip(["type", "case", "result", "detail"], r)) for r in results], indent=2))
