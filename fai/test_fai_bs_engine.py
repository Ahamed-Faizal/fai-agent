"""
Balance sheet engine tests: checks, statement, cash flow, working-capital days, top 5 lists,
near-expiry value at risk, headcount and rule-based decisions. Figures recomputed by hand where it matters.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path

import openpyxl

sys.argv = sys.argv[:1]
import fai_bs_engine as bse  # noqa: E402
import fai_sub_engine as eng  # noqa: E402

DATA = Path(__file__).resolve().parent.parent / "data"
DDF = DATA / "DDF_1100_ERP_Extract_FY2026_P10.xlsx"
MSF1 = DATA / "MSF_1200_ERP_Extract_FY2026_P10.xlsx"
MSF2 = DATA / "MSF_1200_ERP_Extract_FY2026_P10_v2.xlsx"
RUN = {p.name: eng.run(p) for p in (DDF, MSF1, MSF2)}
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


def raw(p=DDF):
    return eng.load_extract(p)


def bs_checks(d):
    return {c["id"]: c["status"] for c in bse.validate(d, 10)}


def edited_copy(src, edit):
    tmp = Path(tempfile.mkdtemp()) / src.name
    shutil.copy(src, tmp)
    wb = openpyxl.load_workbook(tmp)
    edit(wb)
    wb.save(tmp)
    return tmp


for p in (DDF, MSF1, MSF2):
    @case(f"All 15 balance sheet checks pass and the run is not blocked: {p.name}")
    def _(p=p):
        r = RUN[p.name]
        bs = [c for c in r["validation"] if str(c["id"]).startswith("BS-")]
        assert len(bs) == 15 and all(c["status"] == "PASS" for c in bs), [c for c in bs if c["status"] != "PASS"]
        assert r["header"]["status"] == "Draft"


@case("A P&L-only extract still runs (balance sheet sheets are optional)", "Standard")
def _():
    def drop(wb):
        for s in bse.BS_SHEETS:
            del wb[s]
    r = eng.run(edited_copy(DDF, drop))
    assert r["header"]["status"] == "Draft" and r["balance_sheet"] is None
    assert not any(str(c["id"]).startswith("BS-") for c in r["validation"])


@case("An out-of-balance closing balance sheet blocks the run", "Challenging")
def _():
    def edit(wb):
        ws = wb["BS_BALANCES"]
        ws.cell(2, 7).value = ws.cell(2, 7).value + 10_000
    r = eng.run(edited_copy(DDF, edit))
    st = {c["id"]: c["status"] for c in r["validation"]}
    assert st["BS-2"] == "FAIL" and st["BS-12"] == "FAIL" and r["header"]["status"] == "Blocked - data issues"
    assert "balance_sheet" not in r


@case("Review 7 Dec: a ledger that ties but ages 0-30 days above October sales is blocked", "Challenging")
def _():
    d = raw()
    ar = d["AR_AGEING"].copy()
    ar.loc[0, ["CURRENT_0_30_AED", "BALANCE_AED"]] += 1_000_000
    d["AR_AGEING"] = ar
    bs = d["BS_BALANCES"].copy()        # book it on the balance sheet too, against cash, so every tie-out passes
    c = [x for x in bs.columns if x.startswith("BALANCE_")][-1]
    bs.loc[bs.BS_LINE == "Trade receivables", c] += 1_000_000
    i = bs.index[bs.BS_LINE == "Cash and bank"][0]
    bs.loc[i, c] -= 1_000_000
    d["BS_BALANCES"] = bs
    st = bs_checks(d)
    assert st["BS-4"] == "PASS" and st["BS-2"] == "PASS" and st["BS-13"] == "FAIL", st


@case("Profit for the period that differs from the P&L fails BS-3", "Challenging")
def _():
    d = raw()
    bs = d["BS_BALANCES"].copy()
    c = [x for x in bs.columns if x.startswith("BALANCE_")][-1]
    bs.loc[bs.BS_LINE == "Profit for the period", c] -= 5_000
    bs.loc[bs.BS_LINE == "Retained earnings", c] += 5_000
    d["BS_BALANCES"] = bs
    st = bs_checks(d)
    assert st["BS-3"] == "FAIL" and st["BS-2"] == "PASS"


@case("Too much stock of one product is a warning, not a block", "Challenging")
def _():
    d = raw()
    b = d["INVENTORY_BATCHES"].copy()
    i = b.index[b.SKU_CODE == "DDF-4003"][0]
    b.loc[i, "VALUE_AED"] += 900_000
    d["INVENTORY_BATCHES"] = b
    bs = d["BS_BALANCES"].copy()
    c = [x for x in bs.columns if x.startswith("BALANCE_")][-1]
    bs.loc[bs.BS_LINE == "Inventory", c] += 900_000
    bs.loc[bs.index[bs.BS_LINE == "Cash and bank"][0], c] -= 900_000
    d["BS_BALANCES"] = bs
    st = bs_checks(d)
    assert st["BS-15"] == "WARN" and st["BS-6"] == "PASS"


@case("Cash flow: operating profit + depreciation + EOSB - working capital = cash from operations", "Standard")
def _():
    cf = RUN[DDF.name]["balance_sheet"]["cash_flow"]
    assert abs(sum(x["amount"] for x in cf["operating"]) - cf["cash_from_operations"]) < 0.02
    assert abs(cf["cash_from_operations"] - 648_000 - 3_000_000 - cf["cash_movement"]) < 0.02
    assert abs(cf["difference"]) < 0.01


@case("Working-capital days recomputed by hand (YTD x 304, opening FY2025 x 365)", "Standard")
def _():
    r = RUN[DDF.name]
    b, p = r["balance_sheet"], r["pnl_summary"]
    lines = {x["line"]: x for x in b["statement"]["lines"]}
    rec = lines["Trade receivables"]["close"] + lines["Intercompany receivables"]["close"]
    assert b["days_in_period"] == 304
    w = b["working_capital_days"]
    assert w["close"]["dso"] == round(rec / p["revenue"]["actual"] * 304)
    assert w["close"]["dio"] == round(lines["Inventory"]["close"] / p["cogs"]["actual"] * 304)
    assert w["open"]["dso"] == round(lines["Trade receivables"]["open"] / 105_900_000 * 365 +
                                     lines["Intercompany receivables"]["open"] / 105_900_000 * 365)
    # MIS review 9 Dec: the cycle is built from the rounded days so the table adds up (50 + 68 - 50 = 68)
    assert w["close"]["ccc"] == w["close"]["dso"] + w["close"]["dio"] - w["close"]["dpo"] == 68
    assert w["open"]["ccc"] == w["open"]["dso"] + w["open"]["dio"] - w["open"]["dpo"]


@case("Top 5 receivables and payables exclude the 'Other ...' bucket and add up their ageing", "Standard")
def _():
    b = RUN[DDF.name]["balance_sheet"]
    for side in ("receivables", "payables"):
        top = b[side]["top"]
        assert len(top) == 5 and not any(x["name"].startswith("Other ") for x in top)
        assert all(abs(sum(x["ageing"].values()) - x["balance"]) < 0.02 for x in top)
        assert top == sorted(top, key=lambda x: -x["balance"])
    assert b["receivables"]["top"][0]["name"] == "Saffron Bay Hypermarkets"


@case("Near expiry: value at risk = stock not sold before expiry at the YTD daily rate (pasta by hand)", "Standard")
def _():
    r = RUN[DDF.name]
    exp = r["balance_sheet"]["near_expiry"]
    pasta = next(x for x in exp["top"] if x["sku"] == "DDF-5001")
    sku = next(s for s in r["revenue_by_sku"] if s["sku_code"] == "DDF-5001")
    daily = sku["cogs"]["actual"] / 304
    assert abs(pasta["at_risk"] - (pasta["value"] - daily * pasta["days_left"])) < 0.05
    assert all(x["days_left"] <= 90 for x in exp["top"]) and len(exp["top"]) <= 5


@case("Headcount: Emirati share 21.8% (Dune & Date) and 22.9% (Mirage Sips)", "Standard")
def _():
    assert RUN[DDF.name]["balance_sheet"]["headcount"]["emirati_pct"] == 21.8
    assert RUN[MSF2.name]["balance_sheet"]["headcount"]["emirati_pct"] == 22.9


@case("Decisions come from rules: over-90 receivables and stock at risk", "Standard")
def _():
    ddf = {c["id"]: c for c in RUN[DDF.name]["balance_sheet"]["decision_candidates"]}
    msf = {c["id"]: c for c in RUN[MSF2.name]["balance_sheet"]["decision_candidates"]}
    assert "Saffron Bay" in ddf["AR90"]["item"] and "Swift Stop" in msf["AR90"]["item"]
    assert "Pomegranate" in msf["EXP"]["item"] and "Durum Pasta" in ddf["EXP"]["item"]
    assert "Gift Tray" not in ddf["EXP"]["item"]      # sells through before expiry: listed, not a decision


@case("Mirage Sips v1 and v2 give the same balance sheet dashboard", "Standard")
def _():
    a, b = (RUN[p.name]["balance_sheet"]["dashboard"] for p in (MSF1, MSF2))
    assert a["cash"] == b["cash"] and a["trade_receivables"] == b["trade_receivables"]


# ---------------------------------------------------------------- group and reports
import scenario_month_end as sc  # noqa: E402

_ddf, _msf, _rev, _emails, _ = sc.round1()
_msf2, _rev2, CONS = sc.round2(_ddf, _rev)
GBS = CONS["balance_sheet"]


@case("Group balance sheet: 4 checks pass and intercompany balances eliminate in full", "Standard")
def _():
    assert all(c["status"] == "PASS" for c in GBS["checks"]), GBS["checks"]
    lines = {x["line"] for x in GBS["statement"]["lines"]}
    assert not any("Intercompany" in x for x in lines)


@case("Group cash = subsidiaries + head office; receivables = subsidiaries (IC excluded)", "Standard")
def _():
    import fai_hq
    subs = [RUN[DDF.name], RUN[MSF2.name]]
    hq_cash = next(l for l in fai_hq.load()["balance_sheet"]["statement"]["lines"] if l["line"] == "Cash and bank")
    cash = sum(r["balance_sheet"]["dashboard"]["cash"]["close"] for r in subs) + hq_cash["close"]
    assert abs(GBS["dashboard"]["cash"]["close"] - cash) < 0.02
    tr = sum(r["balance_sheet"]["dashboard"]["trade_receivables"]["close"] for r in subs)
    assert abs(GBS["dashboard"]["trade_receivables"]["close"] - tr) < 0.02


@case("Group top customers merge across companies: Saffron Bay is one customer of both", "Standard")
def _():
    top = GBS["receivables"]["top"][0]
    sub = [x for r in (RUN[DDF.name], RUN[MSF2.name]) for x in r["balance_sheet"]["receivables"]["ledger"]
           if x["name"] == "Saffron Bay Hypermarkets"]
    assert top["name"] == "Saffron Bay Hypermarkets" and "," in top["entities"]
    assert abs(top["balance"] - sum(x["balance"] for x in sub)) < 0.02


@case("Reports: MIS and BRM include the balance sheet pages for a subsidiary and the group", "Standard")
def _():
    import fai_pipeline as P
    from pptx import Presentation
    out = Path(tempfile.mkdtemp())
    prep = P.prepare_sub(DDF, P.demo_assumptions(1100, 1), 1)
    com = P.sub_commentary(prep, demo=P.demo_commentary(1100, 1))
    files = P.render_sub(P.submit(prep, com["commentary"]), out, pdf=False)
    html = Path(files["mis_html"]).read_text()
    assert "Financial position and people at" in html and "Top 5 customers" in html and "Cash flow YTD" in html
    assert "Run " not in html and "Emiratisation" in html
    assert html.index("Headcount by nationality") < html.index("5 · Receivables")      # with payroll (page 4)
    assert html.index("Appendix A · Financial position") > html.index("5 · Receivables")
    assert html.index("Intercompany:") < html.index("4 · Operating costs")             # with revenue (page 3)
    titles = [sh.text_frame.text for sl in Presentation(files["brm_pptx"]).slides for sh in sl.shapes
              if sh.name == "Kicker"]
    for k in ("FINANCIAL POSITION", "APPENDIX · BALANCE SHEET & CASH FLOW", "RECEIVABLES & PAYABLES",
              "STOCK NEAR EXPIRY"):
        assert any(t.startswith(k) for t in titles), (k, titles)
    gcom = P.group_commentary(CONS, demo=P.demo_commentary(None))
    gfiles = P.render_group(CONS, gcom["commentary"], gcom.get("check", {}), _rev, _emails, out, pdf=False)
    gtitles = [sh.text_frame.text for sl in Presentation(gfiles["brm_pptx"]).slides for sh in sl.shapes
               if sh.name == "Kicker"]
    assert any(t.startswith("FINANCIAL POSITION | GROUP") for t in gtitles), gtitles
    assert "Saffron Bay Hypermarkets (both companies)" in Path(gfiles["mis_html"]).read_text()


@case("Group MIS review 10 Dec: tiles, Group CFO decisions, material G&A only, reasons in driver text", "Standard")
def _():
    import fai_pipeline as P
    import fai_grp_prompt as gp
    out = Path(tempfile.mkdtemp())
    gcom = P.group_commentary(CONS, demo=P.demo_commentary(None))
    html = Path(P.render_group(CONS, gcom["commentary"], gcom.get("check", {}), _rev, _emails, out,
                               pdf=False)["mis_html"]).read_text()
    assert html.index("Full-year outlook") < html.index("2. Profit and loss") < html.index("3. Full-year outlook")
    assert "Decisions for the Group CFO" in html and "All other G&amp;A accounts" in html
    assert "After AED 5.00m dividend" not in html and "Cash from operations AED" in html
    assert html.count('<section class="sec">') == html.count("</section>") >= 10
    drv = gp.build_payload(CONS)["drivers"]["revenue"][0]
    assert drv["fm_reason"] and drv["subsidiary_commentary"]
    assert "Ramadan" in gcom["commentary"]["sections"]["revenue_gp"]["drivers"][0]["text"]
    assert "RTD" not in html


@case("Head office: books balance, dividends and investment eliminate, group equity = head-office share capital",
      "Standard")
def _():
    import fai_hq
    hq = fai_hq.load()
    assert all(c["status"] == "PASS" for c in hq["checks"])
    assert any(c["id"] == "BS-G5" and c["status"] == "PASS" for c in GBS["checks"])
    L = {l["line"]: l for l in GBS["statement"]["lines"]}
    assert "Investment in subsidiaries" not in L and L["Share capital"]["close"] == 10_000_000
    assert L["Retained earnings"]["open"] == L["Retained earnings"]["close"]     # dividends stay inside the group
    assert GBS["cash_flow"]["financing"][0]["amount"] == 0 and abs(GBS["cash_flow"]["difference"]) < 0.01
    # group operating profit includes head-office costs, not its dividend income
    assert abs(L["Profit for the period"]["close"] - CONS["pnl"]["group"]["operating_result"]["actual"]) < 1
    assert CONS["pnl"]["entities"]["1000"]["operating_result"]["actual"] == -4_908_000


@case("Working-capital commentary: Claude's headlines replace the factual ones in the MIS and BRM view")
def _():
    import fai_bs_view
    import fai_pipeline as P
    bs = RUN[DDF.name]["balance_sheet"]
    com = P.demo_commentary(1100)
    v = fai_bs_view.view(bs, com)
    assert v["head"]["position"] == com["working_capital"]["position_title"]
    assert v["head"]["stock"].startswith("AED 54k of stock may expire unsold")
    assert fai_bs_view.view(bs, None)["head"]["position"].startswith("Cash up AED 1.36m")   # fallback: facts


@case("Working-capital check: wrong direction, invented days, long titles and a missing section fail", "Challenging")
def _():
    import fai_wc
    import fai_pipeline as P
    facts = fai_wc.payload(RUN[DDF.name]["balance_sheet"])
    good = P.demo_commentary(1100)["working_capital"]
    assert fai_wc.check(good, facts) == []
    rules = lambda w: {e["rule"] for e in fai_wc.check({**good, **w}, facts)}   # noqa: E731
    assert "direction" in rules({"position_title": "Cash down AED 1.36m to AED 6.58m"})
    assert "direction" in rules({"position_title": "Cash up AED 1.36m; the cash cycle is shorter at 68 days"})
    assert "number_not_in_data" in rules({"ledgers_title": "Saffron Bay owes AED 1.15m over 120 days"})
    assert "too_long" in rules({"cash_title": " ".join(["word"] * 18)})   # 14 words + 3 of slack
    assert "missing_section" in rules({"overview": ""})
    assert fai_wc.check(None, facts)[0]["rule"] == "missing_section"


@case("Working-capital commentary: a number not in the data fails the main checker", "Challenging")
def _():
    import fai_pipeline as P
    prep = P.prepare_sub(DDF, P.demo_assumptions(1100, 1), 1)
    com = P.demo_commentary(1100)
    com = {**com, "working_capital": {**com["working_capital"],
                                      "cash_title": "Operations generated AED 5.10m, 72% of operating profit"}}
    out = P.sub_commentary(prep, client=None, demo=com)
    assert out["status"] != "PASS"
    assert any(e["rule"] == "number_not_in_data" and "working_capital" in e["where"] for e in out["check"]["errors"])


@case("Live run 29 Dec (log 17): capex plus dividends is given by code, so Claude need not add them", "Standard")
def _():
    import fai_commentary_check as chk
    import fai_wc
    bs = RUN[MSF2.name]["balance_sheet"]
    cf = fai_wc.payload(bs)["cash_flow"]
    total = sum(x["amount"] for x in bs["cash_flow"]["investing"] + bs["cash_flow"]["financing"])
    assert cf["capex_and_dividends_total"] == fai_wc.amt(total)
    allowed = chk.allowed_numbers({"cash_flow": cf})
    unit = cf["capex_and_dividends_total"][-1]
    assert round(abs(total) / (1e6 if unit == "m" else 1e3), 2 if unit == "m" else 0) in allowed[unit]


if __name__ == "__main__":
    w = max(len(r[1]) for r in results)
    for kind, name, status, detail in results:
        print(f"[{status}] {kind:<11} {name:<{w}} {detail}")
    n_pass = sum(r[2] == "PASS" for r in results)
    print(f"\n{n_pass}/{len(results)} passed")
    Path("out").mkdir(exist_ok=True)
    Path("out/test_log_bs_engine.json").write_text(json.dumps(
        [dict(zip(["type", "case", "result", "detail"], r)) for r in results], indent=2))
