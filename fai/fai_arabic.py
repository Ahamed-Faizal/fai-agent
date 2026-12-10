"""
fai_arabic.py - Arabic executive summary (MIS, BRM) and Arabic answers in Ask FAI.

Claude does not write the Arabic from the data. It translates the executive summary that already passed FAI's
checks in English, with a fixed finance glossary, and code then confirms the Arabic carries exactly the same
numbers (same values, same units) as the English. If it does not after one rewrite, the pack goes ahead in
English only: the Arabic page is never allowed to differ from the approved English.

Number style (UAE business Arabic): Western digits, amounts as "4.71 مليون درهم" / "158 ألف درهم",
percentages "18.8%". Company and product names stay in English.
"""
from __future__ import annotations

import json
import re
from collections import Counter

import fai_llm as llm

GLOSSARY = {
    "Revenue": "الإيرادات",
    "Cost of goods sold": "تكلفة البضاعة المباعة",
    "Gross profit": "إجمالي الربح",
    "Gross margin": "هامش الربح الإجمالي",
    "G&A (general and administrative expenses)": "المصاريف العمومية والإدارية",
    "Payroll": "الرواتب",
    "Operating profit": "الربح التشغيلي",
    "Operating costs": "التكاليف التشغيلية",
    "Budget": "الموازنة",
    "ahead of budget / over budget (costs)": "أعلى من الموازنة",
    "behind budget / below budget / under budget (costs)": "أقل من الموازنة",
    "Variance": "الانحراف عن الموازنة",
    "Year to date (YTD)": "منذ بداية السنة",
    "Full year": "السنة الكاملة",
    "Full-year operating profit (forecast)": "الربح التشغيلي المتوقع للسنة الكاملة",
    "Latest estimate": "أحدث تقدير",
    "Forecast": "التوقعات",
    "Purchase costs / unit costs": "تكاليف الشراء",
    "Price": "السعر", "Volume": "الكميات",
    "Finance Manager": "المدير المالي",
    "Group CFO": "المدير المالي للمجموعة",
    "Head office": "المكتب الرئيسي",
    "Group": "المجموعة", "Subsidiary": "الشركة التابعة",
    "Trade receivables": "الذمم المدينة التجارية",
    "Trade payables": "الذمم الدائنة التجارية",
    "Inventory / stock": "المخزون",
    "Stock near expiry": "المخزون القريب من انتهاء الصلاحية",
    "Cash": "النقد", "Cash from operations": "التدفق النقدي من العمليات",
    "Working capital": "رأس المال العامل",
    "Days sales outstanding / cash conversion cycle": "متوسط فترة التحصيل / دورة التحويل النقدي",
    "Headcount": "عدد الموظفين", "Emiratisation": "التوطين", "Emirati": "مواطن إماراتي",
    "Intercompany": "المعاملات بين شركات المجموعة",
    "Eliminations": "الاستبعادات", "Consolidated": "الموحّدة",
    "Overtime": "العمل الإضافي",
    "Sensitivity / management lever": "إجراء إداري",
    "Board": "مجلس الإدارة",
    "Carbonates": "المشروبات الغازية", "Dates": "التمور", "Rice": "الأرز", "Water": "المياه",
    "Juices": "العصائر", "Energy drinks": "مشروبات الطاقة",
}

STYLE = """Number style: Western digits only (0-9), never Arabic-Indic digits.
- Amounts: "4.71 مليون درهم" for AED 4.71m, "158 ألف درهم" for AED 158k, "250 درهم" for AED 250.
- Percentages exactly as in the English: "18.8%". Keep every number exactly as written in the English
  (same digits, same decimals); do not round, convert m to k, add or drop a number.
- Company names, product names and codes stay in English (Dune & Date Foods, Mirage Sips, Karak Chai 250ml x12).
- Modern Standard Arabic in a concise business register, as a CFO briefing for a UAE family-business board."""

SYSTEM = f"""You translate FAI's approved English executive summary into Arabic for the owners and board of a UAE
company. Translate faithfully: same facts, same order, same numbers, nothing added or left out, no comments.

Use these terms (English -> Arabic):
{json.dumps(GLOSSARY, ensure_ascii=False, indent=1)}

{STYLE}

Return JSON only: {{"headline": "...", "key_messages": ["...", "..."]}} with exactly as many key messages as the
English, in the same order."""

ASK_RULE = """- If the question is written in Arabic, answer in Arabic (Modern Standard Arabic, concise business register)
  and use these terms: """ + "; ".join(f"{k} = {v}" for k, v in list(GLOSSARY.items())[:30]) + """.
  Amounts as "4.71 مليون درهم" (AED 4.71m) and "158 ألف درهم" (AED 158k), percentages "18.8%", Western digits
  only; company and product names in English. Copy the figures from the tools exactly, as in English."""

NOTE_AR = "ترجمة FAI للملخص التنفيذي المعتمد باللغة الإنجليزية؛ تحقّق FAI آلياً من تطابق جميع الأرقام مع النص الإنجليزي."
NOTE_EN = "Translated by FAI from the approved English executive summary; every number checked against the English."

