"""Test log for the FAI Sub. Agent calculation engine.

Standard cases check the engine against the expected results in the
Instruction Manual (section 9). Challenging cases corrupt a copy of the
extract and confirm the engine blocks the run instead of reporting.

Run:  python test_fai_sub_engine.py
"""
import json
import shutil
import tempfile
from pathlib import Path

from openpyxl import load_workbook

import fai_sub_engine as eng

DATA = Path(__file__).resolve().parent.parent / "data"
DDF = DATA / "DDF_1100_ERP_Extract_FY2026_P10.xlsx"
MSF = DATA / "MSF_1200_ERP_Extract_FY2026_P10.xlsx"

results = []


def case(name, kind):
    def deco(fn):
        try:
            fn()
            results.append((kind, name, "PASS", ""))
        except AssertionError as e:
            results.append((kind, name, "FAIL", str(e)))
        except Exception as e:  # unexpected crash counts as a failure
            results.append((kind, name, "FAIL", f"{type(e).__name__}: {e}"))
        return fn
    return deco


def corrupt(src, sheet, row, col, value):
    tmp = Path(tempfile.mkdtemp()) / src.name
    shutil.copy(src, tmp)
    wb = load_workbook(tmp)
    ws = wb[sheet]
    ws.cell(row, col).value = value
    wb.save(tmp)
    return tmp


R_DDF = eng.run(DDF)
R_MSF = eng.run(MSF)


# ------------------------------------------------------------ standard cases
@case("All 7 validation checks pass on both extracts", "Standard")
def _():
    for r in (R_DDF, R_MSF):
        bad = [c for c in r["validation"] if c["status"] != "PASS"]
        assert not bad, bad


@case("Revenue ties to sum of SKU lines (both entities)", "Standard")
def _():
    for r in (R_DDF, R_MSF):
        s = sum(x["revenue"]["actual"] for x in r["revenue_by_sku"])
        assert abs(s - r["pnl_summary"]["revenue"]["actual"]) < 1


@case("Price + volume + mix + new/lost = revenue variance", "Standard")
def _():
    for r in (R_DDF, R_MSF):
        b = sum(r["revenue_bridge_total"].values())
        assert abs(b - r["pnl_summary"]["revenue"]["variance"]) < 1, b


@case("GP bridge (price, unit cost, volume, new/lost) = GP variance", "Standard")
def _():
    for r in (R_DDF, R_MSF):
        b = sum(r["gp_bridge_total"].values())
        assert abs(b - r["pnl_summary"]["gross_profit"]["variance"]) < 5, b


@case("Operating result = GP - G&A - payroll", "Standard")
def _():
    for r in (R_DDF, R_MSF):
        p = r["pnl_summary"]
        calc = p["gross_profit"]["actual"] - p["ga_expenses"]["actual"] - p["payroll"]["actual"]
        assert abs(calc - p["operating_result"]["actual"]) < 1


@case("Materiality counts match the manual (Mirage Sips)", "Standard")
def _():
    d = R_MSF["drivers"]
    got = (d["revenue_by_sku"]["material_count"], d["ga_by_account"]["material_count"],
           d["payroll_by_dept"]["material_count"])
    assert got == (13, 4, 3), got


@case("Top-5 cap applied and ranked by absolute AED variance", "Standard")
def _():
    for r in (R_DDF, R_MSF):
        top = r["drivers"]["revenue_by_sku"]["top_drivers"]
        assert len(top) == eng.TOP_N == 5
        v = [abs(t["variance"]) for t in top]
        assert v == sorted(v, reverse=True)


@case("Unbudgeted and discontinued items always explained", "Standard")
def _():
    a = {x["id"] for x in R_DDF["always_explain"]}
    b = {x["id"] for x in R_MSF["always_explain"]}
    assert {"DDF-5001", "DDF-5002"} <= a, a
    assert {"MSB-5003", "71190"} <= b, b


@case("Borderline -5.0% Finance payroll judged on unrounded value", "Standard")
def _():
    fin = [x for x in R_DDF["payroll_by_dept"] if x["cost_center"] == "CC-FIN"][0]
    assert fin["variance_pct"] < -0.05 and fin["material"] is True


