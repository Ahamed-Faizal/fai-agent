"""
Effort comparison: the same subsidiary commentary written at low, medium and high effort, several times each.

Measures, per run: passed the checker first time, attempts, tokens, cost and seconds; then a blind review
(a separate Claude call that sees the data and one draft at a time, never the effort level) scores each
passing commentary 1-5 on what a CFO cares about. Used to choose FAI's settings with evidence.
"""
from __future__ import annotations

import json
import time

import fai_llm as llm

JUDGE_SYSTEM = """You are a Group CFO reviewing a draft month-end commentary for a subsidiary's YTD MIS/BRM report.
The calculated figures are in <data_package>; the draft is in <draft>. The figures have already been checked by
code, so do not re-check arithmetic. Judge the writing as a CFO would, scoring each 1 (poor) to 5 (excellent):
- emphasis: leads with what matters most for operating profit; nothing important buried or missing
- insight: links causes across lines (e.g. one cost driver behind several variances) instead of listing lines
- clarity: plain, concise finance language an executive can read in one pass
- actionability: decisions and outlook are specific and useful for management
Return JSON only: {"emphasis": n, "insight": n, "clarity": n, "actionability": n,
"comment": "one sentence on the biggest strength or weakness"}"""
CRITERIA = ["emphasis", "insight", "clarity", "actionability"]


def _words(c: dict) -> int:
    n = 0

    def walk(x):
        nonlocal n
        if isinstance(x, dict):
            for k, v in x.items():
                if k not in ("id", "reason_status"):
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
        elif isinstance(x, str):
            n += len(x.split())
    walk(c)
    return n


def judge(client, payload: dict, commentary: dict, model: str, effort: str = "medium") -> dict:
    msg = [{"role": "user", "content": "<data_package>\n" + json.dumps(payload, ensure_ascii=False)
            + "\n</data_package>\n<draft>\n" + json.dumps(commentary, ensure_ascii=False, indent=1) + "\n</draft>"}]
    text, usage, secs, _ = llm._call(client, model, JUDGE_SYSTEM, msg, effort)
    try:
        scores = llm.parse_json(text)
        scores = {k: scores.get(k) for k in CRITERIA + ["comment"]}
    except Exception:  # noqa: BLE001
        scores = {"comment": "review could not be read"}
    return {"scores": scores, "cost_usd": llm.cost_usd(model, usage), "seconds": secs}


def run_comparison(client, prep: dict, check_fn, efforts=("low", "medium", "high"), runs: int = 3,
                   model: str = llm.DEFAULT_MODEL, blind_review: bool = True, progress=None) -> dict:
    out = {"entity": prep["res"]["header"]["company_name"], "model": model, "runs_per_effort": runs,
           "started_at": time.strftime("%Y-%m-%d %H:%M:%S"), "runs": []}
    total = len(efforts) * runs
    i = 0
    for r in range(1, runs + 1):          # interleave efforts so time-of-day effects are shared
        for eff in efforts:
            i += 1
            if progress:
                progress(i, total, eff, r)
            res = llm.write_commentary(client, "sub", prep["payload"], check_fn, model=model, effort=eff)
            calls = res["calls"]
            row = {"effort": eff, "run": r, "status": res["status"],
                   "first_time_pass": calls[0]["check"] == "PASS",
                   "attempts": len(calls),
                   "first_attempt_issues": calls[0].get("error_detail", ""),
                   "input_tokens": sum(c["input_tokens"] for c in calls),
                   "output_tokens": sum(c["output_tokens"] for c in calls),
                   "seconds": round(sum(c["seconds"] for c in calls), 1),
                   "cost_usd": round(sum(c.get("cost_usd") or 0 for c in calls), 4),
                   "numbers_traced": res["check"].get("numbers_checked") if res["status"] == "PASS" else None,
                   "words": _words(res["commentary"]) if res.get("commentary") else None,
                   "headline": (res.get("commentary") or {}).get("executive_summary", {}).get("headline"),
                   "key_messages": (res.get("commentary") or {}).get("executive_summary", {}).get("key_messages"),
                   "commentary": res.get("commentary")}
            if blind_review and res["status"] == "PASS":
                j = judge(client, prep["payload"], res["commentary"], model)
                row.update({f"review_{k}": j["scores"].get(k) for k in CRITERIA})
                row["review_comment"] = j["scores"].get("comment")
                row["review_cost_usd"] = j["cost_usd"]
            out["runs"].append(row)
    out["summary"] = summarise(out["runs"], efforts)
    return out


def summarise(rows: list, efforts=("low", "medium", "high")) -> list:
    summ = []
    for eff in efforts:
        rs = [r for r in rows if r["effort"] == eff]
        if not rs:
            continue
        ok = [r for r in rs if r["status"] == "PASS"]

        def avg(key, pool=rs, dp=1):
            vals = [r[key] for r in pool if isinstance(r.get(key), (int, float))]
            return round(sum(vals) / len(vals), dp) if vals else None
        row = {"effort": eff, "runs": len(rs),
               "passed_first_time": f"{sum(r['first_time_pass'] for r in rs)}/{len(rs)}",
               "passed_in_the_end": f"{len(ok)}/{len(rs)}",
               "avg_attempts": avg("attempts"), "avg_seconds": avg("seconds"),
               "avg_cost_usd": avg("cost_usd", dp=3), "avg_output_tokens": avg("output_tokens", dp=0),
               "avg_words": avg("words", ok, 0)}
        for k in CRITERIA:
            row[f"review_{k}"] = avg(f"review_{k}", ok)
        scores = [row[f"review_{k}"] for k in CRITERIA if row[f"review_{k}"] is not None]
        row["review_overall"] = round(sum(scores) / len(scores), 2) if scores else None
        summ.append(row)
    return summ
