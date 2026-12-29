"""
Email approval tests: sending (Resend API mocked), limits, one-time tokens, send-back rules, layouts.
No network: the transport is replaced by a fake that records the request.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.argv = sys.argv[:1]
import fai_mail as M  # noqa: E402

results = []
CFG = M.MailConfig("re_test", "FAI Approvals <approvals@mail.fai-finance.net>", "https://fai-agent.streamlit.app",
                   "owner@example.com")


def case(name, kind="Standard"):
    def deco(fn):
        try:
            fn()
            results.append((kind, name, "PASS", ""))
        except Exception as e:  # noqa: BLE001
            results.append((kind, name, "FAIL", f"{type(e).__name__}: {e}"))
        return fn
    return deco


class Fake:
    def __init__(self, status=200, body=None):
        self.status, self.body, self.calls = status, body or {"id": "em_123"}, []

    def __call__(self, url, payload, headers):
        self.calls.append((url, payload, headers))
        return self.status, self.body


@case("Send posts to Resend with sender, recipient, reply-to, attachment and bearer key")
def _():
    f = Fake()
    r = M.send(CFG, "judge@example.org", "Subject", "<p>x</p>", "x", [("MIS.pdf", b"%PDF-1")], "tok-1", transport=f)
    url, p, h = f.calls[0]
    assert r == {"ok": True, "id": "em_123", "error": None}
    assert url == "https://api.resend.com/emails" and h["Authorization"] == "Bearer re_test"
    assert p["to"] == ["judge@example.org"] and p["reply_to"] == "owner@example.com"
    assert p["attachments"][0]["filename"] == "MIS.pdf" and h["Idempotency-Key"] == "tok-1"


@case("Invalid addresses are refused before any request", "Challenging")
def _():
    f = Fake()
    for bad in ("", "judge", "a@b", "x@y.c", "a b@c.com", "<x@y.com>"):
        assert not M.send(CFG, bad, "s", "h", "t", transport=f)["ok"], bad
    assert not f.calls


@case("API errors and network failures come back as messages, never exceptions", "Challenging")
def _():
    r = M.send(CFG, "a@b.com", "s", "h", "t", transport=Fake(403, {"message": "domain not verified"}))
    assert not r["ok"] and "domain not verified" in r["error"]

    def boom(*_):
        raise TimeoutError("timed out")
    assert "TimeoutError" in M.send(CFG, "a@b.com", "s", "h", "t", transport=boom)["error"]


@case("Without the Resend secrets email approvals stay off", "Standard")
def _():
    assert M.MailConfig.from_secrets({}.get) is None
    c = M.MailConfig.from_secrets({"RESEND_API_KEY": "re_x", "FAI_EMAIL_FROM": "a@b.com"}.get)
    assert c and c.app_url == "https://fai-agent.streamlit.app" and c.reply_to is None


@case("Tokens are single-use: a second click cannot change the decision", "Challenging")
def _():
    s = M.ApprovalStore()
    t = s.create("sess1", "pack", "1100", "fm@example.com", {"title": "x"})
    assert s.decide(t, "approve") == (True, "Approved")
    ok, msg = s.decide(t, "send_back", "change it")
    assert not ok and "Already decided" in msg and s.get(t)["status"] == "Approved"


@case("Unknown and expired tokens are refused", "Challenging")
def _():
    s = M.ApprovalStore()
    assert not s.decide("nope", "approve")[0]
    t = s.create("sess1", "pack", "1100", "fm@example.com", {})
    s._items[t]["expires"] = "2000-01-01T00:00:00+00:00"
    ok, msg = s.decide(t, "approve")
    assert not ok and "expired" in msg and s.get(t)["status"] == "Expired"


@case("Send back needs a comment", "Standard")
def _():
    s = M.ApprovalStore()
    t = s.create("sess1", "query", "q1", "gfm@example.com", {})
    assert not s.decide(t, "send_back", "  ")[0]
    assert s.decide(t, "send_back", "Add the invoice number")[0] and s.get(t)["comment"] == "Add the invoice number"


@case("Limits: 5 emails per session, 50 per day across the app", "Challenging")
def _():
    s = M.ApprovalStore()
    for _ in range(M.MAX_PER_SESSION):
        assert s.can_send("a")[0]
        s.count_send("a")
    assert not s.can_send("a")[0] and s.can_send("b")[0]
    s._day = (M.now().date().isoformat(), M.MAX_PER_DAY)
    assert not s.can_send("c")[0]


@case("Approval email: buttons carry the token, open FAI to confirm, and escape user text", "Standard")
def _():
    subj, h, t = M.approval_email(CFG, "TOKEN123", "Finance Manager, Dune & Date Foods", "Dune & Date Foods v1",
                                  "Please review.", [("Operating profit", "AED 6.97m <b>")])
    assert "approval=TOKEN123&amp;action=approve" in h and "approval=TOKEN123&action=send_back" in t
    assert "<b>" not in h.split("Operating profit")[1][:80] and subj.startswith("[FAI] Approval needed")
    assert "Synthetic demo data" in h and "Synthetic demo data" in t


@case("FM request 14 Dec: the approval email carries the MIS report and the BRM deck")
def _():
    import tempfile
    import fai_pipeline as PL
    d = Path(tempfile.mkdtemp())
    for n in ("Co - MIS Oct-2026.pdf", "Co - MIS Oct-2026.html", "Co - BRM Oct-2026.pptx"):
        (d / n).write_bytes(b"x")
    files = {"mis_pdf": d / "Co - MIS Oct-2026.pdf", "mis_html": d / "Co - MIS Oct-2026.html",
             "brm_pptx": d / "Co - BRM Oct-2026.pptx"}
    att, names = PL.pack_attachments(files)
    assert [n for n, _ in att] == ["Co - MIS Oct-2026.pdf", "Co - BRM Oct-2026.pptx"] and names == "MIS report and BRM deck"
    att, names = PL.pack_attachments({"mis_html": files["mis_html"], "brm_pptx": files["brm_pptx"]})
    assert [n for n, _ in att] == ["Co - MIS Oct-2026.html", "Co - BRM Oct-2026.pptx"], "HTML stands in for no PDF"
    f = Fake()
    M.send(CFG, "fm@example.org", "Subject", "<p>x</p>", "x", att, "tok-2", transport=f)
    assert [a["filename"] for a in f.calls[0][1]["attachments"]] == ["Co - MIS Oct-2026.html", "Co - BRM Oct-2026.pptx"]


@case("Group pack for the records: notice with the summary, no approval buttons")
def _():
    subj, h, t = M.records_email("Falcon Crest Group – group month-end pack YTD Oct-2026 (P10)",
                                 "The month-end close is complete.", [("Group review", "Clean")])
    assert subj.startswith("[FAI] For your records:") and "Falcon Crest Group" in subj
    assert "Group review" in h and "Clean" in h and "approval=" not in h and "approval=" not in t
    assert "No action is needed" in t


@case("One-click approval: the email says Approve takes effect on the click; the link carries action=approve")
def _():
    subj, h, t = M.approval_email(CFG, "tok-9", "Finance Manager, Mirage Sips", "Mirage Sips v2", "Please review.",
                                  [("Period", "YTD Oct-2026")])
    assert "approval=tok-9&amp;action=approve" in h or "approval=tok-9&action=approve" in h
    assert "Approve takes effect when you click it" in t and "where you confirm" not in t
    store = M.ApprovalStore()
    tok = store.create("s1", "pack", "1200-v2", "fm@example.com", {"title": "x", "role": "FM", "rows": []})
    assert store.decide(tok, "approve")[0] and not store.decide(tok, "approve")[0]   # a second click changes nothing


if __name__ == "__main__":
    w = max(len(r[1]) for r in results)
    for kind, name, status, detail in results:
        print(f"[{status}] {kind:<11} {name:<{w}} {detail}")
    n_pass = sum(r[2] == "PASS" for r in results)
    print(f"\n{n_pass}/{len(results)} passed")
    Path("out").mkdir(exist_ok=True)
    Path("out/test_log_mail.json").write_text(json.dumps(
        [dict(zip(["type", "case", "result", "detail"], r)) for r in results], indent=2))
