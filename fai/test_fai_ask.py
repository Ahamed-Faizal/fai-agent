"""
Ask FAI tests: tools return engine figures, what-ifs run in code, and the answer checker
blocks numbers that the tools did not return. Claude is replaced by a scripted stand-in.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.argv = sys.argv[:1]
import fai_ask as A  # noqa: E402
import fai_pipeline as P  # noqa: E402
import scenario_month_end as sc  # noqa: E402

ddf, msf, rev, emails, _ = sc.round1()
msf2, rev2, cons = sc.round2(ddf, rev)
D = A.Data({1100: ddf, 1200: msf2}, P.ENTITIES, cons, rev2, emails)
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


class _B:
    def __init__(self, **k):
        self.__dict__.update(k)


def _resp(blocks, stop):
    return _B(content=blocks, usage=_B(input_tokens=5000, output_tokens=400), stop_reason=stop)


def _tool(name, inp):
    return _resp([_B(type="tool_use", id="t", name=name, input=inp)], "tool_use")


def _text(t):
    return _resp([_B(type="text", text=t)], "end_turn")


class _Client:
    def __init__(self, script):
        script = list(script)
        self.messages = _B(create=lambda **kw: script.pop(0))


@case("P&L tool returns the engine's figures in house style")
def _():
    r = A.run_tool(D, "pnl_summary", {"entity": "Dune & Date Foods"})["result"]
    op = r["lines"]["Operating profit"]
    assert (op["actual"], op["variance"]) == ("AED 6.97m", "−AED 1.61m"), op


@case("What-if is run in code: rice price +5% for Nov-Dec is about twice the 1-month sensitivity (AED 152k)")
def _():
    r = A.run_tool(D, "what_if", {"entity": "Dune & Date Foods",
                                  "changes": [{"target": "rice", "lever": "price", "pct": 5}]})["result"]
    assert r["operating_profit_change_total"] == "+AED 299k", r
    assert r["changes"][0]["items"] == ["Basmati Rice Extra Long 5kg", "Sella Rice 10kg"]


@case("What-if on headcount uses the department's cost per head")
def _():
    r = A.run_tool(D, "what_if", {"entity": "Mirage Sips",
                                  "headcount_changes": [{"department": "Commercial", "change": -2}]})["result"]
    assert r["operating_profit_change_total"].startswith("+AED"), r


@case("Goal-seek: 20% gross margin on rice needs +4.7% price or -4.5% unit cost (worked back in code)")
def _():
    r = A.run_tool(D, "goal_seek", {"entity": "Dune & Date Foods", "metric": "gross_margin", "target": "20",
                                    "items": "rice"})["result"]
    t = r["all_items_together"]
    assert (t["price_change_needed"], t["or_unit_cost_change_needed"]) == ("+4.7%", "-4.5%"), t
    b = r["per_item"][0]["option_price"]["price_per_unit"]
    assert b == "AED 36.82 to AED 38.50", b      # (38.50 - 30.80) / 38.50 = 20.0%


@case("Goal-seek flags an impossible target instead of quoting it as a plan", "Challenging")
def _():
    r = A.run_tool(D, "goal_seek", {"entity": "Mirage Sips", "metric": "operating_profit", "target": "budget",
                                    "items": "carbonates"})["result"]
    assert r["options"]["unit_cost"]["realism"].startswith("impossible"), r["options"]
    assert r["options"]["price"]["realism"].startswith("unrealistic"), r["options"]


@case("Live run 6 Dec: the CFO's own target (20%) can be quoted back", "Challenging")
def _():
    c = _Client([_tool("goal_seek", {"entity": "Dune & Date Foods", "metric": "gross_margin", "target": "20",
                                     "items": "rice"}),
                 _text("For a 20% gross margin, rice prices need to rise 4.7%, or unit cost fall 4.5%.")])
    r = A.ask(c, "How can we achieve 20% gross margin on rice?", D, effort=None)
    assert r["status"] == "PASS", r["check"]


@case("Goal-seek works for the whole group (head-office costs included: gap AED 7.14m)")
def _():
    r = A.run_tool(D, "goal_seek", {"entity": "group", "metric": "operating_profit", "target": "budget"})
    assert r["ok"] and r["result"]["gap_to_close"] == "+AED 7.14m", r


@case("Unknown item returns an error to Claude instead of crashing", "Challenging")
def _():
    r = A.run_tool(D, "item_detail", {"entity": "Mirage Sips", "query": "unicorn"})
    assert r["ok"] is False and "No product" in r["error"]


@case("Answer that quotes tool figures passes the checker")
def _():
    c = _Client([_tool("pnl_summary", {"entity": "group"}),
                 _text("Group operating profit is AED 8.12m, AED 6.43m behind budget.")])
    r = A.ask(c, "How is the group doing?", D, effort=None)
    assert r["status"] == "PASS" and r["check"]["numbers_checked"] == 2, r["check"]


@case("Invented number is sent back once and fixed", "Challenging")
def _():
    c = _Client([_tool("pnl_summary", {"entity": "group"}), _text("Operating profit is AED 8.19m."),
                 _text("Operating profit is AED 8.12m.")])
    r = A.ask(c, "x", D, effort=None)
    assert r["status"] == "PASS" and [x.get("check") for x in r["calls"]][-2:] == ["FAIL", "PASS"]


@case("Invented number twice: the answer is withheld", "Challenging")
def _():
    c = _Client([_tool("pnl_summary", {"entity": "group"}), _text("Operating profit AED 99.00m."),
                 _text("Operating profit AED 98.00m.")])
    assert A.ask(c, "x", D, effort=None)["status"] == "withheld"


@case("House style applies to answers too ('operating result', pts)", "Challenging")
def _():
    chk = A.check_answer("Operating result down 2.1 pts.", [])
    assert {e["rule"] for e in chk["errors"]} >= {"terminology", "unit_style"}


@case("Live run 10 Dec: the head office is an entity (P&L as costs, accounts with full-year view)", "Standard")
def _():
    r = A.run_tool(D, "item_detail", {"entity": "Head office", "query": "rent"})
    m = r["result"]["matches"][0]
    assert r["ok"] and m["item"] == "Office Rent" and m["position"] == "on budget"
    assert m["full_year"]["latest_estimate"] == "AED 540k"
    p = A.run_tool(D, "pnl_summary", {"entity": "HQ"})["result"]
    assert "Operating loss (= head-office costs)" in p["lines"] and "Revenue" not in p["lines"]
    c = A.run_tool(D, "group_contribution", {})["result"]["operating_profit_variance_by_company"]
    assert c[-1]["entity"] == "Head office" and "head_office_costs" in c[-1]


@case("Live run 10 Dec: item detail answers 'full-year forecast for rent'", "Standard")
def _():
    m = A.run_tool(D, "item_detail", {"entity": "Dune & Date Foods", "query": "rent"})["result"]["matches"][0]
    assert m["full_year"] == {"measure": "cost", "nov_dec_forecast": "AED 360k", "latest_estimate": "AED 2.16m",
                              "full_year_budget": "AED 2.16m", "vs_budget": "+AED 0k", "forecast_assumption": "trend",
                              "note": "vs_budget positive = under budget (favourable)"}


@case("Group what-if includes head-office costs in the latest estimate", "Challenging")
def _():
    r = A.run_tool(D, "what_if", {"entity": "group", "changes": [{"lever": "price", "pct": 0, "target": "all"}]})
    assert r["result"]["operating_profit_latest_estimate_before"] == "AED 9.21m"
    assert not A.run_tool(D, "what_if", {"entity": "Head office", "changes": [{"lever": "price", "pct": 1}]})["ok"]


@case("Live run 10 Dec: 'not in the approved forecast' passes; a forecast figure without its measure fails",
      "Challenging")
def _():
    ok = A.check_answer("It changes only the Nov-Dec forecast. It is not in the approved forecast.", [])
    assert not any(e["rule"] == "vague_forecast" for e in ok["errors"])
    import fai_commentary_check as chk   # report commentary only, since 11 Dec
    assert any(e["rule"] == "vague_forecast"
               for e in chk.style_errors([("x", "The full-year forecast is AED 9.21m.", None)]))


@case("Live run 10 Dec (log 6): group rent gives each company and a total added up in code", "Challenging")
def _():
    r = A.run_tool(D, "item_detail", {"entity": "group", "query": "rent"})["result"]
    assert [x["entity"] for x in r["by_company"]] == ["Dune & Date Foods LLC", "Mirage Sips FZE",
                                                      "Falcon Crest Group (head office)"]
    t = r["group_total_costs"]
    assert t["lines_added"] == 3 and t["ytd_actual"] == "AED 3.65m" and t["full_year_latest_estimate"] == "AED 4.38m"
    assert not A.run_tool(D, "item_detail", {"entity": "group", "query": "unicorn"})["ok"]


@case("Live run 10 Dec (log 6): the five withheld answers pass the forecast wording rule now", "Challenging")
def _():
    log = Path(__file__).resolve().parent / "testdata" / "ask_answers_log6.json"
    for a in json.loads(log.read_text()):
        errs = A.check_answer(a["answer"], [])["errors"]
        assert not any(e["rule"] == "vague_forecast" for e in errs), (a["q"], errs)


@case("Live run 10 Dec (log 7): Ask FAI answers balance sheet questions (largest receivable, ageing, expiry)",
      "Challenging")
def _():
    r = A.run_tool(D, "receivables_payables", {"entity": "group", "side": "receivables"})["result"]
    top = r["largest_first"][0]
    assert top["name"] == "Saffron Bay Hypermarkets" and top["balance"] == "AED 6.42m"
    assert top["ageing"]["over 90 days"] == "AED 1.40m" and r["total"] == "AED 28.26m"
    one = A.run_tool(D, "receivables_payables", {"entity": "Mirage Sips", "side": "receivables", "name": "swift"})
    assert one["result"]["matches"][0]["name"] == "Swift Stop Convenience"
    b = A.run_tool(D, "balance_sheet", {"entity": "Dune & Date Foods"})["result"]
    assert b["position"]["cash"]["closing"] == "AED 6.58m" and b["working_capital_days"]["ccc"]["closing"] == "68 days"
    e = A.run_tool(D, "stock_near_expiry", {"entity": "group"})["result"]
    assert e["value_near_expiry"] == "AED 2.02m" and e["value_at_risk_of_expiring_unsold"] == "AED 226k"
    assert not A.run_tool(D, "balance_sheet", {"entity": "Head office"})["ok"]


@case("Live run 10 Dec (log 7): 'forecast rent expense' names its measure; a bare forecast figure still fails",
      "Challenging")
def _():
    log = Path(__file__).resolve().parent / "testdata" / "ask_answers_log7.json"
    for a in json.loads(log.read_text()):
        errs = A.check_answer(a["answer"], [])["errors"]
        assert not any(e["rule"] == "vague_forecast" for e in errs), (a["q"], errs)
    import fai_commentary_check as chk   # the rule stays on for the MIS and BRM commentary
    for bad in ("The full-year forecast is AED 9.21m.", "The forecast for Nov-Dec is AED 1.09m.",
                "Mirage Sips is forecast at AED 6.51m."):
        assert any(e["rule"] == "vague_forecast" for e in chk.style_errors([("x", bad, None)])), bad


@case("Scenarios start from a chosen month: a December price rise is worth about half of Nov-Dec", "Challenging")
def _():
    base = {"entity": "Dune & Date Foods", "changes": [{"target": "rice", "lever": "price", "pct": 15}]}
    nd = A.run_tool(D, "what_if", base)["result"]
    dec = A.run_tool(D, "what_if", {**base, "start_month": "December 2026"})["result"]
    assert nd["operating_profit_change_total"] == "+AED 897k" and nd["changes"][0]["months"] == "November-December"
    assert dec["operating_profit_change_total"] == "+AED 455k" and dec["changes"][0]["months"] == "December"
    hc = A.run_tool(D, "what_if", {"entity": "Mirage Sips", "start_month": "Dec",
                                   "headcount_changes": [{"department": "Commercial", "change": -2}]})["result"]
    assert hc["changes"][0]["months_counted"] == 1 and hc["operating_profit_change_total"] == "+AED 30k"
    gs = A.run_tool(D, "goal_seek", {"entity": "Dune & Date Foods", "metric": "operating_profit", "target": "budget",
                                     "start_month": "12"})["result"]
    assert gs["months"] == "December" and "one month" in gs["options"]["price"]["realism"]
    for bad in ("January 2027", "October"):
        assert not A.run_tool(D, "what_if", {**base, "start_month": bad})["ok"]


@case("Live run 10 Dec (log 8): group G&A lookups follow the group chart of accounts", "Challenging")
def _():
    r = A.run_tool(D, "item_detail", {"entity": "group", "query": "professional fees"})["result"]
    names = [m["item"] for x in r["by_company"] for m in x["matches"]]
    assert names == ["Professional & Legal Fees", "Audit & Consultancy Fees", "Audit & Legal Fees",
                     "Board & Governance Fees"], names
    assert r["group_total_costs"]["ytd_actual"] == "AED 1.29m" and r["group_total_costs"]["ytd_budget"] == "AED 1.02m"
    rm = A.run_tool(D, "item_detail", {"entity": "group", "query": "repairs & maintenance"})["result"]
    assert rm["group_total_costs"]["ytd_actual"] == "AED 750k"          # Mirage 'Plant & Equipment Maintenance' too
    fin = A.run_tool(D, "item_detail", {"entity": "group", "query": "finance"})["result"]
    assert "group_total_costs" in fin and "group_total_payroll" in fin  # G&A and payroll never added together


@case("Live run 10 Dec (log 8): +10% profit goal, Emiratis by company, dates are not forecast figures", "Challenging")
def _():
    g = A.run_tool(D, "goal_seek", {"entity": "group", "metric": "operating_profit", "target": "+10%"})["result"]
    assert g["target"] == "full-year operating profit AED 10.13m" and g["gap_to_close"] == "+AED 921k"
    hc = A.run_tool(D, "balance_sheet", {"entity": "group"})["result"]["headcount"]
    assert [(x["name"], x["emirati"]) for x in hc["by_company"]] == [("Dune & Date Foods", 37), ("Mirage Sips", 40),
                                                                     ("Head office", 6)]
    log = Path(__file__).resolve().parent / "testdata" / "ask_answers_log8.json"
    for a in json.loads(log.read_text()):
        errs = A.check_answer(a["answer"], [])["errors"]
        assert not any(e["rule"] == "vague_forecast" for e in errs), (a["q"], errs)


@case("Live run 10 Dec (log 9): category margin and a sell-faster stock scenario, both worked out in code",
      "Challenging")
def _():
    c = A.run_tool(D, "item_detail", {"entity": "Mirage Sips", "query": "Carbonates"})["result"]["category_total"]
    assert (c["products"], c["gross_margin"], c["gross_margin_budget"]) == (3, "35.7%", "38.4%")
    e = A.run_tool(D, "stock_near_expiry", {"entity": "group", "product": "pomegranate",
                                            "days_of_stock_sold": 42})["result"]
    assert e["at_risk_now_total"] == "AED 123k" and e["at_risk_in_scenario_total"] == "AED 63k"
    assert e["implied_sales_rate_change"] == "+61.5%"
    same = A.run_tool(D, "stock_near_expiry", {"entity": "group", "sales_change_pct": 0})["result"]
    assert same["at_risk_in_scenario_total"] == same["at_risk_now_total"] == "AED 226k"
    assert not A.run_tool(D, "stock_near_expiry", {"entity": "group", "days_of_stock_sold": 42})["ok"]


@case("Live run 11 Dec (log 10): overdue balances by credit terms; revenue after a scenario; readable amounts",
      "Challenging")
def _():
    pt = A.run_tool(D, "receivables_payables", {"entity": "group", "side": "payables"})["result"]["past_credit_terms"]
    assert pt["total_past_terms"] == "AED 1.31m" and pt["largest"][0]["name"] == "Citrus Coast Concentrates"
    spice = next(x for x in pt["largest"] if x["name"] == "Spice Route Importers")
    assert spice["credit_terms"] == "45 days" and spice["possibly_past_terms"] == "AED 172k"
    w = A.run_tool(D, "what_if", {"entity": "Dune & Date Foods",
                                  "changes": [{"target": "all", "lever": "volume", "pct": -100}]})["result"]
    assert w["revenue_change_total"] == "−AED 19.93m" and w["full_year_revenue_latest_estimate_after"] == "AED 95.67m"
    assert w["group_full_year_revenue_latest_estimate_after"] == "AED 181.83m"
    h = A.run_tool(D, "what_if", {"entity": "Dune & Date Foods", "start_month": "December",
                                  "headcount_changes": [{"department": "Finance", "change": -1}]})["result"]
    assert h["changes"][0]["cost_per_head_month"] == "AED 19,285" and "revenue_change_total" not in h
    assert A._A(0.2) == "AED 0"


@case("Live run 11 Dec (log 11): the measure named in the sentence before counts; a bare figure still fails",
      "Challenging")
def _():
    log = Path(__file__).resolve().parent / "testdata" / "ask_answers_log11.json"
    for a in json.loads(log.read_text()):
        assert not any(e["rule"] == "vague_forecast" for e in A.check_answer(a["answer"], [])["errors"]), a["q"]
    import fai_commentary_check as chk   # report commentary still checked; Ask FAI no longer (11 Dec decision)
    for bad in ("The full-year forecast is AED 9.21m.", "The group latest estimate is AED 4.38m.",
                "Revenue is up.\nThe forecast is AED 9.21m."):
        assert any(e["rule"] == "vague_forecast" for e in chk.style_errors([("x", bad, None)])), bad
        assert A.check_answer(bad, [{"x": "AED 9.21m AED 4.38m"}])["status"] == "PASS", bad
    assert A.check_answer("The full-year forecast is AED 9.99m.", [{"x": "AED 9.21m"}])["status"] == "FAIL"


@case("Live run 12 Dec (log 12): the group outlook shows head-office costs as costs, not profit", "Challenging")
def _():
    rows = A.run_tool(D, "full_year_outlook", {"entity": "group"})["result"]["by_subsidiary"]
    hq = next(r for r in rows if r["entity"] == "Head office")
    assert "operating_profit_latest_estimate" not in hq
    assert hq["head_office_costs_latest_estimate"] == "AED 5.87m" and hq["costs_vs_budget"] == "AED 108k over budget"
    ddf = next(r for r in rows if r["entity"] == "Dune & Date Foods")
    assert ddf["operating_profit_latest_estimate"] == "AED 8.57m"
    flag = A.run_tool(D, "balance_sheet", {"entity": "group"})["result"]["flags"][0]["impact"]
    assert flag == "AED 1.94m over 90 days at the customers named (all customers: AED 2.04m)"


if __name__ == "__main__":
    w = max(len(r[1]) for r in results)
    for kind, name, status, detail in results:
        print(f"[{status}] {kind:<11} {name:<{w}} {detail}")
    n_pass = sum(r[2] == "PASS" for r in results)
    print(f"\n{n_pass}/{len(results)} passed")
    Path("out").mkdir(exist_ok=True)
    Path("out/test_log_ask.json").write_text(json.dumps(
        [dict(zip(["type", "case", "result", "detail"], r)) for r in results], indent=2))