@case("Direction wording matches sign (no contradictions)", "Standard")
def _():
    for r in (R_DDF, R_MSF):
        for s in r["revenue_by_sku"]:
            v = s["revenue"]
            if v["variance"] > 0:
                assert v["position"] == "ahead of budget" and v["direction"] == "favourable"
            elif v["variance"] < 0:
                assert v["position"] == "behind budget" and v["direction"] == "adverse"
        for g in r["ga_by_account"]:
            if g["variance"] > 0:
                assert g["direction"] == "adverse"


@case("Local IC records reported as-is (gap is for FAI Grp. Agent)", "Standard")
def _():
    a = R_DDF["intercompany"][0]
    b = R_MSF["intercompany"][0]
    assert (a["ytd_amount"], a["open_balance"]) == (450000.0, 166500.0)
    assert (b["ytd_amount"], b["open_balance"]) == (405000.0, 121500.0)


@case("Output is valid JSON with header, status Draft", "Standard")
def _():
    for r in (R_DDF, R_MSF):
        json.loads(json.dumps(r, default=str))
        assert r["header"]["status"] == "Draft"


# --------------------------------------------------------- challenging cases
def blocked(path, check_id):
    r = eng.run(path)
    failed = [c["id"] for c in r["validation"] if c["status"] == "FAIL"]
    assert check_id in failed, f"expected check {check_id} to fail, failed={failed}"
    assert r["header"]["status"].startswith("Blocked"), r["header"]["status"]
    assert "pnl_summary" not in r, "report produced despite failed check"


@case("Wrong company code on one row -> run blocked (check 1)", "Challenging")
def _():
    blocked(corrupt(DDF, "REV_COGS_SKU", 5, 1, 9999), 1)


@case("Blank revenue amount -> run blocked (check 3)", "Challenging")
def _():
    blocked(corrupt(DDF, "REV_COGS_SKU", 7, 13, None), 3)


@case("Text in a G&A amount -> run blocked (check 3)", "Challenging")
def _():
    blocked(corrupt(MSF, "GA_EXP_NATURE", 4, 9, "12,5OO"), 3)


@case("Payroll total not tying to components -> run blocked (check 4)", "Challenging")
def _():
    blocked(corrupt(MSF, "PAYROLL_DEPT", 10, 13, 123456.0), 4)


@case("IC invoice changed vs revenue line -> run blocked (check 5)", "Challenging")
def _():
    blocked(corrupt(DDF, "IC_TRANSACTIONS", 3, 9, 54000.0), 5)


@case("IC balance not matching open invoices -> run blocked (check 6)", "Challenging")
def _():
    blocked(corrupt(MSF, "IC_BALANCES", 2, 7, 100000.0), 6)


@case("Duplicate G&A row -> run blocked (check 3)", "Challenging")
def _():
    tmp = Path(tempfile.mkdtemp()) / DDF.name
    shutil.copy(DDF, tmp)
    wb = load_workbook(tmp)
    ws = wb["GA_EXP_NATURE"]
    ws.append([c.value for c in ws[2]])
    wb.save(tmp)
    blocked(tmp, 3)


@case("Missing sheet -> clear error, no report", "Challenging")
def _():
    tmp = Path(tempfile.mkdtemp()) / DDF.name
    shutil.copy(DDF, tmp)
    wb = load_workbook(tmp)
    del wb["PAYROLL_DEPT"]
    wb.save(tmp)
    try:
        eng.run(tmp)
    except ValueError as e:
        assert "PAYROLL_DEPT" in str(e)
        return
    raise AssertionError("no error raised for missing sheet")



# ------------------------------------------------- commentary checker cases
import copy
import fai_commentary_check as chk
import fai_sub_prompt as sp

import fai_forecast as fc
import fai_workflow as wf

_A, _S, REASONS = fc.load_assumptions(Path(__file__).resolve().parent / "assumptions" /
                                      "DDF_1100_FY2026_P10.assumptions.json")
R_DDF_FC = copy.deepcopy(R_DDF)
R_DDF_FC["forecast"] = wf._plain(fc.forecast(DDF, assumptions=_A, sensitivity=_S))
PAYLOAD = sp.build_payload(R_DDF_FC, REASONS)
GOOD = json.loads((Path(__file__).resolve().parent / "commentary" /
                   "DDF_1100_FY2026_P10.commentary.json").read_text())


