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


@case("Unknown item returns an error to Claude instead of crashing", "Challenging")
def _():
    r = A.run_tool(D, "item_detail", {"entity": "Mirage Sips", "query": "unicorn"})
    assert r["ok"] is False and "No product" in r["error"]


@case("Answer that quotes tool figures passes the checker")
def _():
    c = _Client([_tool("pnl_summary", {"entity": "group"}),
                 _text("Group operating profit is AED 13.03m, AED 6.32m behind budget.")])
    r = A.ask(c, "How is the group doing?", D, effort=None)
    assert r["status"] == "PASS" and r["check"]["numbers_checked"] == 2, r["check"]


@case("Invented number is sent back once and fixed", "Challenging")
def _():
    c = _Client([_tool("pnl_summary", {"entity": "group"}), _text("Operating profit is AED 13.10m."),
                 _text("Operating profit is AED 13.03m.")])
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


if __name__ == "__main__":
    w = max(len(r[1]) for r in results)
    for kind, name, status, detail in results:
        print(f"[{status}] {kind:<11} {name:<{w}} {detail}")
    n_pass = sum(r[2] == "PASS" for r in results)
    print(f"\n{n_pass}/{len(results)} passed")
    Path("out").mkdir(exist_ok=True)
    Path("out/test_log_ask.json").write_text(json.dumps(
        [dict(zip(["type", "case", "result", "detail"], r)) for r in results], indent=2))