ARABIC_INDIC = re.compile(r"[٠-٩۰-۹]")
ARABIC_LETTER = re.compile(r"[؀-ۿ]")
_NUM = r"(\d[\d,]*(?:\.\d+)?)"
EN_TOK = re.compile(_NUM + r"\s?(m\b|k\b|bn\b|%|pts\b)?")
AR_TOK = re.compile(r"(%\s?)?" + _NUM + r"\s?(مليون|مليار|ألف|آلاف|%|m\b|k\b)?")
AR_UNIT = {"مليون": "m", "مليار": "bn", "ألف": "k", "آلاف": "k", "%": "%", "m": "m", "k": "k"}


def numbers_en(text: str) -> Counter:
    return Counter((float(n.replace(",", "")), u or "") for n, u in EN_TOK.findall(text or ""))


def numbers_ar(text: str) -> Counter:
    out = Counter()
    for pre, n, u in AR_TOK.findall(text or ""):
        unit = AR_UNIT.get(u, "") or ("%" if pre.strip() == "%" else "")
        out[(float(n.replace(",", "")), unit)] += 1
    return out


def _fmt(c: Counter) -> str:
    return ", ".join(f"{v:g}{u}" + (f" x{k}" if k > 1 else "") for (v, u), k in sorted(c.items()))


def check(en: dict, ar: dict) -> dict:
    """The Arabic must carry exactly the English numbers, item by item, in Western digits."""
    errors = []
    if not isinstance(ar, dict) or not isinstance(ar.get("key_messages"), list) or not ar.get("headline"):
        return {"status": "FAIL", "errors": [{"rule": "schema", "where": "output",
                                              "detail": "need headline and key_messages"}]}
    pairs = [("headline", en["headline"], ar["headline"])]
    if len(ar["key_messages"]) != len(en["key_messages"]):
        errors.append({"rule": "count", "where": "key_messages",
                       "detail": f"{len(ar['key_messages'])} key messages, the English has {len(en['key_messages'])}"})
    pairs += [(f"key_messages[{i}]", e, a) for i, (e, a) in enumerate(zip(en["key_messages"], ar["key_messages"]))]
    n = 0
    for where, e, a in pairs:
        if not ARABIC_LETTER.search(a or ""):
            errors.append({"rule": "not_arabic", "where": where, "detail": "no Arabic text"})
        if ARABIC_INDIC.search(a or ""):
            errors.append({"rule": "digits", "where": where, "detail": "use Western digits 0-9 only"})
        ne, na = numbers_en(e), numbers_ar(ARABIC_INDIC.sub("", a or ""))
        n += sum(ne.values())
        if ne != na:
            errors.append({"rule": "numbers_differ", "where": where,
                           "detail": f"missing or changed: {_fmt(ne - na) or 'none'}; not in the English: "
                                     f"{_fmt(na - ne) or 'none'}"})
    return {"status": "PASS" if not errors else "FAIL", "numbers_checked": n, "errors": errors}


def translate(client, summary: dict, model: str = llm.DEFAULT_MODEL, effort: str | None = "low",
              demo: dict | None = None) -> dict:
    """Returns {"status": PASS | failed, "summary_ar", "check", "calls"}. demo = pre-written Arabic (no client)."""
    en = {"headline": summary["headline"], "key_messages": list(summary.get("key_messages", []))}
    if client is None:
        if not demo:
            return {"status": "failed", "summary_ar": None, "check": {"status": "FAIL", "errors": [
                {"rule": "no_demo", "where": "demo", "detail": "no demo Arabic summary for this pack"}]}, "calls": []}
        c = check(en, demo)
        return {"status": "PASS" if c["status"] == "PASS" else "failed", "summary_ar": demo if c["status"] == "PASS"
                else None, "check": c, "calls": []}
    msgs = [{"role": "user", "content": "Translate this executive summary. JSON only.\n\n"
             + json.dumps(en, ensure_ascii=False, indent=1)}]
    calls, ar, c = [], None, None
    for attempt in (1, 2):
        text, usage, secs, stop = llm._call(client, model, SYSTEM, msgs, effort)
        call = {"attempt": attempt, "model": model, "effort": effort, **usage, "seconds": secs,
                "cost_usd": llm.cost_usd(model, usage), "stop_reason": stop}
        try:
            ar = llm.parse_json(text)
            c = check(en, ar)
        except (json.JSONDecodeError, ValueError, TypeError, AttributeError, KeyError) as e:
            ar, c = None, {"status": "FAIL", "errors": [{"rule": "invalid_json", "where": "output", "detail": str(e)}]}
        call["check"] = c["status"]
        call["error_detail"] = "; ".join(f"{e['rule']} @ {e['where']}: {e['detail']}" for e in c["errors"][:6])
        calls.append(call)
        if c["status"] == "PASS":
            return {"status": "PASS", "summary_ar": ar, "check": c, "calls": calls}
        msgs = msgs + [{"role": "assistant", "content": text},
                       {"role": "user", "content": "FAI's checker found these problems. Return the full corrected "
                        "JSON only, with exactly the English numbers:\n" + json.dumps(c["errors"], ensure_ascii=False)}]
    return {"status": "failed", "summary_ar": None, "check": c, "calls": calls}