def mutate(fn, reasons=None):
    c = copy.deepcopy(GOOD)
    fn(c)
    payload = PAYLOAD if reasons is None else sp.build_payload(R_DDF_FC, reasons)
    return chk.check(c, payload)


def rules(res):
    return {e["rule"] for e in res["errors"]}


@case("Checker passes the sample Dune & Date Foods commentary", "Standard")
def _():
    r = chk.check(GOOD, PAYLOAD)
    assert r["status"] == "PASS", r["errors"][:3]


@case("Checker catches an invented number (AED 1.95m)", "Challenging")
def _():
    def f(c):
        c["sections"]["revenue"]["drivers"][0]["text"] = c["sections"]["revenue"]["drivers"][0]["text"].replace("AED 1.90m", "AED 1.95m")
    assert "number_not_in_data" in rules(mutate(f))


@case("Checker catches a recalculated total (rice unit cost AED 1.33m)", "Challenging")
def _():
    def f(c):
        c["executive_summary"]["key_messages"][1] += " Rice unit costs together cost AED 1.33m."
    assert "number_not_in_data" in rules(mutate(f))


@case("Checker catches a direction contradiction (adverse called favourable)", "Challenging")
def _():
    def f(c):
        c["sections"]["revenue"]["drivers"][1]["text"] = "Basmati Rice revenue is AED 1.49m (7.8%) favourable to budget."
    assert "direction_contradiction" in rules(mutate(f))


@case("Checker catches 'ahead of budget' on a line that is behind", "Challenging")
def _():
    def f(c):
        c["sections"]["gross_profit"]["drivers"][0]["text"] = "Basmati Rice gross profit is AED 1.65m (36.4%) ahead of budget."
    assert "direction_contradiction" in rules(mutate(f))


@case("Checker catches an invented business reason", "Challenging")
def _():
    def f(c):
        d = c["sections"]["revenue"]["drivers"][2]
        d["text"] = "Gift tray sales rose AED 1.38m on strong Ramadan corporate demand."
        d["reason_status"] = "fm_supplied"
    no_reason = {k: v for k, v in REASONS.items() if k != "DDF-1003"}   # FM never answered this one
    assert "invented_reason" in rules(mutate(f, no_reason))


@case("Checker catches a wrong full-year outlook number (AED 8.75m)", "Challenging")
def _():
    def f(c):
        c["outlook"]["overview"] = c["outlook"]["overview"].replace("AED 8.57m", "AED 8.75m")
    assert "number_not_in_data" in rules(mutate(f))


@case("Checker catches an outlook that says 'ahead of budget' when it is behind", "Challenging")
def _():
    def f(c):
        c["outlook"]["overview"] = "Full-year operating result is forecast at AED 8.57m, ahead of budget. " + \
            c["outlook"]["overview"].split(". ", 1)[1]
    assert "direction_contradiction" in rules(mutate(f))


@case("Checker catches a missing outlook when a forecast exists", "Challenging")
def _():
    def f(c):
        c.pop("outlook")
    assert "missing_outlook" in rules(mutate(f))


@case("Checker rejects a driver comment over the word limit (C-suite brevity)", "Challenging")
def _():
    def f(c):
        c["sections"]["revenue"]["drivers"][0]["text"] += " This sentence adds many extra words that a busy executive reader would not need to see at all."
    assert "too_long" in rules(mutate(f))


@case("Checker catches a skipped top driver", "Challenging")
def _():
    def f(c):
        c["sections"]["revenue"]["drivers"].pop()
    assert "missing_driver" in rules(mutate(f))


@case("Checker catches a 'to confirm' driver with no FM question", "Challenging")
def _():
    def f(c):
        for d in c["sections"]["ga"]["drivers"]:
            if d["id"] == "610500":
                d["reason_status"] = "to_confirm"
        c["open_questions"] = [q for q in c["open_questions"] if q["id"] != "610500"]
    no_reason = {k: v for k, v in REASONS.items() if k != "610500"}
    assert "missing_question" in rules(mutate(f, no_reason))


# ------------------------------------------------- CFO review rules (Dec 2026)
@case("CFO rule: amounts of 1m or more must be in m (AED 1630k rejected)", "Challenging")
def _():
    def f(c):
        c["sections"]["revenue"]["drivers"][0]["text"] = c["sections"]["revenue"]["drivers"][0]["text"].replace("AED 1.63m", "AED 1630k")
    assert "unit_style" in rules(mutate(f))


