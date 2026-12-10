"""
Arabic executive summary and Arabic Ask FAI answers: the number check, the translation loop (Claude mocked),
the MIS section and the BRM slide. No network.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

sys.argv = sys.argv[:1]
import fai_arabic as AR  # noqa: E402
import fai_pipeline as P  # noqa: E402

results = []
EN = P.demo_commentary(1100)["executive_summary"]
AR_DDF = P.demo_summary_ar(1100)


def case(name, kind="Standard"):
    def deco(fn):
        try:
            fn()
            results.append((kind, name, "PASS", ""))
        except Exception as e:  # noqa: BLE001
            results.append((kind, name, "FAIL", f"{type(e).__name__}: {e}"))
        return fn
    return deco


class FakeClient:
    """Returns the given texts in turn, like client.messages.create."""
    def __init__(self, texts):
        self.texts, self.n = list(texts), 0
        self.messages = self

    def create(self, **_):
        t = self.texts[min(self.n, len(self.texts) - 1)]
        self.n += 1
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=t)], stop_reason="end_turn",
                               usage=SimpleNamespace(input_tokens=900, output_tokens=400))


@case("Demo Arabic summaries carry exactly the English numbers (subsidiaries v1/v2 and group)")
def _():
    for code, v in ((1100, 1), (1200, 1), (1200, 2), (None, 1)):
        en = P.demo_commentary(code, v)["executive_summary"]
        c = AR.check(en, P.demo_summary_ar(code))
        assert c["status"] == "PASS" and c["numbers_checked"] >= 15, (code, v, c)


@case("A changed, dropped or rescaled number fails the check", "Challenging")
def _():
    for old, new in (("1.61 مليون", "1.62 مليون"), ("158 ألف", "0.16 مليون"), (" (18.8%)", "")):
        bad = json.loads(json.dumps(AR_DDF, ensure_ascii=False).replace(old, new, 1))
        c = AR.check(EN, bad)
        assert c["status"] == "FAIL" and c["errors"][0]["rule"] == "numbers_differ", (old, c)


@case("Arabic-Indic digits, English text and a missing key message are rejected", "Challenging")
def _():
    bad = json.loads(json.dumps(AR_DDF, ensure_ascii=False))
    bad["headline"] = bad["headline"].replace("6.97", "٦٫٩٧")
    assert any(e["rule"] == "digits" for e in AR.check(EN, bad)["errors"])
    assert any(e["rule"] == "not_arabic" for e in AR.check(EN, {**AR_DDF, "headline": EN["headline"]})["errors"])
    short = {**AR_DDF, "key_messages": AR_DDF["key_messages"][:3]}
    assert any(e["rule"] == "count" for e in AR.check(EN, short)["errors"])


@case("Translation: a wrong number is sent back once with the checker's findings, then accepted", "Challenging")
def _():
    wrong = json.dumps({**AR_DDF, "headline": AR_DDF["headline"].replace("6.97", "6.79")}, ensure_ascii=False)
    fc = FakeClient([wrong, json.dumps(AR_DDF, ensure_ascii=False)])
    out = AR.translate(fc, EN, model="claude-sonnet-5-5")
    assert out["status"] == "PASS" and len(out["calls"]) == 2 and out["calls"][0]["check"] == "FAIL"
    assert "6.79" in out["calls"][0]["error_detail"]


@case("Translation that keeps failing is left out: the pack goes ahead in English", "Challenging")
def _():
    wrong = json.dumps({**AR_DDF, "headline": AR_DDF["headline"].replace("6.97", "6.79")}, ensure_ascii=False)
    out = AR.translate(FakeClient([wrong, wrong]), EN, model="claude-sonnet-5-5")
    assert out["status"] == "failed" and out["summary_ar"] is None and len(out["calls"]) == 2


@case("MIS report has the right-to-left Arabic section; BRM deck has the Arabic slide")
def _():
    import fai_deck
    from pptx import Presentation
    sys.path.insert(0, str(Path(__file__).parent))
    exec(open(Path(__file__).parent / "test_fai_ask.py").read().split("if __name__")[0], g := {})
    pk = g["D"].pack(1100)
    pk["commentary"] = {**pk["commentary"], "executive_summary_ar": AR_DDF}
    html = __import__("fai_report").build(pk, pk["commentary"], pk["commentary_check"], pk.get("backtest"))
    assert 'class="sec ar" dir="rtl"' in html and AR_DDF["headline"] in html and AR.NOTE_AR in html
    out = Path("out/test_arabic_deck.pptx")
    out.parent.mkdir(exist_ok=True)
    fai_deck.sub_deck(pk, pk["commentary"], out)
    slide = Presentation(out).slides[2]
    xml = slide.shapes._spTree.xml
    assert AR_DDF["headline"] in xml and 'rtl="1"' in xml and 'lang="ar-AE"' in xml
    no_ar = {k: v for k, v in pk["commentary"].items() if k != "executive_summary_ar"}
    assert "dir=\"rtl\"" not in __import__("fai_report").build(pk, no_ar, pk["commentary_check"])


@case("Ask FAI checks numbers in Arabic answers (مليون / ألف / درهم / %)", "Challenging")
def _():
    import fai_ask as A
    tools = [{"x": "AED 4.71m AED 158k 73.3% AED 250"}]
    ok = "Mirage Sips أقل من الموازنة بمقدار 4.71 مليون درهم، أي 73.3% من الفجوة؛ والرواتب 158 ألف درهم."
    assert A.check_answer(ok, tools)["status"] == "PASS" and A.check_answer(ok, tools)["numbers_checked"] == 3
    assert A.check_answer("الفرق 4.72 مليون درهم.", tools)["status"] == "FAIL"
    assert A.check_answer("النسبة %12.5", tools)["status"] == "FAIL"
    assert any(e["rule"] == "digits" for e in A.check_answer("الفرق ٤٫٧١ مليون درهم.", tools)["errors"])
    assert "Arabic" in A.SYSTEM and "مليون درهم" in A.SYSTEM


if __name__ == "__main__":
    w = max(len(r[1]) for r in results)
    for kind, name, status, detail in results:
        print(f"[{status}] {kind:<11} {name:<{w}} {detail}")
    n_pass = sum(r[2] == "PASS" for r in results)
    print(f"\n{n_pass}/{len(results)} passed")
    Path("out").mkdir(exist_ok=True)
    Path("out/test_log_arabic.json").write_text(json.dumps(
        [dict(zip(["type", "case", "result", "detail"], r)) for r in results], indent=2))
