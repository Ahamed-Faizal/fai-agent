"""
FAI Sub. Agent - Commentary checker (guardrail)

Runs after Claude writes commentary and before the Finance Manager sees it.
Rejects commentary that:
  1. quotes a number that is not in the data package (invented or recalculated),
  2. uses a direction word that contradicts the sign of the variance,
  3. claims a Finance Manager reason that was never supplied,
  4. leaves a "to confirm" driver without a question to the Finance Manager,
  5. skips a required item (top drivers, always-explain, borderline).

If the check fails, the errors are sent back to Claude for one rewrite; a second
failure stops the run and flags it for a person (see Instruction Manual s.8).
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from fai_format import AMT_RE

M_RE = re.compile(r"AED\s?([\d,]+(?:\.\d+)?)\s?m\b")
K_RE = re.compile(r"AED\s?([\d,]+(?:\.\d+)?)\s?k\b")
AED_RE = re.compile(r"AED\s?([\d,]+(?:\.\d+)?)(?!\s?[mk]\b)(?![\d.,])")
PCT_RE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s?%")
PTS_RE = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s?pts\b")

SECTION_TO_AREA = {"revenue": "revenue", "gross_profit": "gross_profit", "ga": "ga", "payroll": "payroll"}
OPPOSITE = {
    "favourable": [r"\badverse\b"],
    "adverse": [r"(?<!un)\bfavourable\b"],
    "ahead of budget": [r"\bbehind budget\b", r"\bbelow budget\b"],
    "behind budget": [r"\bahead of budget\b", r"\babove budget\b"],
    "over budget": [r"\bunder budget\b", r"\bbelow budget\b"],
    "under budget": [r"\bover budget\b", r"\babove budget\b"],
}


def _num(s: str) -> float:
    return float(s.replace(",", ""))


def allowed_numbers(payload: dict) -> dict:
    """Every number Claude may quote, grouped by the unit it must be quoted in."""
    a = {"m": set(), "k": set(), "aed": set(), "pct": set(), "pts": set()}

    def walk(node, key=""):
        if isinstance(node, dict):
            for kk, v in node.items():
                walk(v, kk)
            return
        if isinstance(node, list):
            for v in node:
                walk(v, key)
            return
        if isinstance(node, str) and AMT_RE.match(node):
            unit = node[-1]
            a[unit].add(round(abs(float(node[:-1])), 2 if unit == "m" else 0))
            return
        if isinstance(node, str):
            # figures written into text by the code or the Finance Manager, e.g. a decision's impact
            # "+AED 252k full-year group operating profit" or an assumption "Latest-month run-rate +10%"
            for mt in M_RE.finditer(node):
                a["m"].add(round(_num(mt.group(1)), 2))
            for mt in K_RE.finditer(node):
                a["k"].add(round(_num(mt.group(1))))
            for mt in PCT_RE.finditer(node):
                a["pct"].add(round(_num(mt.group(1)), 3))
            for mt in AED_RE.finditer(node):
                a["aed"].add(round(_num(mt.group(1)), 2))
            return
        if isinstance(node, bool) or not isinstance(node, (int, float)):
            return
        v = abs(float(node))
        if key.endswith("_m"):
            a["m"].add(round(v, 2))
        elif key.endswith("_k") or "_k_" in key or key in ("volume", "mix", "price", "new_or_lost", "new_or_lost_skus",
                                            "unit_cost"):
            a["k"].add(round(v))
        elif key.endswith("_aed") or key.startswith(("avg_price", "unit_cost", "cost_per_head")):
            a["aed"].add(round(v, 2))
        elif "pct" in key:
            a["pct"].update({round(v, 1), round(v, 2), round(v, 3)})
        elif key in ("actual", "budget") or key.startswith("gp_margin"):
            a["pct"].add(round(v, 1))   # margins
        elif key == "variance_pts":
            a["pct"].add(round(v, 1))     # margin change is quoted as % (house style)

    walk(payload)
    # policy constants that may always be quoted: the materiality limits
    a["pct"].add(5.0)
    a["k"].add(50)
    return a


def _texts(c: dict):
    """Yield (location, text, driver) for every text field."""
    es = c.get("executive_summary", {})
    yield "executive_summary.headline", es.get("headline", ""), None
    for i, t in enumerate(es.get("key_messages", [])):
        yield f"executive_summary.key_messages[{i}]", t, None
    for sec, body in c.get("sections", {}).items():
        yield f"sections.{sec}.overview", body.get("overview", ""), None
        for d in body.get("drivers", []):
            yield f"sections.{sec}.drivers[{d.get('id')}]", d.get("text", ""), (sec, d)
    yield "intercompany_note", c.get("intercompany_note", ""), None
    for i, t in enumerate(c.get("data_notes", [])):
        yield f"data_notes[{i}]", t, None
    for q in c.get("open_questions", []):
        yield f"open_questions[{q.get('id')}]", q.get("question", ""), None
    for sec, body in c.get("sections", {}).items():
        yield f"sections.{sec}.title", body.get("title", ""), None
    ol = c.get("outlook") or {}
    yield "outlook.title", ol.get("title", ""), None
    yield "outlook.overview", ol.get("overview", ""), None
    for i, t in enumerate(ol.get("risks_opportunities", [])):
        yield f"outlook.risks_opportunities[{i}]", t, None
    yield "outlook.sensitivity", ol.get("sensitivity", ""), None
    for i, a in enumerate(c.get("actions", [])):
        yield f"actions[{i}].action", a.get("action", ""), None
    import fai_wc
    yield from fai_wc.texts(c)


# Word limits keep the report crisp for C-suite readers (CFO feedback, Nov 2026)
WORD_LIMITS = [  # (location prefix, max words)
    ("executive_summary.headline", 25), ("executive_summary.key_messages", 22),
    (".title", 12), (".overview", 32), (".drivers[", 28), ("outlook.overview", 32),
    ("outlook.risks_opportunities", 22), ("outlook.sensitivity", 28), ("actions[", 16),
    ("data_notes", 28), ("intercompany_note", 25), ("open_questions", 30),
]
MAX_ITEMS = {"key_messages": 4, "risks_opportunities": 3, "actions": 6, "data_notes": 3}


def length_errors(c: dict, texts) -> list:
    """Over-length lines. Claude is asked for the limit; up to WORD_SLACK words over still passes, because a
    rejection costs a full rewrite for a word or two (live run 29 Dec, log 14)."""
    from fai_wc import WORD_SLACK
    errs = []
    for loc, text, _ in texts:
        n = len(text.split())
        for prefix, lim in WORD_LIMITS:
            if prefix in loc and n > lim + WORD_SLACK:
                errs.append({"rule": "too_long", "where": loc, "detail": f"{n} words (limit {lim})"})
                break
    counts = {"key_messages": len(c.get("executive_summary", {}).get("key_messages", [])),
              "risks_opportunities": len((c.get("outlook") or {}).get("risks_opportunities", [])),
              "actions": len(c.get("actions", [])), "data_notes": len(c.get("data_notes", []))}
    for k, n in counts.items():
        if n > MAX_ITEMS[k]:
            errs.append({"rule": "too_many_items", "where": k, "detail": f"{n} items (limit {MAX_ITEMS[k]})"})
    return errs


def style_errors(texts) -> list:
    """House style: m from 1,000,000 up, k below; % not pts; 'operating profit'; plain wording."""
    errs = []
    for loc, text, _ in texts:
        for mt in M_RE.finditer(text):
            if _num(mt.group(1)) < 1:
                errs.append({"rule": "unit_style", "where": loc, "detail": f"'{mt.group(0)}' is below 1m: write it in k"})
        for mt in K_RE.finditer(text):
            if _num(mt.group(1)) >= 1000:
                errs.append({"rule": "unit_style", "where": loc, "detail": f"'{mt.group(0)}' is 1m or more: write it in m"})
        for mt in re.finditer(r"(?<![\w.])\d+\.\d{2,}\s?%", text):
            if not any(w in text.lower() for w in ("unrounded", "borderline")):
                errs.append({"rule": "unit_style", "where": loc,
                             "detail": f"'{mt.group(0)}': write percentages with one decimal"})
        if PTS_RE.search(text):
            errs.append({"rule": "unit_style", "where": loc, "detail": "use % for margin changes, not pts"})
        low = text.lower()
        if "operating result" in low:
            errs.append({"rule": "terminology", "where": loc, "detail": "use 'operating profit'"})
        for phrase in ("unit costs cost", "unit cost cost", "rice unit costs"):
            if phrase in low:
                errs.append({"rule": "plain_language", "where": loc, "detail": f"unclear wording: '{phrase}'"})
        # MIS review 10 Dec: never a bare "forecast": say forecast of what (operating profit, revenue ...)
        sents = []  # (sentence, previous sentence on the same line): "... rent expense ... The latest estimate is X"
        for line in low.splitlines():
            prev = ""
            for sent in re.split(r"(?<=[.;!?])\s+", line):
                sents.append((sent, prev))
                prev = sent
        for sent, prev in sents:
            # only where a forecast figure is quoted (live run 10 Dec: "not in the approved forecast" is fine), and
            # "forecast <noun>" names its measure (log 7: "forecast rent expense is AED 4.38m" is clear)
            bare = any(m.group(1) in FORECAST_STOP or re.match(r"[\d+\-–]", m.group(1))
                       for m in re.finditer(r"\bforecast(?:ed)?\b\s*([^\s,.;:]*)", sent))
            if (bare or re.search(r"\b(outlook|latest estimate)\b[^.;]*\baed\b", sent)) \
                    and re.search(r"\baed\b|\d[\d.,]*\s*(%|m\b|k\b|bn\b)", sent) \
                    and not FORECAST_MEASURE_RE.search(sent) \
                    and not FORECAST_MEASURE_RE.search(prev):
                # the measure may be named in the sentence before, on the same line (log 11: "Forecast rent
                # expense is on budget for the full year. The group latest estimate is AED 4.38m ...")
                errs.append({"rule": "vague_forecast", "where": loc,
                             "detail": "say what is forecast, e.g. 'forecast operating profit' or 'forecast revenue'"})
            if re.search(r"\b(is|are) forecast(ed)?\b", sent):
                errs.append({"rule": "vague_forecast", "where": loc,
                             "detail": "write 'forecast operating profit is ...', not '... is forecast ...'"})
    return errs


FORECAST_MEASURE_RE = re.compile(r"\b(profit|revenue|sales|margin|costs?|payroll|g&a|expenses?|headcount|volumes?|"
                                 r"cash|price|prices|rent|rental)\b")
# words after "forecast" that leave it unnamed: "the forecast is AED 9.21m", "forecast of AED ..."
FORECAST_STOP = {"", "is", "are", "was", "were", "of", "for", "at", "to", "in", "on", "by", "from", "and", "with",
                 "aed", "shows", "show", "stands", "remains", "would", "will", "gives", "totals", "total", "comes",
                 "period", "figure", "number", "amount", "position", "outcome", "result", "results"}


def _in(val: float, pool: set, tol: float) -> bool:
    return any(abs(val - p) <= tol for p in pool)


def check(commentary: dict, payload: dict) -> dict:
    all_text = json.dumps(commentary, ensure_ascii=False)
    allowed = allowed_numbers(payload)
    errors, warnings, n_numbers = [], [], 0

    drivers = {area: {d["id"]: d for d in payload["drivers"][area]["top"]}
               for area in payload["drivers"]}

    # 1. numbers
    for loc, text, _ in _texts(commentary):
        for rx, unit, tol in ((M_RE, "m", 0.0051), (K_RE, "k", 0.51), (AED_RE, "aed", 0.0051),
                              (PCT_RE, "pct", 0.051), (PTS_RE, "pts", 0.051)):
            for mt in rx.finditer(text):
                n_numbers += 1
                val = _num(mt.group(1))
                if unit == "aed" and val in (0,):
                    continue
                if not _in(val, allowed[unit], tol):
                    errors.append({"rule": "number_not_in_data", "where": loc,
                                   "detail": f"'{mt.group(0)}' is not in the data package"})

    errors += style_errors(list(_texts(commentary)))

    # MIS review 9 Dec: "higher purchase costs reduced gross profit by AED 2.28m" while gross profit fell AED 1.56m.
    # A bridge effect larger than the total may only be quoted together with the total.
    item_amounts = {str(d.get("variance_aed", "")).lstrip("-") for a in payload.get("drivers", {}).values()
                    for d in a.get("top", [])}        # an item's own variance may equal a bridge effect (new SKU)
    for bridge, total_key in (("gp_bridge_aed", "gross_profit"), ("revenue_bridge_aed", "revenue")):
        total = str(payload.get("pnl_summary", {}).get(total_key, {}).get("variance_aed", "")).lstrip("-")
        if not total:
            continue
        for eff, val in (payload.get(bridge) or {}).items():
            v = str(val).lstrip("-")
            if v in item_amounts:
                continue
            if _num(re.sub(r"[mk]$", "", v)) * (1e6 if v.endswith("m") else 1e3) <= \
                    _num(re.sub(r"[mk]$", "", total)) * (1e6 if total.endswith("m") else 1e3):
                continue
            for loc, text, _ in _texts(commentary):
                if ".drivers[" in loc:      # a driver quotes its own variance, which can equal a bridge effect
                    continue
                if re.search(rf"AED {re.escape(v)}\b", text) and f"AED {total}" not in text:
                    errors.append({"rule": "bridge_without_total", "where": loc,
                                   "detail": f"quotes the {eff.replace('_', ' ')} effect AED {v} without the total "
                                             f"{total_key.replace('_', ' ')} movement AED {total}"})

    # 2-4. drivers: direction, reasons, questions
    q_ids = {q.get("id") for q in commentary.get("open_questions", [])}
    for sec, body in commentary.get("sections", {}).items():
        area = SECTION_TO_AREA.get(sec)
        for d in body.get("drivers", []):
            src = drivers.get(area, {}).get(d.get("id"))
            if src is None:
                errors.append({"rule": "unknown_driver", "where": f"sections.{sec}",
                               "detail": f"driver id {d.get('id')} is not in the top drivers for {sec}"})
                continue
            # the direction lives in the opening clause; effects that offset it may follow after ':' ';' or
            # ', offset by' (live run 7 Dec: "AED 579k ahead of budget; ... offset by higher cost, adverse")
            first = re.split(r"(?<=[.!?])\s|[:;]\s|,\s(?=(?:partly\s)?offset|but\s|while\s)",
                             d.get("text", ""), maxsplit=1)[0].lower()
            for word in (src["direction"], src["position"]):
                for bad in OPPOSITE.get(word, []):
                    if re.search(bad, first):
                        errors.append({"rule": "direction_contradiction", "where": f"sections.{sec}.drivers[{src['id']}]",
                                       "detail": f"data says '{word}' but text says '{re.search(bad, first).group(0)}'"})
            if d.get("reason_status") == "fm_supplied" and not src.get("fm_reason"):
                errors.append({"rule": "invented_reason", "where": f"sections.{sec}.drivers[{src['id']}]",
                               "detail": "marked fm_supplied but the Finance Manager gave no reason"})
            if d.get("reason_status") == "to_confirm" and src["id"] not in q_ids:
                errors.append({"rule": "missing_question", "where": f"sections.{sec}.drivers[{src['id']}]",
                               "detail": "reason is to be confirmed but no open question was raised"})

    # 5. coverage
    for area, items in drivers.items():
        got = {d.get("id") for d in commentary.get("sections", {}).get(area, {}).get("drivers", [])}
        for i in items:
            if i not in got:
                errors.append({"rule": "missing_driver", "where": f"sections.{area}",
                               "detail": f"top driver {i} ({items[i]['item']}) has no commentary"})
    for a in payload.get("always_explain", []) + payload.get("borderline", []):
        if a["item"] not in all_text and a["id"] not in all_text:
            errors.append({"rule": "missing_required_item", "where": "data_notes",
                           "detail": f"{a['item']} must be explained"})

    errors += length_errors(commentary, list(_texts(commentary)))
    if payload.get("working_capital"):            # balance sheet headlines (fai_wc)
        import fai_wc
        errors += fai_wc.check(commentary.get("working_capital"), payload["working_capital"])
    # decisions: only rule-based candidates, each one worded once
    cand = {x["id"] for x in payload.get("decision_candidates", [])}
    got = [a.get("id") for a in commentary.get("actions", [])]
    for a in got:
        if a not in cand:
            errors.append({"rule": "decision_not_in_rules", "where": "actions",
                           "detail": f"decision {a!r} is not one of the rule-based candidates"})
    for cid in cand - set(got):
        errors.append({"rule": "missing_decision", "where": "actions", "detail": f"candidate {cid} has no wording"})
    for x in payload.get("largest_moves_not_material", []):
        if x["item"] not in all_text:
            errors.append({"rule": "missing_large_move", "where": f"sections.{x['area']}",
                           "detail": f"{x['item']} moved {x['variance_aed']} (not material by %) but is not mentioned"})
    for sec, body in commentary.get("sections", {}).items():
        if not body.get("title"):
            errors.append({"rule": "missing_title", "where": f"sections.{sec}.title",
                           "detail": "each section needs a message-style title"})
    if payload.get("outlook"):
        ol = commentary.get("outlook") or {}
        if not ol.get("overview"):
            errors.append({"rule": "missing_outlook", "where": "outlook",
                           "detail": "a forecast exists but the outlook commentary is missing"})
        else:
            first = re.split(r"(?<=[.!?])\s", ol["overview"], maxsplit=1)[0].lower()
            d = payload["outlook"]["pnl"]["operating_profit"]["direction"]
            bad = r"\babove budget\b|\bahead of budget\b" if d == "adverse" else r"\bbelow budget\b|\bbehind budget\b"
            if re.search(bad, first):
                errors.append({"rule": "direction_contradiction", "where": "outlook.overview",
                               "detail": f"full-year outlook is {d} but the text says otherwise"})
        if payload["outlook"].get("sensitivity") and not ol.get("sensitivity"):
            errors.append({"rule": "missing_sensitivity", "where": "outlook.sensitivity",
                           "detail": "the sensitivity is not described"})
    return {"status": "PASS" if not errors else "FAIL", "numbers_checked": n_numbers,
            "errors": errors, "warnings": warnings}


if __name__ == "__main__":
    c = json.loads(Path(sys.argv[1]).read_text())
    p = json.loads(Path(sys.argv[2]).read_text())
    print(json.dumps(check(c, p), indent=2))


def check_numbers(commentary: dict, payload: dict) -> dict:
    """Generic number check for any commentary object (used for the group report)."""
    allowed = allowed_numbers(payload)
    errors, n = [], 0

    def strings(node, where=""):
        if isinstance(node, dict):
            for kk, v in node.items():
                yield from strings(v, f"{where}.{kk}" if where else kk)
        elif isinstance(node, list):
            for i, v in enumerate(node):
                yield from strings(v, f"{where}[{i}]")
        elif isinstance(node, str):
            yield where, node

    for loc, text in strings(commentary):
        for rx, unit, tol in ((M_RE, "m", 0.0051), (K_RE, "k", 0.51), (AED_RE, "aed", 0.0051),
                              (PCT_RE, "pct", 0.051), (PTS_RE, "pts", 0.051)):
            for mt in rx.finditer(text):
                n += 1
                if not _in(_num(mt.group(1)), allowed[unit], tol):
                    errors.append({"rule": "number_not_in_data", "where": loc,
                                   "detail": f"'{mt.group(0)}' is not in the data package"})
    texts = [(loc, t, None) for loc, t in strings(commentary) if not loc.startswith("working_capital.")]
    errors += length_errors(commentary, texts)
    errors += style_errors(texts + list(__import__("fai_wc").texts(commentary)))
    if payload.get("working_capital"):            # balance sheet headlines (fai_wc), own word limits
        import fai_wc
        errors += fai_wc.check(commentary.get("working_capital"), payload["working_capital"])
    cand = {x["id"] for x in payload.get("decision_candidates", [])}
    got = [a.get("id") for a in commentary.get("actions", [])]
    errors += [{"rule": "decision_not_in_rules", "where": "actions", "detail": f"{a!r} is not a rule-based candidate"}
               for a in got if a not in cand]
    errors += [{"rule": "missing_decision", "where": "actions", "detail": f"candidate {x} has no wording"}
               for x in cand - set(got)]
    for loc, t, _ in texts:
        if loc.startswith("titles.") and len(t.split()) > 12 + __import__("fai_wc").WORD_SLACK:
            errors.append({"rule": "too_long", "where": loc, "detail": f"{len(t.split())} words (limit 12)"})
    return {"status": "PASS" if not errors else "FAIL", "numbers_checked": n, "errors": errors}