@case("CFO rule: amounts below 1m must be in k (AED 0.16m rejected)", "Challenging")
def _():
    def f(c):
        c["sections"]["ga"]["overview"] = "G&A AED 0.16m (3.1%) over budget; two accounts are material."
    assert "unit_style" in rules(mutate(f))


@case("CFO rule: margin change in % not pts", "Challenging")
def _():
    def f(c):
        c["executive_summary"]["key_messages"][1] = "Gross margin 30.2% vs 32.4% budget, down 2.1 pts."
    assert "unit_style" in rules(mutate(f))


@case("CFO rule: 'operating profit', not 'operating result'", "Challenging")
def _():
    def f(c):
        c["executive_summary"]["headline"] = c["executive_summary"]["headline"].replace("Operating profit", "Operating result")
    assert "terminology" in rules(mutate(f))


@case("CFO rule: unclear wording 'unit costs cost' rejected", "Challenging")
def _():
    def f(c):
        c["executive_summary"]["key_messages"][1] = "Gross margin 30.2% vs 32.4% budget: unit costs cost AED 2.28m."
    assert "plain_language" in rules(mutate(f))


@case("CFO rule: decisions only from the rule-based list", "Challenging")
def _():
    def f(c):
        c["actions"].append({"id": "MADE-UP", "action": "Launch a new product line"})
    assert "decision_not_in_rules" in rules(mutate(f))


@case("MIS review 9 Dec: the largest payroll move (Sales & Marketing AED 165k, 3.0%) needs its own commentary",
      "Challenging")
def _():
    def f(c):
        c["sections"]["payroll"]["drivers"] = [d for d in c["sections"]["payroll"]["drivers"] if d["id"] != "CC-SAL"]
    errs = mutate(f)["errors"]
    assert any(e["rule"] == "missing_driver" and "CC-SAL" in e["detail"] for e in errs), errs


@case("MIS review 9 Dec: a bridge effect larger than the total needs the total (AED 2.28m vs AED 1.56m)",
      "Challenging")
def _():
    def f(c):
        c["executive_summary"]["key_messages"][1] = ("Gross margin 30.2% vs 32.4% budget: higher purchase costs "
                                                     "reduced gross profit by AED 2.28m, mainly rice.")
    assert "bridge_without_total" in rules(mutate(f))


@case("A bridge effect quoted with its total passes", "Standard")
def _():
    def f(c):
        c["executive_summary"]["key_messages"][1] = ("Gross profit AED 1.56m behind: purchase costs AED 2.28m "
                                                     "higher, partly offset by volume.")
    assert "bridge_without_total" not in rules(mutate(f))


@case("House number style: 1,267,000 -> 1.27m; 968,000 -> 968k; 166,500 -> 167k", "Standard")
def _():
    from fai_format import amt
    assert (amt(1267000), amt(968000), amt(166500), amt(999600)) == ("1.27m", "968k", "167k", "1.00m")


@case("Live run 4 Dec: a decision may quote its rule-based impact (AED 1.34m revenue YTD)", "Standard")
def _():
    def f(c):
        c["actions"][2]["action"] = "Add Organic Quinoa to the 2027 budget: AED 1.34m revenue YTD."
    assert "number_not_in_data" not in rules(mutate(f))


@case("Live run 4 Dec: margins with two decimals (38.87%) break house style", "Challenging")
def _():
    def f(c):
        c["executive_summary"]["key_messages"][1] = "Gross margin 30.24% against 32.37% budget."
    assert "unit_style" in rules(mutate(f))


@case("Live run 6 Dec: a borderline note may quote the unrounded % that decides materiality", "Standard")
def _():
    def f(c):
        c["data_notes"][2] = "Finance payroll variance AED 117k is borderline at 5.007% unrounded, so material."
    assert "unit_style" not in rules(mutate(f))


@case("Live run 7 Dec: an offsetting adverse effect after the opening clause is not a contradiction", "Standard")
def _():
    def f(c):
        d = c["sections"]["gross_profit"]["drivers"][2]
        d["text"] = ("Medjool Dates Premium 1kg AED 579k (14.4%) ahead of budget; volume AED 562k, "
                     "offset by higher purchase cost AED 255k, adverse.")
    assert "direction_contradiction" not in rules(mutate(f))


@case("A favourable driver described as adverse in its opening clause is still caught", "Challenging")
def _():
    def f(c):
        c["sections"]["gross_profit"]["drivers"][2]["text"] = "Medjool Dates Premium 1kg AED 579k adverse: volume."
    assert "direction_contradiction" in rules(mutate(f))

@case("MIS review 10 Dec: a bare 'forecast' without the measure is rejected", "Challenging")
def _():
    def f(c):
        c["outlook"]["risks_opportunities"][1] = "November–December forecast AED 1.60m vs AED 2.03m budget."
    assert "vague_forecast" in rules(mutate(f))


@case("MIS review 10 Dec: 'X is forecast AED ...' is rejected; 'forecast operating profit' passes", "Standard")
def _():
    def bad(c):
        c["outlook"]["risks_opportunities"][1] = "Operating profit is forecast AED 1.60m vs AED 2.03m budget."
    def good(c):
        c["outlook"]["risks_opportunities"][1] = "November–December forecast operating profit AED 1.60m vs AED 2.03m budget."
    assert "vague_forecast" in rules(mutate(bad)) and "vague_forecast" not in rules(mutate(good))


# ------------------------------------------------------------ the Finance Manager explains before Claude writes
import fai_pipeline as PL  # noqa: E402


def _fm_rows(code=1100, v=1):
    ex = PL.DATA / PL.ENTITIES[code]["versions"][v]["extract"]
    return ex, PL.reasons_request(ex, PL.demo_assumptions(code, v))


@case("FM review 14 Dec: FAI asks the Finance Manager about every top driver and always-explain item", "Standard")
def _():
    for code, res in ((1100, R_DDF), (1200, R_MSF)):
        _, req = _fm_rows(code)
        ids = {r["id"] for r in req["rows"]}
        want = {t["id"] for k in ("revenue_by_sku", "gross_profit_by_sku", "ga_by_account", "payroll_by_dept")
                for t in res["drivers"][k]["top_drivers"]} | {a["id"] for a in res["always_explain"]}
        assert want <= ids, want - ids
        assert all(r["reason"] for r in req["rows"]), "sample answers prefilled"
    _, req = _fm_rows(1100)
    medjool = next(r for r in req["rows"] if r["id"] == "DDF-1001")
    assert medjool["why"] == "Revenue AED 1.90m ahead of budget; Gross profit AED 579k ahead of budget", medjool["why"]


@case("FM review 14 Dec: the submitted answers are stamped and travel into the pack", "Standard")
def _():
    ex, req = _fm_rows(1100)
    ans = PL.fm_answers(req["rows"], "Finance Manager, Dune & Date Foods", "2026-12-14T06:32:00+00:00",
                        req["sensitivity"])
    prep = PL.prepare_sub(ex, ans, 1)
    assert prep["fm_input"]["by"] == "Finance Manager, Dune & Date Foods"
    assert prep["fm_input"]["reasons_given"] == prep["fm_input"]["items"] == len(req["rows"])
    pkg = PL.submit(prep, PL.demo_commentary(1100))
    assert pkg["fm_input"]["at"] == "2026-12-14T06:32:00+00:00" and pkg["commentary_check"]["status"] == "PASS"
    html = __import__("fai_report").build(pkg, pkg["commentary"], pkg["commentary_check"], pkg.get("backtest"))
    assert "Who did what:" in html and "submitted 14 Dec 2026 06:32 UTC" in html, "MIS names who gave the reasons"
    assert "Reasons and forecast methods from the Finance Manager" in html


@case("FM review 14 Dec: a reason left blank reaches Claude as no reason, so the driver must be 'to confirm'",
      "Challenging")
def _():
    ex, req = _fm_rows(1100)
    rows = [dict(r, reason="") if r["id"] == "DDF-2001" else r for r in req["rows"]]
    ans = PL.fm_answers(rows, "Finance Manager, Dune & Date Foods", "2026-12-14T06:32:00+00:00")
    assert ans["fm_input"]["reasons_given"] == len(rows) - 1
    prep = PL.prepare_sub(ex, ans, 1)
    assert "DDF-2001" not in prep["reasons"]
    rev = [d for d in prep["payload"]["drivers"]["revenue"]["top"] if d["id"] == "DDF-2001"][0]
    assert rev["fm_reason"] is None
    out = PL.sub_commentary(prep, demo=PL.demo_commentary(1100))   # demo text still claims the FM's reason
    assert any(e["rule"] == "reason_status" or "fm_supplied" in e["detail"] for e in out["check"]["errors"])


@case("FM review 14 Dec: the Finance Manager's forecast method drives the forecast; a misfit is refused", "Challenging")
def _():
    ex, req = _fm_rows(1100)
    base = PL.prepare_sub(ex, PL.fm_answers(req["rows"], "FM", "2026-12-14T06:32:00+00:00"), 1)
    rows = [dict(r, assumption={"type": "trend"}) if r["id"] == "610500" else r for r in req["rows"]]
    alt = PL.prepare_sub(ex, PL.fm_answers(rows, "FM", "2026-12-14T06:32:00+00:00"), 1)
    ga = lambda p: p["forecast"]["pnl"]["ga_expenses"]["forecast"]  # noqa: E731
    assert abs(ga(base) - ga(alt)) > 1000, "changing the method changes the G&A forecast"
    assert PL.method_allowed({"type": "trend"}, "ga") and not PL.method_allowed({"type": "no_overtime"}, "sku")
    assert not PL.method_allowed({"type": "budget"}, "payroll")


@case("Live run 23 Dec (log 13): a broken-JSON reply gets a spare retry, so the content rewrite is not used up",
      "Challenging")
def _():
    import json as J
    from types import SimpleNamespace
    import fai_llm as LL
    ex = PL.DATA / PL.ENTITIES[1100]["versions"][1]["extract"]
    prep = PL.prepare_sub(ex, PL.demo_assumptions(1100, 1), 1)
    good = PL.demo_commentary(1100)
    bad = J.loads(J.dumps(good))
    bad["executive_summary"]["key_messages"][1] += " Extra AED 2.55m."
    texts = ['{"executive_summary": {"headline" "broken', J.dumps(bad), J.dumps(good)]

    class Fake:
        def __init__(self):
            self.n, self.messages = 0, self

        def create(self, **_):
            t = texts[min(self.n, 2)]
            self.n += 1
            return SimpleNamespace(content=[SimpleNamespace(type="text", text=t)], stop_reason="end_turn",
                                   usage=SimpleNamespace(input_tokens=900, output_tokens=400))
    import fai_commentary_check as CK
    out = LL.write_commentary(Fake(), "sub", prep["payload"], CK.check)
    assert out["status"] == "PASS", [c["error_detail"] for c in out["calls"]]
    assert [c["check"] for c in out["calls"]] == ["FAIL", "FAIL", "PASS"]
    texts[:] = ['{"broken', '{"broken again', J.dumps(good)]
    out = LL.write_commentary(Fake(), "sub", prep["payload"], CK.check)
    assert out["status"] == "PASS" and len(out["calls"]) == 3, "only one spare retry; the rewrite still follows"


@case("Live run 23 Dec (log 13): 'payables over 60 days' is an ageing bucket, not an invented number of days",
      "Challenging")
def _():
    import fai_wc
    ex = PL.DATA / PL.ENTITIES[1200]["versions"][2]["extract"]
    prep = PL.prepare_sub(ex, PL.demo_assumptions(1200, 2), 2)
    wc = dict(PL.demo_commentary(1200, 2)["working_capital"])
    wc["ledgers_title"] = "AED 825k receivables over 90 days; AED 443k payables over 60 days"
    errs = fai_wc.check(wc, prep["payload"]["working_capital"])
    assert not [e for e in errs if "days" in e["detail"]], errs
    wc["ledgers_title"] = "Receivables now take 75 days to collect"
    assert any("75 days" in e["detail"] for e in fai_wc.check(wc, prep["payload"]["working_capital"]))


@case("Live run 29 Dec (log 14): 'the cash conversion cycle lengthened as payable days fell' is not falling cash",
      "Challenging")
def _():
    import fai_wc
    ex = PL.DATA / PL.ENTITIES[1200]["versions"][2]["extract"]
    facts = PL.prepare_sub(ex, PL.demo_assumptions(1200, 2), 2)["payload"]["working_capital"]   # cash up, cycle +10
    wc = dict(PL.demo_commentary(1200, 2)["working_capital"])
    dirs = lambda t: [e for e in fai_wc.check({**wc, "overview": t}, facts) if e["rule"] == "direction"]  # noqa: E731
    assert not dirs("Cash rose by AED 2.27m, but the cash conversion cycle lengthened by 10 days as receivable "
                    "and stock days rose and payable days fell."), "false rejection is back"
    assert not dirs("A longer cash cycle of 45 days, though cash rose by AED 2.27m.")
    assert dirs("Cash fell by AED 2.27m and the cycle is 10 days longer.")        # still catches a wrong cash direction
    assert dirs("Cash up AED 2.27m; the cash cycle shortened to 45 days.")        # and a wrong cycle direction


@case("Live run 29 Dec (log 14): a line up to 3 words over its limit passes; 4 over is rejected", "Challenging")
def _():
    import fai_commentary_check as C
    loc = "sections.revenue.drivers[X].text"
    assert C.length_errors({}, [(loc, " ".join(["word"] * 31), None)]) == []      # limit 28 + 3
    assert C.length_errors({}, [(loc, " ".join(["word"] * 32), None)])[0]["rule"] == "too_long"


@case("Live run 29 Dec (log 14): the group request asks for working_capital early and says it is required",
      "Standard")
def _():
    text = (Path(__file__).resolve().parent / "prompts" / "fai_grp_commentary_system.md").read_text()
    schema = text[text.index("## Output"):]
    assert schema.index('"working_capital"') < schema.index('"actions"')
    assert "working_capital` object is required" in text


@case("Live run 29 Dec (log 17): both requests say every risk or opportunity names the measure it moves",
      "Standard")
def _():
    for name in ("fai_sub_commentary_system.md", "fai_grp_commentary_system.md"):
        text = (Path(__file__).parent / "prompts" / name).read_text()
        assert "Every risk or opportunity names the measure it moves" in text
        assert "capex_and_dividends_total" in text


def _variance_tile():
    """app.variance_tile without importing Streamlit: the function's own source, run with a recording column."""
    import ast
    from fai_format import aed
    src = (Path(__file__).resolve().parent.parent / "app.py").read_text()
    fn = next(n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef) and n.name == "variance_tile")
    ns = {"money": lambda x, signed=False: aed(x, signed=signed)}
    exec(ast.get_source_segment(src, fn), ns)
    return ns["variance_tile"]


class _Col:
    def __init__(self):
        self.out = []

    def metric(self, label, value):
        self.out.append(value)

    def markdown(self, text):
        self.out.append(text)


@case("App tiles (29 Dec): below-budget revenue and profit are red and down; costs above budget red, below green",
      "Standard")
def _():
    tile = _variance_tile()
    p = eng.run(DATA / "MSF_1200_ERP_Extract_FY2026_P10_v2.xlsx")["pnl_summary"]
    got = {}
    for label, keys, cost in (("rev", ["revenue"], False), ("costs", ["ga_expenses", "payroll"], True),
                              ("op", ["operating_result"], False)):
        a, b = sum(p[k]["actual"] for k in keys), sum(p[k]["budget"] for k in keys)
        c = _Col()
        tile(c, label, a, b, a < b if cost else a > b)
        got[label] = c.out[1]
    assert got["rev"].startswith(":red[▼") and "below budget" in got["rev"]      # 74.63m vs 76.44m
    assert got["costs"].startswith(":red[▼") and "above budget" in got["costs"]  # costs AED 1.70m over budget
    assert got["op"].startswith(":red[▼") and "AED 4.71m below budget" in got["op"]
    c = _Col()
    tile(c, "Payroll", -3_000_000, -3_200_000, True)     # group convention: costs negative, under budget
    assert c.out[1] == ":green[▲ AED 200k below budget]"
    c = _Col()
    tile(c, "Revenue", 80_000_000, 76_000_000, True)
    assert c.out[1] == ":green[▲ AED 4.00m above budget]"


if __name__ == "__main__":
    w = max(len(r[1]) for r in results)
    for kind, name, status, detail in results:
        print(f"[{status}] {kind:<11} {name:<{w}} {detail}")
    n_pass = sum(r[2] == "PASS" for r in results)
    print(f"\n{n_pass}/{len(results)} passed")
    Path("out/test_log.json").write_text(json.dumps(
        [dict(zip(["type", "case", "result", "detail"], r)) for r in results], indent=2))
