"""
FAI (Finance AI) - web app for the Create AI Agents Championship.

Code calculates, Claude interprets, people approve.
All data is SYNTHETIC: Falcon Crest Group, Dune & Date Foods LLC and Mirage Sips FZE are fictional.
Each browser session is its own sandbox; nothing is shared between visitors.
"""
from __future__ import annotations

import json
import secrets as pysecrets
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "fai"))

import fai_ask as ask  # noqa: E402
import fai_decisions as dec  # noqa: E402
import fai_llm as llm  # noqa: E402
import fai_mail as mail  # noqa: E402
import fai_pipeline as P  # noqa: E402
import fai_sub_prompt as sp  # noqa: E402
import fai_workflow as wf  # noqa: E402
from fai_format import aed  # noqa: E402

st.set_page_config(page_title="FAI – Finance AI", page_icon="📊", layout="wide")

MAX_LIVE_CALLS = 12          # commentary calls per browser session; the Anthropic spend limit is the hard cap
MAX_QUESTIONS = 10           # Ask FAI questions per browser session
PAGES = ["Overview", "1 · Run FAI Sub. Agent", "2 · Finance Manager approval", "3 · Group review & queries",
         "4 · Consolidation & group reports", "5 · Ask FAI", "6 · Execution log"]
MIME = {"pdf": "application/pdf", "html": "text/html",
        "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation"}


# ------------------------------------------------------------------ state & helpers
def secret(name, default=None):
    try:
        return st.secrets.get(name, default)
    except Exception:
        return default


def S() -> dict:
    if "fai" not in st.session_state:
        st.session_state.fai = {"packs": {}, "drafts": {}, "reviews": [], "emails": [], "cons": None,
                                "group": None, "group_files": None, "files": {}, "events": [],
                                "llm_calls": [], "override": None, "group_draft": None, "ask": [], "workdir": str(P.new_workdir())}
    return st.session_state.fai


def log(event, by, detail):
    S()["events"].append({"at": wf.now(), "event": event, "by": by, "detail": detail})


def go(page):
    """Navigate on the next run (a widget's own key cannot be changed after it is drawn)."""
    st.session_state["_goto"] = page


# ------------------------------------------------------------------ email approvals (Resend)
@st.cache_resource(show_spinner=False)
def approval_store() -> mail.ApprovalStore:
    """Shared by every session of the running app, so the approver's click reaches the waiting session."""
    return mail.ApprovalStore()


def mail_cfg():
    return mail.MailConfig.from_secrets(secret)


def session_id() -> str:
    if "sid" not in st.session_state:
        st.session_state.sid = pysecrets.token_hex(8)
    return st.session_state.sid


def email_on() -> bool:
    return bool(mail_cfg() and st.session_state.get("mail_on") and mail.valid_email(st.session_state.get("mail_to")))


def mail_slots() -> dict:
    return S().setdefault("mail", {})


def send_mail(subject, html_body, text_body, attachments=None, key=None) -> dict:
    """Send to the address entered for this session, within the limits. Logs the result."""
    store, sid, to = approval_store(), session_id(), st.session_state.get("mail_to", "").strip()
    ok, why = store.can_send(sid)
    if not ok:
        return {"ok": False, "id": None, "error": why}
    r = mail.send(mail_cfg(), to, subject, html_body, text_body, attachments, idempotency_key=key)
    if r["ok"]:
        store.count_send(sid)
    log("email_sent" if r["ok"] else "email_failed", "FAI", f"{subject} → {to}" + ("" if r["ok"] else f": {r['error']}"))
    return r


def request_approval(slot, kind, ref, role, title, intro, rows, attachments=None, extra_html="", extra_text=""):
    store = approval_store()
    token = store.create(session_id(), kind, ref, st.session_state.mail_to.strip(),
                         {"title": title, "role": role, "rows": rows, "intro": intro, "extra_text": extra_text})
    subj, h, t = mail.approval_email(mail_cfg(), token, role, title, intro, rows, extra_html, extra_text)
    r = send_mail(subj, h, t, attachments, key=token)
    if r["ok"]:
        store.set_email_id(token, r["id"])
        mail_slots()[slot] = token
        log("approval_requested", "FAI", f"{title}: email to {role}")
    else:
        store.cancel(token)
        st.error(f"The email could not be sent ({r['error']}). Use the in-app buttons instead.")
    return r["ok"]


def code_on_disk() -> str:
    """The commit the hosting platform has checked out now (read from .git on every page load, no subprocess).
    P.BUILD is the commit the app's modules were loaded from; they differ until the app is rebooted."""
    try:
        g = Path(__file__).resolve().parent / ".git"
        head = (g / "HEAD").read_text().strip()
        if not head.startswith("ref:"):
            return head[:7]
        ref = head.split(" ", 1)[1]
        f = g / ref
        if f.exists():
            return f.read_text().strip()[:7]
        for line in (g / "packed-refs").read_text().splitlines():
            if line.endswith(" " + ref):
                return line[:7]
    except Exception:  # noqa: BLE001 - no .git on the host
        pass
    return "unknown"


def apply_email_decisions() -> int:
    """Applies every decision made from an email, whichever page is open (run at the top of each app run).
    Slots: 'pack-<code>-v<version>' (Finance Manager) and 'query-<i>' (Group Finance Manager)."""
    done = 0
    for slot, token in list(mail_slots().items()):
        it = approval_store().get(token)
        if it is None or it["status"] in ("Pending", "Expired", "Cancelled"):
            continue
        mail_slots().pop(slot, None)
        kind, _, rest = slot.partition("-")
        if kind == "pack":
            _apply_pack_decision(int(rest.split("-v")[0]), it)
        elif kind == "query":
            _apply_query_decision(int(rest), it)
        done += 1
    return done


def email_watch():
    """Sidebar line that checks the open email approvals every 4 seconds and refreshes the app on a decision."""
    if not mail_slots():
        return

    @st.fragment(run_every=4)
    def _watch():
        items = [approval_store().get(t) for t in mail_slots().values()]
        if any(it and it["status"] not in ("Pending", "Expired", "Cancelled") for it in items):
            st.rerun(scope="app")
        n = sum(1 for it in items if it and it["status"] == "Pending")
        if n:
            st.caption(f"📧 {n} approval email(s) waiting – the app updates by itself.")
    _watch()


def waiting_box(slot, apply=None):
    """Shows a pending email approval. Decisions are applied by apply_email_decisions (any page)."""
    token = mail_slots().get(slot)
    if not token:
        return

    @st.fragment(run_every=4)
    def _poll():
        it = approval_store().get(token)
        if it is None or it["status"] in ("Expired", "Cancelled"):
            st.warning("The email approval is no longer available (the app may have restarted). "
                       "Send it again or use the in-app buttons.")
            mail_slots().pop(slot, None)
            return
        if it["status"] == "Pending":
            st.info(f"📧 Waiting for approval by email: sent to **{it['to']}** at {it['created'][11:16]} UTC. "
                    "Open the email and click Approve or Send back – this page updates by itself. "
                    "Not there? Check the spam folder.")
            return
        st.rerun(scope="app")
    _poll()
    if st.button("Cancel the email request", key=f"cancel-{slot}"):
        approval_store().cancel(token)
        mail_slots().pop(slot, None)
        st.rerun()


@st.cache_resource(show_spinner=False)
def get_client(api_key: str):
    return llm.make_client(api_key)


def live_calls_used() -> int:
    """Commentary calls this session. Ask FAI and the short Arabic translations (about USD 0.008 each) do not
    count, so a judge can run the full close at least twice."""
    return sum(1 for c in S()["llm_calls"]
               if not c["task"].startswith("Ask FAI") and not c["task"].endswith("Arabic summary"))


def live_client():
    """Claude client when live mode is on and the session still has call budget, else None (demo)."""
    if st.session_state.get("mode", "Demo") != "Live Claude":
        return None
    if live_calls_used() + 2 > MAX_LIVE_CALLS:
        st.warning(f"This session has used its {MAX_LIVE_CALLS} live Claude calls. Using demo commentary.")
        return None
    return get_client(secret("ANTHROPIC_API_KEY"))


def record_calls(task, result):
    for c in result.get("calls", []):
        S()["llm_calls"].append({"at": wf.now(), "task": task, **c})


def ent_name(code):
    return P.ENTITIES[code]["short"]


def status_of(code):
    p = S()["packs"].get(code)
    return p["header"]["status"] if p else "Not run"


def chip(status):
    colour = {"Approved": "green", "Pending approval": "orange", "Rejected": "red", "Clean": "green",
              "Discrepancies found": "red", "Not run": "gray"}.get(status, "violet")
    return f":{colour}-badge[{status}]"


def money(x, signed=False):
    return aed(x, signed=signed) if x is not None else "–"


def variance_tile(col, label, actual, budget, favourable):
    """A KPI tile with its variance vs budget: favourable (revenue or profit above budget, costs below) is
    green and up, adverse is red and down. The caller says which, because the subsidiary figures carry costs
    as positive amounts and the group figures as negative ones. (st.metric read the '−' sign as positive
    and showed every variance green and up.)"""
    col.metric(label, money(actual))
    diff = abs(actual) - abs(budget)
    if abs(actual - budget) < 0.5:
        col.markdown(":gray[■ on budget]")
        return
    colour, arrow = ("green", "▲") if favourable else ("red", "▼")
    col.markdown(f":{colour}[{arrow} {money(abs(actual - budget))} {'above' if diff > 0 else 'below'} budget]")


def downloads(files: dict, key: str):
    cols = st.columns(len(files))
    for col, (kind, path) in zip(cols, files.items()):
        p = Path(path)
        label = {"mis_pdf": "MIS report (PDF)", "mis_html": "MIS report (HTML)",
                 "brm_pptx": "BRM deck (PowerPoint)"}[kind]
        col.download_button(label, p.read_bytes(), file_name=p.name, mime=MIME[p.suffix[1:]],
                            key=f"dl-{key}-{kind}")
    if "mis_pdf" not in files:
        st.caption("PDF export is not available on this server: open the HTML report and use Print → Save as PDF.")


def show_check(check, title="Guardrail check"):
    if check["status"] == "PASS":
        st.success(f"{title}: PASS – {check.get('numbers_checked', 0)} numbers traced to the calculated data.")
    else:
        st.error(f"{title}: FAIL – {len(check.get('errors', []))} issue(s). Nothing is submitted until fixed.")
        st.dataframe(pd.DataFrame(check["errors"]), hide_index=True)


# ------------------------------------------------------------------ sidebar
def sidebar():
    has_key = bool(secret("ANTHROPIC_API_KEY"))
    with st.sidebar:
        st.markdown("## 📊 FAI · Finance AI")
        st.caption("Month-end MIS, BRM and consolidation agent. **Synthetic demo data – fictional companies.**")
        disk = code_on_disk()
        st.caption(f"Build `{disk}`")
        if disk != P.BUILD and "unknown" not in (disk, P.BUILD):
            st.warning(f"New code ({disk}) has arrived, but part of the app is still running {P.BUILD}. "
                       "Reboot the app (Manage app → ⋮ → Reboot) to load all of it.")
        st.radio("Go to", PAGES, key="page")
        st.divider()
        st.markdown("**Commentary writer**")
        if has_key:
            st.radio("Mode", ["Live Claude", "Demo"], key="mode", label_visibility="collapsed",
                     help="Live Claude writes the commentary now. Demo uses commentary written earlier by Claude "
                          "for this synthetic data. Both go through the same guardrail checker.")
            used = live_calls_used()
            st.caption(f"Model `{secret('FAI_MODEL', llm.DEFAULT_MODEL)}` · effort "
                       f"`{secret('FAI_EFFORT', llm.DEFAULT_EFFORT)}` · live calls this session: "
                       f"{used}/{MAX_LIVE_CALLS}")
        else:
            st.session_state.mode = "Demo"
            st.caption("Demo mode (no API key configured): pre-written commentary, same guardrail checks.")
        if mail_cfg():
            st.divider()
            st.markdown("**Approvals by email**")
            email_watch()
            st.text_input("Your email address", key="mail_to", placeholder="you@example.com",
                          help="In this demo you play every approver. FAI emails the approval requests here.")
            st.checkbox("Send me the approval emails", key="mail_on",
                        help="Each approval (Finance Manager, Group Finance Manager) arrives as a real email with "
                             "Approve and Send back buttons. The in-app buttons stay available.")
            addr = st.session_state.get("mail_to", "")
            if addr and not mail.valid_email(addr):
                st.caption("⚠️ That address doesn't look valid.")
            elif email_on():
                st.caption(f"Emails this session: {approval_store().sent_by(session_id())}/{mail.MAX_PER_SESSION}. "
                           "Synthetic data only.")
                if st.button("Send a test email", key="mail-test"):
                    r = send_mail(*mail.test_email(), key=f"test-{session_id()}-{len(S()['events'])}")
                    (st.success if r["ok"] else st.error)("Test email sent." if r["ok"] else r["error"])
        st.divider()
        st.markdown("**Status**")
        for code in P.ENTITIES:
            v = S()["packs"].get(code, {}).get("header", {}).get("report_version")
            st.markdown(f"{ent_name(code)}{f' v{v}' if v else ''}: {chip(status_of(code))}")
        rev = S()["reviews"][-1]["status"] if S()["reviews"] else "Not run"
        st.markdown(f"Group review: {chip(rev)}")
        st.markdown(f"Consolidation: {chip('Approved' if S()['group'] else 'Not run').replace('Approved', 'Done')}")
        st.divider()
        if st.button("Restart demo"):
            del st.session_state.fai
            st.rerun()


# ------------------------------------------------------------------ pages
def page_overview():
    st.title("FAI – Finance AI")
    st.markdown("#### From ERP extract to an approved, consolidated board pack – with people in control.")
    st.info("All companies and figures here are **synthetic** (Falcon Crest Group, Dune & Date Foods LLC, "
            "Mirage Sips FZE). Each visitor gets a private sandbox; use **Restart demo** to begin again.")
    c1, c2 = st.columns([3, 2])
    with c1:
        st.graphviz_chart("""
digraph {
  rankdir=LR; node [shape=box style="rounded,filled" fillcolor="#eef3f8" fontname="Helvetica" fontsize=10];
  edge [fontname="Helvetica" fontsize=9];
  erp [label="ERP extract\\n(actual vs budget)" fillcolor="#ffffff"];
  sub [label="FAI Sub. Agent\\nvalidate · calculate · forecast"];
  why [label="Subsidiary FM\\nreasons · forecast methods" fillcolor="#fff4d6"];
  cl [label="Claude commentary\\nchecker · Arabic summary"];
  fm [label="Subsidiary FM\\napprove / edit / reject" fillcolor="#fff4d6"];
  grp [label="FAI Grp. Agent\\nchecks G1–G6"];
  q [label="Query email\\nGroup FM approves" fillcolor="#fff4d6"];
  cons [label="Consolidate\\nIC elimination\\nGroup commentary"];
  out [label="MIS (PDF) + BRM (PowerPoint)\\naudit log" fillcolor="#e5f4e4"];
  erp -> sub -> why -> cl -> fm -> grp; grp -> q [label="issues"]; q -> erp [label="resubmit"];
  grp -> cons [label="clean"]; cons -> out;
}""")
    with c2:
        st.markdown("""
**Principle:** code calculates, Claude interprets, people approve.

- **Python engine** does every number: variances, price/volume/mix bridges, materiality, top 5 drivers, forecast.
- **The Finance Manager** gives the reasons for the material variances and picks the forecast methods.
- **Claude** writes the commentary from those numbers and the Finance Manager's reasons only.
- **A checker** rejects any number, direction word or reason that is not in the data – one rewrite, then a person decides.
- **People approve** every pack and every query email – in the app or, with *Approvals by email* on, from a
  real email with Approve / Send back buttons (enter your address in the sidebar).

**Materiality:** subsidiary 5% AND AED 50k · group 5% AND AED 75k.
""")
    st.divider()
    st.markdown("### Try it in 5 minutes")
    st.markdown("""
1. **Drop the ERP extracts** for *Dune & Date Foods* and *Mirage Sips* on page 1 – the upload is the trigger. FAI
   reads the company from each file, calculates the variances and asks each **Finance Manager for the reasons and
   forecast methods** (sample answers are filled in; edit and submit). Claude then writes both at the same time.
   When a pack passes the checks, FAI builds the MIS and BRM and sends it to its Finance Manager by itself (by email
   if you turn that on).
2. **Finance Manager approval** – review each pack, download the MIS and BRM, approve.
   For Mirage Sips, the *demo helper* applies two manual edits a Finance Manager might make.
3. **Group review** – starts by itself once both packs are approved. FAI Grp. Agent finds discrepancies, blocks
   consolidation and drafts a query email; the Group Finance Manager approves it before it goes out.
4. Drop the **corrected Mirage Sips extract (v2)**, submit the Finance Manager's reasons and approve it again. The review re-runs by itself – now clean – and
   FAI consolidates and builds the group MIS and BRM.
5. Open the **group pack** and download the group MIS and BRM.
6. **Ask FAI** anything about the results, including what-ifs such as "what if rice costs rise 10%?". See cost and
   time per step in the **Execution log**.
""")
    st.button("Start: run FAI Sub. Agent →", type="primary", on_click=go, args=(PAGES[1],))


def _assumption_editor(code, version):
    j = P.demo_assumptions(code, version)
    rows = [{"Item id": k, "Forecast assumption": v.get("type", ""), "Finance Manager reason": v.get("reason", "")}
            for k, v in j["assumptions"].items()]
    st.caption("The Finance Manager's typed forecast assumptions and reasons for material variances. Claude may "
               "only use these reasons – it never invents one. You can edit the reasons.")
    edited = st.data_editor(pd.DataFrame(rows), hide_index=True,
                            disabled=["Item id", "Forecast assumption"], key=f"assump-{code}-{version}")
    for _, r in edited.iterrows():
        txt = r["Finance Manager reason"]
        j["assumptions"][r["Item id"]]["reason"] = txt.strip() if isinstance(txt, str) else ""
    if j.get("sensitivity"):
        st.caption(f"Sensitivity: **{j['sensitivity']['name']}** – {j['sensitivity']['description']}")
    return j


def _assumptions_for(code, version):
    """The Finance Manager's assumptions with any reasons edited on page 1 (data editor state), without drawing it."""
    j = P.demo_assumptions(code, version)
    ed = (st.session_state.get(f"assump-{code}-{version}") or {}).get("edited_rows", {})
    keys = list(j["assumptions"])
    for idx, change in ed.items():
        txt = change.get("Finance Manager reason")
        if txt is not None and int(idx) < len(keys):
            j["assumptions"][keys[int(idx)]]["reason"] = txt.strip() if isinstance(txt, str) else ""
    return j


def _versions(code, version, data_version):
    prev = (S()["packs"].get(code) or {}).get("header", {}).get("report_version", 0)
    return (max(version, prev + 1) if prev else version), (data_version or version)


def _arabic_job(code, commentary, client, model):
    """Arabic executive summary, translated from the checked English (no Streamlit calls: runs in threads too)."""
    try:
        return P.arabic_summary(commentary, client=client, model=model,
                                demo=None if client else P.demo_summary_ar(code))
    except Exception as e:  # noqa: BLE001 - the pack goes ahead in English
        return {"status": "failed", "summary_ar": None, "calls": [], "check": {"errors": [
            {"rule": "api_error", "where": "call", "detail": str(e)}]}}


def _attach_arabic(label, out, ar):
    """Main thread: keep the Arabic summary only if its numbers matched the English."""
    record_calls(f"{label} Arabic summary", ar)
    if ar["status"] == "PASS":
        out["commentary"]["executive_summary_ar"] = ar["summary_ar"]
        log("arabic_summary", "FAI", f"{label}: Arabic executive summary added "
            f"({ar['check'].get('numbers_checked', 0)} numbers matched the English)")
    else:
        out["commentary"].pop("executive_summary_ar", None)
        log("arabic_skipped", "FAI", f"{label}: Arabic summary left out – "
            + "; ".join(e["detail"] for e in ar["check"].get("errors", [])[:2]))


def _commentary_job(code, prep, client, model, effort, data_version):
    """Claude calls only (no Streamlit calls), so several companies can run at the same time in threads:
    the English commentary, then (if it passed) its Arabic executive summary."""
    try:
        out = P.sub_commentary(prep, client=client, model=model, effort=effort,
                               demo=None if client else P.demo_commentary(code, data_version))
    except Exception as e:  # noqa: BLE001 - API or network error, reported on the main thread
        return None, e
    if out["status"] == "PASS":
        out["arabic"] = _arabic_job(code, out["commentary"], client, model)
    return out, None


def _finish_sub(code, prep, out, err, box):
    """Main thread: record the result, submit, build the reports and email the Finance Manager."""
    s = S()
    if err is not None:
        box.update(label=f"{ent_name(code)}: Claude could not be reached", state="error")
        st.error(f"{ent_name(code)} – Claude API error: {err}. Try again, or switch to Demo mode in the sidebar.")
        return False
    record_calls(f"{ent_name(code)} commentary", out)
    prep["commentary_result"] = out
    s["drafts"][code] = prep
    if out["status"] != "PASS":
        box.update(label=f"{ent_name(code)}: commentary failed the guardrail check – needs a person", state="error")
        log("commentary_needs_person", "FAI Sub. Agent", f"{ent_name(code)}: {len(out['check']['errors'])} issues")
        return False
    _attach_arabic(ent_name(code), out, out.pop("arabic", None)
                   or _arabic_job(code, out["commentary"], live_client(), secret("FAI_MODEL", llm.DEFAULT_MODEL)))
    _submit_pack(code, prep, out)
    st.write("Building the MIS report and BRM deck"
             + (f" and emailing the Finance Manager ({st.session_state.mail_to})…" if email_on() else "…"))
    _hand_to_fm(code)
    box.update(label=f"{ent_name(code)} pack sent for Finance Manager approval", state="complete")
    return True


def _prepare(code, extract, assumptions, version):
    s = S()
    st.write("Validating the extract (P&L and balance sheet checks)…")
    prep = P.prepare_sub(extract, assumptions, version)
    if prep["blocked"]:
        s["drafts"][code] = prep
        log("run_blocked", "FAI Sub. Agent", f"{ent_name(code)}: validation failed")
        return prep
    for w in prep["warnings"]:
        st.write(f"⚠️ {w}")
    st.write(f"Calculated variances, bridges, top drivers and Nov–Dec forecast in "
             f"{prep['res'].get('runtime_seconds', 0)} s.")
    return prep


def run_sub(code, extract, assumptions, version, data_version=None):
    """version = report version stamped on the pack (rises with every resubmission);
    data_version = which demo extract / demo commentary is used."""
    version, data_version = _versions(code, version, data_version)
    with st.status(f"FAI Sub. Agent running for {ent_name(code)}…", expanded=True) as box:
        prep = _prepare(code, extract, assumptions, version)
        if prep["blocked"]:
            box.update(label="Stopped: the extract failed validation", state="error")
            return
        client = live_client()
        st.write("Claude is writing the commentary (about 30–90 seconds)…" if client else "Loading demo commentary…")
        out, err = _commentary_job(code, prep, client, secret("FAI_MODEL", llm.DEFAULT_MODEL),
                                   secret("FAI_EFFORT", llm.DEFAULT_EFFORT), data_version)
        return _finish_sub(code, prep, out, err, box)


def run_subs(items, label="all subsidiaries"):
    """Runs several subsidiaries at once. items = [(code, extract path, data version)]. Validation and calculations
    in code, then the Claude commentary calls in parallel (one thread per company; threads make no Streamlit
    calls), then submission one by one. A company that fails validation or the guardrail check stops on its own;
    the others carry on."""
    from concurrent.futures import ThreadPoolExecutor
    client = live_client()
    model, effort = secret("FAI_MODEL", llm.DEFAULT_MODEL), secret("FAI_EFFORT", llm.DEFAULT_EFFORT)
    jobs, done, results = {}, 0, {}
    with st.status(f"FAI Sub. Agent running for {label}…", expanded=True) as box:
        for item in items:
            code, extract, v = item[:3]
            answers = item[3] if len(item) > 3 else _assumptions_for(code, v)
            version, data_version = _versions(code, v, v)
            st.markdown(f"**{ent_name(code)}** – {Path(extract).name}")
            prep = _prepare(code, extract, answers, version)
            if prep["blocked"]:
                st.error(f"{ent_name(code)} stopped: the extract failed validation. The other companies carry on.")
                continue
            jobs[code] = (prep, data_version)
        if jobs:
            st.write(f"Claude is writing the commentary for {', '.join(ent_name(c) for c in jobs)} at the same time "
                     "(about 30–90 seconds)…" if client else "Loading demo commentary…")
            with ThreadPoolExecutor(max_workers=len(jobs)) as ex:
                fut = {c: ex.submit(_commentary_job, c, prep, client, model, effort, dv)
                       for c, (prep, dv) in jobs.items()}
                results = {c: f.result() for c, f in fut.items()}
        box.update(label="FAI Sub. Agent: results by company", state="complete")
    for code, (prep, _) in jobs.items():
        with st.status(f"{ent_name(code)}: checking and submitting…", expanded=False) as b:
            out, err = results[code]
            done += bool(_finish_sub(code, prep, out, err, b))
    log("run_all", "FAI Sub. Agent", f"{done} of {len(items)} subsidiaries sent for approval")
    return done == len(items)


def run_all_subs():
    """Every subsidiary with its built-in first-submission demo extract (v1): FAI first asks each Finance Manager
    for the reasons, like an upload."""
    queue_reasons([(c, P.DATA / e["versions"][min(e["versions"])]["extract"], min(e["versions"]))
                   for c, e in P.ENTITIES.items()])


def when(iso):
    """'14 Dec 10:32 UTC' from an ISO time."""
    from datetime import datetime
    try:
        return datetime.fromisoformat(iso).strftime("%d %b %H:%M UTC").lstrip("0")
    except (TypeError, ValueError):
        return str(iso or "")


def fm_note(pkg):
    """Who gave the reasons and forecast methods used in a pack, in one line."""
    fi = (pkg or {}).get("fm_input")
    if not fi:
        return None
    return (f"Reasons and forecast methods: {fi['by']}, submitted {when(fi['at'])} "
            f"({fi['reasons_given']} of {fi['items']} items explained)")


def queue_reasons(items):
    """Step 2 of the run: after the upload, code calculates the variances and FAI asks each company's Finance
    Manager for the reasons and forecast methods. Claude writes nothing until they answer.
    items = [(code, extract path, demo version or None)]."""
    s = S()
    q = s.setdefault("reasons", {})
    for code, path, v in items:
        v = v or max(P.ENTITIES[code]["versions"])   # an unknown file gets the latest sample answers, matched by id
        req = P.reasons_request(path, P.demo_assumptions(code, v))
        if req["blocked"]:
            q.pop(code, None)
            run_subs([(code, path, v)], ent_name(code))   # shows the failed validation; nothing goes to Claude
            continue
        q[code] = {"extract": str(path), "v": v, "rows": req["rows"], "sens": req["sensitivity"],
                   "asked_at": wf.now(), "answers": None}
        log("reasons_requested", "FAI Sub. Agent", f"{ent_name(code)}: variances calculated; asked the Finance "
            f"Manager to explain {len(req['rows'])} items and set their forecast methods")


def reasons_ui():
    """The Finance Manager explains the material items and sets the forecast methods. When every company that was
    asked has answered, FAI runs Claude for all of them at the same time."""
    s = S()
    q = s.get("reasons") or {}
    if not q:
        return
    st.subheader("Finance Manager: reasons and forecast methods")
    st.markdown("FAI has calculated the variances. **Before Claude writes a word, each Finance Manager explains the "
                "material items and chooses how each is forecast.** Claude may use only these reasons: an item "
                "left blank appears in the report as *no reason given by the Finance Manager – to confirm*.")
    st.caption("Demo: the boxes hold sample answers from the synthetic Finance Managers. Edit any reason or "
               "forecast method, then submit.")
    opts = P.method_options([r for x in q.values() for r in x["rows"]])
    for code, x in list(q.items()):
        fm = P.ENTITIES[code]["fm"]
        with st.container(border=True):
            st.markdown(f"**{ent_name(code)}** · {Path(x['extract']).name} · {len(x['rows'])} items · "
                        f"asked {when(x['asked_at'])}")
            if x["answers"]:
                fi = x["answers"]["fm_input"]
                st.success(f"Submitted by {fi['by']} at {when(fi['at'])}: {fi['reasons_given']} of {fi['items']} "
                           f"items explained.")
                continue
            df = pd.DataFrame([{"Area": P.AREA_LABEL.get(r["area"], r["area"]), "Item": r["item"],
                                "Why FAI asks": r["why"], "Forecast method": P.method_label(r["assumption"], r["area"]),
                                "Finance Manager reason": r["reason"]} for r in x["rows"]])
            with st.form(f"reasons-form-{code}-{x['asked_at']}"):
                ed = st.data_editor(
                    df, hide_index=True, use_container_width=True, key=f"reasons-ed-{code}-{x['asked_at']}",
                    disabled=["Area", "Item", "Why FAI asks"],
                    column_config={"Forecast method": st.column_config.SelectboxColumn(options=list(opts),
                                                                                       required=True),
                                   "Finance Manager reason": st.column_config.TextColumn(width="large")})
                if x["sens"]:
                    st.caption(f"Sensitivity shown in the outlook: **{x['sens']['name']}** – "
                               f"{x['sens']['description']}")
                sent = st.form_submit_button(f"Submit as {fm}", type="primary")
            if sent:
                rows, bad = [], []
                for r, (_, e) in zip(x["rows"], ed.iterrows()):
                    a = opts.get(e["Forecast method"]) or r["assumption"]
                    if a and not P.method_allowed(a, r["area"]):
                        bad.append(f"{r['item']} ({e['Forecast method']})")
                    txt = e["Finance Manager reason"]
                    rows.append({**r, "assumption": a, "reason": txt if isinstance(txt, str) else ""})
                if bad:
                    st.error("These forecast methods don't fit the kind of item: " + "; ".join(bad))
                else:
                    x["answers"] = P.fm_answers(rows, fm, wf.now(), x["sens"])
                    fi = x["answers"]["fm_input"]
                    log("reasons_submitted", fm, f"{ent_name(code)}: {fi['reasons_given']} of {fi['items']} items "
                        f"explained; {fi['methods_given']} forecast methods set")
                    st.rerun()
    ready = [c for c, x in q.items() if x["answers"]]
    waiting = [c for c in q if c not in ready]
    go_now = False
    if ready and waiting:
        st.info(f"Waiting for {', '.join(P.ENTITIES[c]['fm'] for c in waiting)}. FAI writes the commentary for "
                "every company at the same time once all have answered.")
        go_now = st.button(f"Don't wait: write the commentary for {', '.join(ent_name(c) for c in ready)} now")
    if ready and (go_now or not waiting):
        items = [(c, Path(q[c]["extract"]), q[c]["v"], q[c]["answers"]) for c in ready]
        for c in ready:
            q.pop(c)
        if run_subs(items, " and ".join(ent_name(c) for c in ready)):
            st.rerun()


def _identify_extract(path):
    """The company in the file's REPORT_INFO sheet, and which built-in demo extract it is (same bytes), if any."""
    import hashlib
    info = pd.read_excel(path, sheet_name="REPORT_INFO", header=None).iloc[:12]
    code = next((int(float(str(r[1]).strip())) for _, r in info.iterrows()
                 if str(r[0]).strip().lower().replace("_", " ") == "company code"), None)
    digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    demo_v = next((v for v, x in (P.ENTITIES.get(code) or {}).get("versions", {}).items()
                   if hashlib.sha256((P.DATA / x["extract"]).read_bytes()).hexdigest() == digest), None)
    return code, demo_v


def erp_drop():
    """The trigger: dropping month-end ERP extracts starts FAI Sub. Agent for each company found in them."""
    s = S()
    n = s.setdefault("drop_n", 0)
    files = st.file_uploader("Drop the month-end ERP extracts here (.xlsx, one per subsidiary)", type=["xlsx"],
                             accept_multiple_files=True, key=f"erp-drop-{n}")
    if not files:
        return
    s["drop_n"] = n + 1          # the box clears after this run, so a file can be dropped again later
    items = []
    for f in files:
        path = Path(s["workdir"]) / f"erp_{f.name}"
        path.write_bytes(f.getvalue())
        try:
            code, demo_v = _identify_extract(path)
        except Exception as e:  # noqa: BLE001 - not the extract template
            st.error(f"{f.name}: FAI could not read this as an ERP extract (no REPORT_INFO sheet with a company "
                     f"code: {e}).")
            continue
        if code is None:
            st.error(f"{f.name}: no company code in its REPORT_INFO sheet, so FAI cannot tell whose extract it is.")
            continue
        if code not in P.ENTITIES:
            st.error(f"{f.name}: " + ("this is the head office's file; FAI Grp. Agent reads it at consolidation, so "
                                      "there is nothing for FAI Sub. Agent to run." if code == 1000 else
                                      f"company {code} is not one of the subsidiaries FAI runs for."))
            continue
        if any(c == code for c, _, _ in items):
            st.warning(f"Two files for {ent_name(code)}: using {f.name}, the later one.")
        items = [i for i in items if i[0] != code] + [(code, path, demo_v or max(P.ENTITIES[code]["versions"]))]
        log("extract_uploaded", "Subsidiary finance team", f"{f.name}: {ent_name(code)} – FAI Sub. Agent started")
    if items:
        with st.spinner("Validating and calculating the variances…"):
            queue_reasons(items)
        st.rerun()


def pack_status_table():
    s = S()
    if not s["packs"]:
        return
    rows = []
    for c in P.ENTITIES:
        h = (s["packs"].get(c) or {}).get("header")
        if h:
            v = h["report_version"]
            rows.append({"Subsidiary": ent_name(c), "Version": f"v{v}", "Status": h["status"],
                         "Approval email": "sent – waiting" if f"pack-{c}-v{v}" in mail_slots() else "–"})
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)


def _hand_to_fm(code):
    """After a clean run the agent finishes the hand-off itself: builds the MIS report and BRM deck and, with email
    approvals on, emails the Finance Manager. People still approve; nobody has to press a button to ask them."""
    s = S()
    pkg = s["packs"].get(code)
    if not pkg or pkg["header"]["status"] != "Pending approval":
        return
    h = pkg["header"]
    if code not in s["files"]:
        try:
            s["files"][code] = {k: str(v) for k, v in
                                P.render_sub(pkg, Path(s["workdir"]) / f"{code}_v{h['report_version']}").items()}
            log("reports_built", "FAI Sub. Agent", f"{ent_name(code)} MIS + BRM")
        except Exception as e:  # noqa: BLE001 - the Finance Manager can still build them on the approval page
            log("reports_failed", "FAI Sub. Agent", f"{ent_name(code)}: {e}")
    if email_on():
        slot = f"pack-{code}-v{h['report_version']}"
        if slot not in mail_slots():
            _email_pack_request(code, slot)


def _submit_pack(code, prep, out):
    s = S()
    old = s["packs"].get(code)
    if old:  # an approval email for the previous version must not approve this one
        approval_store().cancel(mail_slots().pop(f"pack-{code}-v{old['header']['report_version']}", ""))
    carry = [e for e in (old or {}).get("audit_log", []) if e["event"] in ("rejected", "escalated")]
    pkg = P.submit(prep, out["commentary"], carry_audit=carry)
    s["packs"][code] = pkg
    s["files"].pop(code, None)
    s["cons"], s["group"], s["group_files"], s["group_draft"] = None, None, None, None
    log("submitted", "FAI Sub. Agent",
        f"{ent_name(code)} v{pkg['header']['report_version']} pending Finance Manager approval")


def page_sub():
    st.title("1 · Run FAI Sub. Agent")
    st.caption("Who acts: the subsidiary finance team, after the books close.")
    st.markdown("**The upload is the trigger.** Drop each subsidiary's month-end ERP extract below. FAI reads which "
                "company each file belongs to and starts at once: validation and calculations in code, then it asks "
                "each **Finance Manager for the reasons** behind the material variances and the forecast methods. "
                "With their answers, Claude writes the commentary (all companies at the same time), then the Arabic "
                "summary, the MIS and BRM, and the approval email to each Finance Manager.")
    erp_drop()
    reasons_ui()
    pack_status_table()
    with st.expander("Demo files: the synthetic ERP extracts to drop in"):
        st.caption("Fictional companies. Download them, then drop them in the box above. The Mirage Sips v2 file "
                   "is the corrected extract, for the resubmission after the group query.")
        for code, e in P.ENTITIES.items():
            for v, x in e["versions"].items():
                f = P.DATA / x["extract"]
                st.download_button(f"⬇ {f.name}  ·  {e['short']} v{v} – {x['label']}", f.read_bytes(), f.name,
                                   key=f"demo-dl-{code}-{v}")
    names = " and ".join(P.ENTITIES[c]["short"] for c in P.ENTITIES)
    if st.button(f"Or run {names} with the built-in demo extracts", key="run-all"):
        run_all_subs()
        st.rerun()
    st.divider()
    st.markdown("**One subsidiary** – for a resubmission (e.g. the corrected Mirage Sips v2), your own extract, or "
                "to edit the Finance Manager's reasons before running. The all-subsidiaries run uses each company's "
                "first-submission extract (v1).")
    code = st.selectbox("Subsidiary", list(P.ENTITIES), format_func=lambda c: P.ENTITIES[c]["name"], key="sub-entity")
    versions = P.ENTITIES[code]["versions"]
    opts = [f"v{v} · {x['label']}" for v, x in versions.items()] + ["Upload your own extract (same template)"]
    src = st.radio("ERP extract", opts, key=f"src-{code}")
    if src.startswith("Upload"):
        up = st.file_uploader("ERP extract (.xlsx, same sheets as the demo template)", type=["xlsx"])
        version = (S()["packs"].get(code, {}).get("header", {}).get("report_version", 0)) + 1
        extract = None
        if up is not None:
            extract = Path(S()["workdir"]) / f"upload_{code}_{up.name}"
            extract.write_bytes(up.getvalue())
        base_version = max(versions)
    else:
        version = int(src[1])
        base_version = version
        extract = P.DATA / versions[version]["extract"]
    with st.expander("Finance Manager inputs: forecast assumptions and reasons", expanded=False):
        assumptions = _assumption_editor(code, base_version)
    if st.button(f"Run FAI Sub. Agent for {ent_name(code)}", disabled=extract is None):
        n = len(assumptions["assumptions"])
        given = sum(1 for a in assumptions["assumptions"].values() if a.get("reason"))
        assumptions["fm_input"] = {"by": P.ENTITIES[code]["fm"], "at": wf.now(), "items": n,
                                   "reasons_given": given, "methods_given": n}
        log("reasons_submitted", P.ENTITIES[code]["fm"], f"{ent_name(code)}: {given} of {n} items explained")
        if run_sub(code, extract, assumptions, version, data_version=base_version):
            st.rerun()

    prep = S()["drafts"].get(code)
    if not prep:
        return
    st.divider()
    with st.expander("Validation results", expanded=prep["blocked"]):
        st.dataframe(pd.DataFrame(prep["res"]["validation"]), hide_index=True)
    if prep["blocked"]:
        st.error("The run stopped because the extract failed validation. Fix the rows named above in the ERP "
                 "and run again. Nothing was sent to Claude.")
        return
    out = prep.get("commentary_result")
    if out:
        show_check(out["check"])
        if out["status"] != "PASS" and S()["packs"].get(code, {}).get("header", {}).get("run_id") != prep["res"]["header"]["run_id"]:
            st.warning("Claude had its rewrite and the checker still found issues, so the pack was not submitted. "
                       "A person decides: send the flagged items back to Claude, or correct the inputs and run again.")
            if out.get("commentary") and st.session_state.get("mode") == "Live Claude":
                if st.button("Send the flagged items back to Claude", type="primary", key=f"fix-{code}"):
                    client = live_client()
                    if client:
                        with st.spinner("Claude is fixing the flagged items…"):
                            try:
                                res = P.revise_sub(prep, client, model=secret("FAI_MODEL", llm.DEFAULT_MODEL),
                                                   effort=secret("FAI_EFFORT", llm.DEFAULT_EFFORT))
                            except Exception as e:
                                st.error(f"Claude API error: {e}")
                                return
                        record_calls(f"{ent_name(code)} commentary (fix requested)", res)
                        log("fix_requested", P.ENTITIES[code]["fm"], f"{ent_name(code)}: sent "
                            f"{len(out['check']['errors'])} flagged item(s) back to Claude")
                        prep["commentary_result"] = res
                        if res["status"] == "PASS":
                            _attach_arabic(ent_name(code), res, _arabic_job(code, res["commentary"], client,
                                                                           secret("FAI_MODEL", llm.DEFAULT_MODEL)))
                            _submit_pack(code, prep, res)
                            _hand_to_fm(code)
                        st.rerun()
    pk = S()["packs"].get(code)
    if pk and pk["header"]["status"] == "Pending approval":
        v = pk["header"]["report_version"]
        if f"pack-{code}-v{v}" in mail_slots():
            st.success(f"FAI sent v{v} to the Finance Manager: approval email with the MIS report and BRM deck attached went to "
                       f"{st.session_state.mail_to}. Approve or send back from the email.")
        else:
            st.success(f"FAI sent v{v} to the Finance Manager for approval. The MIS report and BRM deck are ready "
                       "on the approval page.")
        waiting_box(f"pack-{code}-v{v}", lambda it, code=code: _apply_pack_decision(code, it))
        st.caption("In this demo you also play the Finance Manager.")
        st.button("Open the Finance Manager's view →", on_click=go, args=(PAGES[2],))


def _kpis(pkg):
    p = pkg["pnl_summary"]
    lines = [("Revenue", ["revenue"], False), ("Gross profit", ["gross_profit"], False),
             ("Operating costs", ["ga_expenses", "payroll"], True), ("Operating profit", ["operating_result"], False)]
    cols = st.columns(4)
    for col, (label, keys, cost) in zip(cols, lines):
        a = sum(p[k]["actual"] for k in keys)
        b = sum(p[k]["budget"] for k in keys)
        variance_tile(col, label, a, b, a < b if cost else a > b)   # costs are positive amounts here


def balance_sheet_ui(bs, com=None, key="bs"):
    """The balance sheet as the MIS and BRM show it (same view code, so the figures are identical)."""
    import fai_bs_view as bsv
    if not bs:
        st.info("No balance sheet in this pack.")
        return
    v = bsv.view(bs, com)
    cols = st.columns(len(v["tiles"]) + 1)
    for col, t in zip(cols, v["tiles"] + [v["people_tile"]]):
        col.metric(t["lab"], t["val"])
        colour = "green" if t["good"] is True else "red" if t["good"] is False else "gray"
        col.markdown(f":{colour}[{t['delta']}]")
        if t.get("sub"):
            col.caption(t["sub"])
    for k in ("position", "cash", "ledgers", "stock"):
        st.markdown(f"- {v['head'][k]}")
    if (com or {}).get("working_capital", {}).get("overview"):
        st.caption("Claude's overview (checked against the figures): " + com["working_capital"]["overview"])
    t1, t2, t3, t4, t5, t6 = st.tabs(["Financial position", "Cash flow", "Working capital days", "Receivables",
                                      "Payables", "Stock near expiry"])

    def table(rows, cols_map):
        st.dataframe(pd.DataFrame([{lab: (r.get(k, "") if r.get("kind") != "sec" or k == "label" else "")
                                    for k, lab in cols_map.items()} for r in rows]),
                     hide_index=True, use_container_width=True)
    with t1:
        st.caption(f"AED m. {v['open_lbl']} vs {v['close_lbl']}.")
        table([{**r, "label": r["label"].upper() if r.get("kind") == "sec" else r["label"]} for r in v["bs_rows"]],
              {"label": "Line", "open": v["open_lbl"], "close": v["close_lbl"], "mv": "Movement"})
    with t2:
        st.caption("AED m, year to date, as it affects cash.")
        table(v["cf_rows"], {"label": "Item", "amt": "AED m"})
    with t3:
        st.caption(v["notes"]["days_basis"])
        table(v["days"], {"label": "Measure", "open": v["open_lbl"], "close": v["close_lbl"], "chg": "Change (days)"})
    with t4:
        st.caption("AED k. " + v["notes"]["receivables"])
        table(v["ar_rows"], {"name": "Customer", "terms": "Terms (days)", "b0": "0–30", "b1": "31–60",
                             "b2": "61–90", "b3": "Over 90", "tot": "Total", "share": "Share"})
    with t5:
        st.caption("AED k. " + v["notes"]["payables"])
        table(v["ap_rows"], {"name": "Supplier", "terms": "Terms (days)", "b0": "0–30", "b1": "31–60",
                             "b2": "61–90", "b3": "Over 90", "tot": "Total", "share": "Share"})
    with t6:
        st.caption(v["notes"]["expiry"] + " " + v["notes"]["expiry_method"])
        table(v["exp_rows"], {"name": "Product", "expiry": "Expiry", "days_left": "Days left", "value": "Value (AED k)",
                              "days_sales": "Days of sales held", "risk": "At risk (AED k)"})


def arabic_summary_ui(com):
    ar = (com or {}).get("executive_summary_ar")
    if not ar:
        return
    import fai_arabic
    with st.expander("الملخص التنفيذي · Executive summary in Arabic"):
        rtl_markdown("**" + ar["headline"] + "**\n" + "\n".join(f"- {m}" for m in ar["key_messages"]))
        st.caption(fai_arabic.NOTE_EN)


def _commentary_view(pkg):
    com = pkg["commentary"]
    es = com["executive_summary"]
    st.markdown(f"#### {es['headline']}")
    for m in es.get("key_messages", []):
        st.markdown(f"- {m}")
    arabic_summary_ui(com)
    tabs = st.tabs(["Drivers", "Outlook", "Decisions", "Balance sheet", "Questions for the FM", "Data notes",
                    "Checker"])
    with tabs[0]:
        note = fm_note(pkg)
        st.caption("Who did what: numbers calculated by FAI's code · "
                   + (note[0].lower() + note[1:] if note else "reasons from the Finance Manager's inputs")
                   + " · wording by Claude, checked by code · approval by the Finance Manager.")
        for key, label in (("revenue", "Revenue"), ("gross_profit", "Gross profit"), ("ga", "G&A"),
                           ("payroll", "Payroll")):
            sec = com["sections"].get(key)
            if not sec:
                continue
            st.markdown(f"**{label}: {sec['title']}**  \n{sec['overview']}")
            for d in sec.get("drivers", []):
                tag = ("reason from the Finance Manager" if d.get("reason_status") == "fm_supplied"
                       else "no reason given by the Finance Manager – to confirm")
                st.markdown(f"- {d['text']}  `{tag}`")
    with tabs[1]:
        ol = com.get("outlook") or {}
        st.markdown(f"**{ol.get('title', '')}**  \n{ol.get('overview', '')}")
        for r in ol.get("risks_opportunities", []):
            st.markdown(f"- {r}")
        if ol.get("sensitivity"):
            st.markdown(f"*Sensitivity:* {ol['sensitivity']}")
    with tabs[2]:
        rows = dec.merge(dec.sub_candidates(pkg), com.get("actions", []))
        st.caption("Each decision comes from a rule in the code (lever, headcount, new or discontinued item, "
                   "mapping gap, receivables over 90 days, stock near expiry); Claude only words it. 'In forecast?' "
                   "shows whether the outlook already includes it.")
        st.dataframe(pd.DataFrame([{"Decision": r["action"], "Why it is here": f"{r['source']}: {r['item']}",
                                    "Impact": r["impact"], "In forecast?": r["in_forecast"]} for r in rows]),
                     hide_index=True)
    with tabs[3]:
        balance_sheet_ui(pkg.get("balance_sheet"), com, key=f"bs-{pkg['header'].get('company_code', '')}")
    with tabs[4]:
        qs = com.get("open_questions", [])
        if qs:
            st.dataframe(pd.DataFrame(qs), hide_index=True)
        else:
            st.write("No open questions: every material driver has a Finance Manager reason.")
    with tabs[5]:
        for n in com.get("data_notes", []):
            st.markdown(f"- {n}")
        st.markdown(f"- {com.get('intercompany_note', '')}")
    with tabs[6]:
        show_check(pkg["commentary_check"])


def page_fm():
    st.title("2 · Finance Manager approval")
    st.caption("Who acts: the subsidiary Finance Manager. Nothing reaches the group until it is approved.")
    code = st.selectbox("Subsidiary", list(P.ENTITIES), format_func=lambda c: P.ENTITIES[c]["name"], key="fm-entity")
    s = S()
    pkg = s["packs"].get(code)
    if not pkg:
        st.info("No pack yet. Run FAI Sub. Agent first.")
        st.button("Go to step 1", on_click=go, args=(PAGES[1],))
        return
    h = pkg["header"]
    st.markdown(f"**{h['company_name']}** · {P.PERIOD} · report v{h['report_version']} · {chip(h['status'])}")
    st.caption(f"Materiality: |variance| > AED 50k AND > 5% · top {h['materiality']['top_n']} drivers · "
               f"budget {h['budget_version']}")
    _kpis(pkg)
    _commentary_view(pkg)

    st.divider()
    st.markdown("#### Reports")
    if code not in s["files"]:
        if st.button("Build MIS report and BRM deck", key=f"build-{code}"):
            with st.spinner("Building PDF and PowerPoint…"):
                s["files"][code] = {k: str(v) for k, v in
                                    P.render_sub(pkg, Path(s["workdir"]) / f"{code}_v{h['report_version']}").items()}
                log("reports_built", "FAI Sub. Agent", f"{ent_name(code)} MIS + BRM")
            st.rerun()
    else:
        downloads(s["files"][code], f"sub-{code}-{h['report_version']}")

    st.divider()
    if h["status"] == "Pending approval":
        st.markdown("#### Decision")
        with st.expander("Edit before approving (every edit is logged and re-checked by the group)"):
            msgs = pkg["commentary"]["executive_summary"]["key_messages"]
            i = st.selectbox("Key message", list(range(len(msgs))), key=f"km-{code}",
                             format_func=lambda x: f"{x + 1}. {msgs[x][:70]}…")
            new = st.text_area("New wording", msgs[i], key=f"edit-{code}-{i}")
            if st.button("Save edit", key=f"save-{code}") and new != msgs[i]:
                wf.fm_manual_edit(pkg, ["commentary", "executive_summary", "key_messages", i], new,
                                  P.ENTITIES[code]["fm"], "edited in review")
                s["files"].pop(code, None)
                st.rerun()
            if code == 1200 and h["report_version"] == 1:
                st.caption("Demo helper: apply the two edits from the month-end script – the HR payroll figure "
                           "typed over (+AED 12,000) and key message 1 softened to 'slightly ahead of budget'.")
                if st.button("Apply demo edits", key="demo-edits"):
                    hr = next(j for j, d in enumerate(pkg["payroll_by_dept"]) if d["cost_center"] == "BV-HR")
                    wf.fm_manual_edit(pkg, ["payroll_by_dept", hr, "actual"],
                                      round(pkg["payroll_by_dept"][hr]["actual"] + 12000, 2),
                                      P.ENTITIES[code]["fm"], "accrual for HR consultant added in the report")
                    wf.fm_manual_edit(pkg, ["commentary", "executive_summary", "key_messages", 0],
                                      "Revenue AED 74.63m, slightly ahead of budget; Karak Chai launch adds AED 1.88m.",
                                      P.ENTITIES[code]["fm"], "softened wording")
                    s["files"].pop(code, None)
                    st.rerun()
        slot = f"pack-{code}-v{h['report_version']}"
        inapp = st.container()
        if email_on():
            if slot not in mail_slots():
                if st.button(f"📧 Email the approval request to {st.session_state.mail_to}", type="primary",
                             key=f"mailreq-{code}", help="FAI emails this automatically after a run when email "
                             "approvals are on. Use this if email was turned on later or the email failed."):
                    _email_pack_request(code, slot)
                    st.rerun()
            waiting_box(slot, lambda it, code=code: _apply_pack_decision(code, it))
            inapp = st.expander("Approve or reject here instead (in-app)")
        with inapp:
            c1, c2 = st.columns(2)
            with c1:
                if st.button("Approve pack", type="secondary" if email_on() else "primary", key=f"approve-{code}"):
                    approval_store().cancel(mail_slots().pop(slot, ""))
                    s["packs"][code] = wf.approve(pkg, P.ENTITIES[code]["fm"])
                    log("approved", P.ENTITIES[code]["fm"], f"{ent_name(code)} v{h['report_version']}")
                    _after_approval()
                    st.rerun()
            with c2:
                why = st.text_area("Reason for rejection", key=f"why-{code}",
                                   placeholder="e.g. Recheck the payroll accrual for September")
                if st.button("Reject", key=f"reject-{code}", disabled=not why):
                    approval_store().cancel(mail_slots().pop(slot, ""))
                    s["packs"][code] = wf.reject(pkg, P.ENTITIES[code]["fm"], why)
                    log("rejected", P.ENTITIES[code]["fm"], f"{ent_name(code)}: {why}")
                    st.rerun()
    elif h["status"] == "Approved":
        st.success(f"Approved by {h['approved_by']} at {h['approved_at']} UTC. Sent to FAI Grp. Agent, which "
                   "starts the group review by itself once every pack is approved.")
        st.button("Next: group review →", on_click=go, args=(PAGES[3],))
    else:
        rounds = sum(1 for e in pkg["audit_log"] if e["event"] == "rejected")
        st.warning(f"Status: {h['status']} ({rounds} rejection(s)). Correct the data and run FAI Sub. Agent again. "
                   "After 3 rejections the pack is escalated to the Group Finance Manager.")
    with st.expander("Audit log for this pack"):
        st.dataframe(pd.DataFrame(pkg["audit_log"]), hide_index=True)


def _email_pack_request(code, slot):
    """Finance Manager approval by email: summary, the MIS report and BRM deck attached, Approve / Send back
    buttons."""
    s = S()
    pkg = s["packs"][code]
    h, p = pkg["header"], pkg["pnl_summary"]
    if code not in s["files"]:
        with st.spinner("Building the MIS report and BRM deck to attach…"):
            s["files"][code] = {k: str(v) for k, v in
                                P.render_sub(pkg, Path(s["workdir"]) / f"{code}_v{h['report_version']}").items()}
    rows = [("Company", f"{h['company_name']} · report v{h['report_version']}"), ("Period", P.PERIOD)]
    for key, lab in (("revenue", "Revenue YTD"), ("gross_profit", "Gross profit YTD"),
                     ("operating_result", "Operating profit YTD")):
        v = p[key]
        rows.append((lab, f"{money(v['actual'])} vs budget {money(v['budget'])} ({money(v['actual'] - v['budget'], True)})"))
    if pkg.get("forecast"):
        o = pkg["forecast"]["pnl"]["operating_result"]
        rows.append(("Full-year operating profit", f"{money(o['latest_estimate'])} vs budget {money(o['fy_budget'])}"))
    chk = pkg.get("commentary_check") or {}
    rows.append(("Commentary check", f"{chk.get('status', '–')} · {chk.get('numbers_checked', 0)} numbers traced"))
    rows.append(("Headline", pkg["commentary"]["executive_summary"]["headline"]))
    att, names = P.pack_attachments(s["files"][code])
    request_approval(slot, "pack", f"{code}-v{h['report_version']}", P.ENTITIES[code]["fm"],
                     f"{h['company_name']} – month-end pack v{h['report_version']}",
                     "FAI Sub. Agent has prepared the month-end pack. Numbers are calculated by code and the "
                     "commentary has passed the guardrail check. "
                     + (f"Please review the attached {names}, then approve or send it back." if att else
                        "Please review the pack in FAI, then approve or send it back."), rows, att)


def _apply_pack_decision(code, it):
    s = S()
    pkg = s["packs"].get(code)
    if not pkg or pkg["header"]["status"] != "Pending approval":
        return
    who = f"{P.ENTITIES[code]['fm']} (by email)"
    if it["decision"] == "approve":
        s["packs"][code] = wf.approve(pkg, who)
        log("approved", who, f"{ent_name(code)} v{pkg['header']['report_version']} – approved from the email")
        _after_approval()
    else:
        s["packs"][code] = wf.reject(pkg, who, it["comment"])
        log("rejected", who, f"{ent_name(code)}: {it['comment']}")


def _email_query_request(i, slot):
    e = S()["emails"][i]
    rows = [("To", e["to"]), ("Subject", e["subject"])]
    request_approval(slot, "query", f"query-{i}", P.GROUP["fm"], f"Query email to {e['to']}",
                     "FAI Grp. Agent found discrepancies and drafted this query. Approve to send it to the "
                     "subsidiary, or send it back with a comment.", rows, extra_text=e["body"],
                     extra_html=("<div style='white-space:pre-wrap;background:#F3F5F9;border-radius:8px;"
                                 "padding:12px 14px;font-size:13px'>" + mail.html.escape(e["body"]) + "</div>"))


def _apply_query_decision(i, it):
    s = S()
    e = s["emails"][i]
    if not e["status"].startswith("Draft"):
        return
    who = f"{P.GROUP['fm']} (by email)"
    if it["decision"] != "approve":
        e["review_comment"] = it["comment"]
        log("query_email_sent_back", who, f"{e['subject']}: {it['comment']}")
        return
    # deliver the approved query as a real email (in this demo the same person plays the subsidiary FM)
    subj, h, t = mail.notice_email(e["subject"], f"Query from the Group Finance Manager to {e['to']}. In this demo "
                                   "you play every role, so it is delivered to you.", e["body"])
    r = send_mail(subj, h, t, key=f"deliver-{it['token']}")
    s["emails"][i] = P.approve_email(e, who, {"to": st.session_state.mail_to, "email_id": r["id"]} if r["ok"] else None)
    log("query_email_sent", who, e["subject"] + (" – delivered by email" if r["ok"] else " – email failed, simulated"))


def _reviewed_versions(rev) -> dict:
    return {int(c): e.get("report_version") for c, e in (rev or {}).get("entities", {}).items()}


def _run_group_review(auto=False):
    """FAI Grp. Agent review: checks, query email drafts, and the next step. Code only, no Claude call."""
    s = S()
    prev = s["reviews"][-1] if s["reviews"] else None
    rev = P.group_review([s["packs"][c] for c in P.ENTITIES], previous=prev)
    s["reviews"].append(rev)
    s["cons"], s["group"], s["group_files"], s["group_draft"] = None, None, None, None
    s["emails"] += P.query_emails(rev)
    log("group_review", "FAI Grp. Agent", f"{rev['status']}: {len(rev['discrepancies'])} discrepancies"
        + (" (started automatically: every pack approved)" if auto else ""))
    if rev["status"] != "Clean" and email_on():  # each query still needs the Group Finance Manager's approval before it goes out
        for i, e in enumerate(s["emails"]):
            if e["status"].startswith("Draft") and f"query-{i}" not in mail_slots():
                _email_query_request(i, f"query-{i}")
    return rev


def _after_approval():
    """Called after every Finance Manager approval: once all packs are approved, FAI Grp. Agent starts by itself."""
    s = S()
    if not all(status_of(c) == "Approved" for c in P.ENTITIES):
        return
    now = {c: s["packs"][c]["header"]["report_version"] for c in P.ENTITIES}
    if s["reviews"] and _reviewed_versions(s["reviews"][-1]) == now:
        return  # these versions were already reviewed
    _run_group_review(auto=True)


def _consolidate(box):
    """Consolidate, have Claude write the group commentary, and build the group MIS and BRM. Returns True if done."""
    s = S()
    rev = s["reviews"][-1]
    s["group_draft"] = None
    packs = [s["packs"][c] for c in P.ENTITIES]
    over = s["override"] if rev["status"] != "Clean" else None
    cons = P.consolidate(packs, rev, override_by=over)
    st.write("Mapped to the group chart, eliminated intercompany sales, balances, dividends and the investment.")
    client = live_client()
    st.write("Claude is writing the group commentary…" if client else "Loading demo commentary…")
    try:
        out = P.group_commentary(cons, client=client, model=secret("FAI_MODEL", llm.DEFAULT_MODEL),
                                 effort=secret("FAI_EFFORT", llm.DEFAULT_EFFORT),
                                 demo=None if client else P.demo_commentary(None))
    except Exception as e:  # API or network error
        box.update(label="Claude could not be reached", state="error")
        st.error(f"Claude API error: {e}")
        return False
    record_calls("Group commentary", out)
    s["cons"] = cons
    if out["status"] != "PASS":
        box.update(label="Group commentary failed the check – needs a person", state="error")
        s["group_draft"] = out if client else None
        if not client:
            show_check(out["check"])
            st.caption("The demo commentary only matches the clean, resubmitted demo data. Switch to "
                       "Live Claude or resolve the discrepancies first.")
        return False
    st.write("Translating the executive summary into Arabic…")
    _attach_arabic("Group", out, _arabic_job(None, out["commentary"], client, secret("FAI_MODEL", llm.DEFAULT_MODEL)))
    s["group"] = out
    log("consolidated", "FAI Grp. Agent", "group pack ready")
    st.write("Building the group MIS report and Group BRM deck…")
    _build_group_files()
    box.update(label="Group pack ready", state="complete")
    return True


def _build_group_files():
    s = S()
    sent = [e for e in s["emails"] if not e["status"].startswith("Draft")]
    try:
        s["group_files"] = {k: str(v) for k, v in P.render_group(
            s["cons"], s["group"]["commentary"], s["group"]["check"], s["reviews"][0], sent,
            Path(s["workdir"]) / "group").items()}
        log("reports_built", "FAI Grp. Agent", "group MIS + BRM")
    except Exception as e:  # noqa: BLE001 - the button on page 4 can build them again
        log("reports_failed", "FAI Grp. Agent", str(e))
        return
    _email_group_pack()


def _email_group_pack():
    """The close ends with the final group MIS report and Group BRM deck in the Group Finance Manager's inbox,
    for the records. Sent once per group pack; skipped when email is off."""
    s = S()
    key = f"group-pack-{Path(s['workdir']).name}-{len(s['reviews'])}-{len(s['llm_calls'])}"
    if not email_on() or not s.get("group_files") or s.get("group_mailed") == key:
        return
    att, names = P.pack_attachments(s["group_files"])
    if not att:
        return
    cons, com = s["cons"], s["group"]["commentary"]
    g = cons["pnl"]["group"]
    rows = [("Group", f"{P.GROUP['name']} · consolidated"), ("Period", P.PERIOD)]
    for k, lab in (("revenue", "Revenue YTD"), ("operating_result", "Operating profit YTD")):
        rows.append((lab, f"{money(g[k]['actual'])} vs budget {money(g[k]['budget'])} "
                          f"({money(g[k]['variance'], True)})"))
    rev = s["reviews"][-1]
    rows += [("Group review", f"{rev['status']} · {len(s['reviews'])} review(s), "
                              f"{len(rev.get('resolution_log') or [])} item(s) resolved"),
             ("Commentary check", f"{s['group']['check'].get('status', '–')} · "
                                  f"{s['group']['check'].get('numbers_checked', 0)} numbers traced"),
             ("Headline", com["executive_summary"]["headline"])]
    subj, h, t = mail.records_email(f"{P.GROUP['name']} – group month-end pack {P.PERIOD}",
                                    f"The month-end close is complete. Attached for your records: the group {names}, "
                                    "built from the approved subsidiary packs after a clean group review.", rows)
    r = send_mail(subj, h, t, att, key=key)
    if r["ok"]:
        s["group_mailed"] = key
        log("group_pack_sent", "FAI Grp. Agent", f"group {names} emailed to {P.GROUP['fm']} for the records")


def auto_consolidate():
    """Runs at the top of every app run, on whichever page the user is: once the latest group review is clean,
    FAI Grp. Agent consolidates by itself. It is marked done only when the attempt finishes, so a run that is
    cut short (a click or a refresh while Claude writes) simply starts again on the next run, with no button
    (live run 29 Dec, log 14: the group pack waited for a click after Mirage Sips v2 was approved)."""
    s = S()
    if s["group"] is not None or s.get("group_draft") or not s["reviews"] \
            or s["reviews"][-1]["status"] != "Clean" or s.get("auto_cons_for") == len(s["reviews"]):
        return
    try:
        with st.status("Group review clean – FAI Grp. Agent is consolidating…", expanded=True) as box:
            done = _consolidate(box)
    except Exception:   # a real error is tried once; Streamlit's rerun/stop signals are not Exceptions
        s["auto_cons_for"] = len(s["reviews"])
        raise
    s["auto_cons_for"] = len(s["reviews"])   # one automatic attempt per review; page 4 can run it again
    if done:
        st.success("Group pack ready: consolidation, group commentary, group MIS and Group BRM deck.")
        st.button("Open the group pack →", type="primary", on_click=go, args=(PAGES[4],), key="auto-cons-open")


def page_group():
    st.title("3 · Group review & queries")
    st.caption("Who acts: FAI Grp. Agent checks; the Group Finance Manager approves every query email.")
    s = S()
    rows = [{"Subsidiary": P.ENTITIES[c]["name"], "Version": s["packs"].get(c, {}).get("header", {}).get("report_version"),
             "Status": status_of(c)} for c in P.ENTITIES]
    st.dataframe(pd.DataFrame(rows), hide_index=True)
    ready = all(status_of(c) == "Approved" for c in P.ENTITIES)
    pending = [ent_name(c) for c in P.ENTITIES if status_of(c) == "Pending approval"]
    if pending:
        st.info(f"Waiting for Finance Manager approval: {', '.join(pending)}. The group review starts by itself "
                "once every pack is approved.")
        st.button("Go to Finance Manager approval →", on_click=go, args=(PAGES[2],), key="goto-fm")
    elif not ready:
        st.info("The group review starts when every subsidiary pack is approved by its Finance Manager.")
    if ready and not s["reviews"]:
        _after_approval()  # e.g. packs approved before this version of the app
        st.rerun()
    if st.button("Run FAI Grp. Agent review again" if s["reviews"] else "Run FAI Grp. Agent review",
                 disabled=not ready, help="FAI runs the review by itself when the last pack is approved. "
                 "Use this to run it again."):
        _run_group_review()
        st.rerun()
    if not s["reviews"]:
        return
    rev = s["reviews"][-1]
    st.divider()
    st.markdown(f"#### Review {len(s['reviews'])}: {chip(rev['status'])}")
    st.dataframe(pd.DataFrame(rev["checks"]), hide_index=True)
    if rev.get("resolution_log"):
        st.markdown("**Resolution log** (items from the previous review)")
        st.dataframe(pd.DataFrame(rev["resolution_log"])[["id", "entity_name", "title", "status", "how"]],
                     hide_index=True)
    if rev["discrepancies"]:
        st.markdown("**Discrepancies**")
        st.dataframe(pd.DataFrame(rev["discrepancies"])[["id", "entity_name", "severity", "title", "detail", "action"]],
                     hide_index=True)
    drafts = [i for i, e in enumerate(s["emails"]) if e["status"].startswith("Draft")]
    for i in drafts:
        e = s["emails"][i]
        with st.container(border=True):
            st.markdown(f"**Query email draft** – to {e['to']}  \n**Subject:** {e['subject']}")
            body = st.text_area("Body (you can edit before approving)", e["body"], height=260, key=f"mail-{i}")
            if e.get("review_comment"):
                st.warning(f"Sent back by the Group Finance Manager: {e['review_comment']}")
            slot = f"query-{i}"
            inapp = st.container()
            if email_on():
                if slot not in mail_slots():
                    if st.button(f"📧 Email it to the Group Finance Manager for approval ({st.session_state.mail_to})",
                                 type="primary", key=f"mailq-{i}"):
                        e["body"] = body
                        _email_query_request(i, slot)
                        st.rerun()
                waiting_box(slot, lambda it, i=i: _apply_query_decision(i, it))
                inapp = st.expander("Approve here instead (in-app, simulated send)")
            with inapp:
                if st.button("Approve and send (simulated)", type="secondary" if email_on() else "primary",
                             key=f"send-{i}"):
                    approval_store().cancel(mail_slots().pop(slot, ""))
                    e["body"] = body
                    s["emails"][i] = P.approve_email(e)
                    log("query_email_sent", P.GROUP["fm"], e["subject"])
                    st.rerun()
    sent = [e for e in s["emails"] if not e["status"].startswith("Draft")]
    if sent:
        with st.expander(f"Sent query emails ({len(sent)})"):
            for e in sent:
                st.markdown(f"**{e['subject']}** · {e['status']} · {e.get('sent_at', '')}")
    if rev["status"] == "Clean":
        st.success("Review clean: FAI Grp. Agent consolidates by itself." if s["group"] is None else
                   "Review clean and the group pack is ready.")
        st.button("Open the group pack →", type="primary", on_click=go, args=(PAGES[4],))
        return
    st.warning("Consolidation is blocked until the subsidiary corrects the data and resubmits (or the Group FM "
               "overrides with the open items noted).")
    if 1200 in P.ENTITIES and s["packs"].get(1200, {}).get("header", {}).get("report_version") == 1:
        st.markdown("**Demo:** Mirage Sips records the missing intercompany invoice, reclassifies Sundry Expenses "
                    "and resubmits: drop the corrected extract (MSF_1200_ERP_Extract_FY2026_P10_v2.xlsx) on page 1, "
                    "and FAI runs it by itself.")
        st.button("Go to page 1 to drop the corrected extract", on_click=go, args=(PAGES[1],), key="go-drop")
        if st.button("Or run it with the built-in corrected extract (v2)"):
            queue_reasons([(1200, P.DATA / P.ENTITIES[1200]["versions"][2]["extract"], 2)])
            go(PAGES[1])
            st.rerun()
    with st.expander("Group Finance Manager override"):
        who = st.text_input("Your name and role", key="ovr-name")
        if st.button("Override and allow consolidation with open items noted", disabled=not who):
            s["override"] = who
            log("override", who, "consolidation allowed with open discrepancies")
            go(PAGES[4])
            st.rerun()


def page_cons():
    st.title("4 · Consolidation & group reports")
    st.caption("Who acts: FAI Grp. Agent consolidates; the Group Finance Manager / CFO reviews the group pack.")
    s = S()
    rev = s["reviews"][-1] if s["reviews"] else None
    if not rev or (rev["status"] != "Clean" and not s["override"]):
        st.info("Consolidation runs only after a clean group review (or a Group FM override).")
        return
    draft = s.get("group_draft")
    if s["group"] is None and draft:
        show_check(draft["check"], "Group guardrail check")
        st.warning("Claude had its rewrite and the checker still found issues. A person decides.")
        if draft.get("commentary") and st.button("Send the flagged items back to Claude", type="primary",
                                                 key="fix-group"):
            client = live_client()
            if client:
                with st.spinner("Claude is fixing the flagged items…"):
                    try:
                        res = P.revise_group(s["cons"], draft, client, model=secret("FAI_MODEL", llm.DEFAULT_MODEL),
                                             effort=secret("FAI_EFFORT", llm.DEFAULT_EFFORT))
                    except Exception as e:
                        st.error(f"Claude API error: {e}")
                        return
                record_calls("Group commentary (fix requested)", res)
                log("fix_requested", P.GROUP["fm"], "group commentary sent back to Claude")
                if res["status"] == "PASS":
                    _attach_arabic("Group", res, _arabic_job(None, res["commentary"], client,
                                                             secret("FAI_MODEL", llm.DEFAULT_MODEL)))
                    s["group"], s["group_draft"] = res, None
                    log("consolidated", "FAI Grp. Agent", "group pack ready")
                else:
                    s["group_draft"] = res
                st.rerun()
        st.caption("Or run the consolidation again to get a fresh draft.")
    if s["group"] is None:
        if st.button("Consolidate and write the group report", type="primary",
                     help="Starts by itself after a clean review; use this after an override or to run it again."):
            with st.status("FAI Grp. Agent consolidating…", expanded=True) as box:
                done = _consolidate(box)
            if done or s["group_draft"]:
                st.rerun()
        return
    cons, com = s["cons"], s["group"]["commentary"]
    g = cons["pnl"]["group"]
    cols = st.columns(4)
    for col, (label, key) in zip(cols, [("Revenue", "revenue"), ("Gross profit", "gross_profit"),
                                        ("Payroll", "payroll"), ("Operating profit", "operating_result")]):
        variance_tile(col, label, g[key]["actual"], g[key]["budget"], g[key]["direction"] == "favourable")
    st.caption("Group materiality: |variance| > AED 75k AND > 5%.")
    st.markdown(f"#### {com['executive_summary']['headline']}")
    for m in com["executive_summary"].get("key_messages", []):
        st.markdown(f"- {m}")
    arabic_summary_ui(com)
    st.markdown("#### Decisions for the Group CFO")
    rows = dec.merge(dec.group_candidates(cons), com.get("actions", []))
    st.dataframe(pd.DataFrame([{"Decision": r["action"], "Why it is here": f"{r['source']}: {r['item']}",
                                "Impact": r["impact"], "In forecast?": r["in_forecast"]} for r in rows]),
                 hide_index=True)
    st.markdown("#### Financial position (consolidated)")
    balance_sheet_ui(cons.get("balance_sheet"), com, key="bs-group")
    show_check(s["group"]["check"], "Group guardrail check")
    st.markdown("#### Group reports")
    if not s["group_files"]:
        if st.button("Build group MIS and Group BRM deck"):
            with st.spinner("Building PDF and PowerPoint…"):
                _build_group_files()
            st.rerun()
    else:
        downloads(s["group_files"], "group")
        if s.get("group_mailed"):
            st.caption(f"📧 Emailed to the {P.GROUP['fm']} for the records ({st.session_state.get('mail_to', '')}).")


def rtl_markdown(text):
    """Arabic questions and answers read right to left; everything else as normal markdown."""
    import fai_arabic
    if len(fai_arabic.ARABIC_LETTER.findall(text)) > len(text) * 0.2:
        import html
        import re as _re
        body = html.escape(text.replace("\\$", "$")).replace("**", "")
        lines = [ln.strip() for ln in body.splitlines()]
        out, items = [], []
        for ln in lines + [""]:
            if _re.match(r"^[-*•]\s+", ln):
                items.append(_re.sub(r"^[-*•]\s+", "", ln))
                continue
            if items:
                out.append("<ul style='margin:4px 18px 4px 0;padding:0'>" + "".join(f"<li>{i}</li>" for i in items)
                           + "</ul>")
                items = []
            if ln:
                out.append(f"<p style='margin:0 0 6px'>{ln}</p>")
        st.markdown("<div dir='rtl' lang='ar' style='text-align:right;line-height:1.8'>" + "".join(out) + "</div>",
                    unsafe_allow_html=True)
    else:
        st.markdown(text)


SUGGESTED_GROUP = ["Why is group operating profit behind budget?",
                   "Which subsidiary is driving the shortfall, and why?",
                   "What if rice costs rise another 10% in November and December?",
                   "What happens to full-year profit if Mirage Sips cuts 2 Commercial roles from December?",
                   "Which customers owe us the most, and how much is over 90 days?",
                   "لماذا الربح التشغيلي للمجموعة أقل من الموازنة؟"]
SUGGESTED_SUB = ["Why is Dune & Date Foods operating profit behind budget?",
                 "What if rice costs rise another 10% in November and December?",
                 "Is the Karak Chai launch paying off at Mirage Sips?",
                 "Where is Mirage Sips payroll over budget, and why?"]


def _ask(question):
    s = S()
    client = get_client(secret("ANTHROPIC_API_KEY"))
    data = ask.Data(s["packs"], P.ENTITIES, s["cons"], s["reviews"][-1] if s["reviews"] else None, s["emails"])
    history = []
    for h in s["ask"][-3:]:
        if h["status"] == "PASS":
            tools = ", ".join(sorted({x["tool"] for x in h.get("steps", []) if x.get("ok")})) or "earlier answers"
            history += [{"role": "user", "content": h["q"]},
                        {"role": "assistant", "content": f"{h['answer']}\n\n[FAI note: figures from {tools}; "
                                                          "passed the number check]"}]
    with st.spinner("FAI is looking it up…"):
        try:
            res = ask.ask(client, question, data, history, model=secret("FAI_MODEL", llm.DEFAULT_MODEL),
                          effort=secret("FAI_ASK_EFFORT", "low"))
        except Exception as e:
            st.error(f"Claude API error: {e}")
            return
    record_calls(f"Ask FAI: {question[:50]}", res)
    s["ask"].append({"q": question, **res})
    log("ask_fai", "CFO", f"{question[:60]} -> {res['status']} ({len(res['steps'])} tool calls)")
    st.rerun()


def page_ask():
    st.title("5 · Ask FAI")
    st.caption("Who acts: the CFO or a Finance Manager. Claude answers by calling FAI's own tools; what-ifs are "
               "re-run in code; every number in the answer is traced to what the tools returned.")
    s = S()
    if not s["packs"]:
        st.info("Run FAI Sub. Agent for at least one subsidiary first.")
        st.button("Go to step 1", on_click=go, args=(PAGES[1],), key="ask-go1")
        return
    if st.session_state.get("mode") != "Live Claude":
        st.info("Ask FAI needs a live Claude connection. Choose **Live Claude** in the sidebar.")
        return
    for h in s["ask"]:
        with st.chat_message("user"):
            rtl_markdown(h["q"])
        with st.chat_message("assistant"):
            if h["status"] == "PASS":
                rtl_markdown(h["answer"].replace("$", "\\$"))
                secs = sum(c["seconds"] for c in h["calls"])
                cost = sum(c.get("cost_usd") or 0 for c in h["calls"])
                st.caption(f"✓ {h['check']['numbers_checked']} numbers traced to FAI data · {len(h['steps'])} tool "
                           f"call(s) · {secs:.0f} s · USD {cost:.3f}")
            else:
                st.warning("FAI withheld this answer: the checker could not trace every number to FAI's data. "
                           "Try asking more specifically.")
                st.caption("; ".join(e["detail"] for e in h["check"]["errors"][:3]))
            if h["steps"]:
                with st.expander("How FAI answered"):
                    for i, stp in enumerate(h["steps"], 1):
                        args = ", ".join(f"{k}={v}" for k, v in (stp["input"] or {}).items())
                        st.markdown(f"{i}. `{stp['tool']}`({args})" + ("" if stp["ok"] else f" – {stp['error']}"))
    left = MAX_QUESTIONS - len(s["ask"])
    if left <= 0:
        st.info(f"This session has used its {MAX_QUESTIONS} questions. Use Restart demo to begin again.")
        return
    if not s["ask"]:
        st.markdown("**Try one of these:**")
        options = SUGGESTED_GROUP if s["cons"] else SUGGESTED_SUB
        cols = st.columns(2)
        for i, q in enumerate(options):
            if cols[i % 2].button(q, key=f"sugg-{i}"):
                _ask(q)
    q = st.chat_input(f"Ask about the results ({left} questions left)")
    if q:
        _ask(q)


def page_log():
    st.title("6 · Execution log")
    st.caption("Every Claude call, check, approval, edit, rejection and email – the evidence behind each report.")
    s = S()
    calls = pd.DataFrame(s["llm_calls"])
    st.markdown("#### Claude calls")
    if calls.empty:
        st.write("No live Claude calls yet in this session (demo mode uses commentary written earlier).")
    else:
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Calls", len(calls))
        c2.metric("Tokens in / out", f"{int(calls.input_tokens.sum()):,} / {int(calls.output_tokens.sum()):,}")
        c3.metric("Cost (USD, list price)", f"{calls.cost_usd.fillna(0).sum():.3f}")
        c4.metric("Claude time (s)", f"{calls.seconds.sum():.0f}")
        st.dataframe(calls, hide_index=True)
    st.markdown("#### Workflow events")
    ev = list(s["events"])
    for c, p in s["packs"].items():
        ev += [{**e, "entity": ent_name(c)} for e in p["audit_log"]]
    if ev:
        st.dataframe(pd.DataFrame(ev).sort_values("at"), hide_index=True)
    dump = {"build": P.BUILD, "code_on_disk": code_on_disk(), "packs": s["packs"], "reviews": s["reviews"], "emails": s["emails"], "claude_calls": s["llm_calls"],
            "events": s["events"], "consolidation": s["cons"], "group_commentary": s["group"],
            "ask_fai": [{k: v for k, v in h.items() if k != "calls"} for h in s["ask"]]}
    st.download_button("Download full log (JSON)", json.dumps(dump, indent=1, default=str),
                       file_name="fai_execution_log.json", mime="application/json")


def page_approval(token: str):
    """Opened from the Approve / Send back buttons in an approval email (a separate browser session)."""
    st.markdown("## 📊 FAI · Finance AI – approval")
    it = approval_store().get(token)
    if not it:
        st.error("This approval link is not valid. The demo may have restarted since the email was sent: "
                 "go back to the FAI tab and send the request again, or approve there.")
        return
    sm = it["summary"]
    st.markdown(f"### {sm['title']}")
    st.caption(f"Approval requested from: {sm['role']} · sent {it['created'][:16].replace('T', ' ')} UTC · "
               "synthetic demo data")
    st.write(sm["intro"])
    st.table(pd.DataFrame(sm["rows"], columns=["", "Value"]).set_index(""))
    if sm.get("extra_text"):
        st.text_area("Email for review", sm["extra_text"], height=220, disabled=True)
    if it["status"] == "Cancelled":
        st.info("This request is no longer open: FAI sent a newer version, or the decision was made in the app. "
                "Use the latest email.")
        st.stop()
    if it["status"] != "Pending":
        st.info(f"Decision recorded: **{it['status']}** at {(it['decided_at'] or '')[:16].replace('T', ' ')} UTC."
                + (f" Comment: {it['comment']}" if it.get("comment") else ""))
        return
    want = st.query_params.get("action", "approve")
    if want == "approve":
        # One click: the Approve button in the email is the approval. The waiting FAI session picks it up
        # within seconds and moves on. (Send back still opens a form, because it needs a comment.)
        ok, msg = approval_store().decide(token, "approve")
        if ok:
            st.success(f"Approved by {sm['role']}. FAI has moved on – you can close this tab.")
            at = (approval_store().get(token) or {}).get("decided_at") or ""
            st.caption(f"Recorded at {at[:16].replace('T', ' ')} UTC from the email link.")
        else:
            st.error(msg)
        return
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Send back**")
        why = st.text_area("What needs to change?", key="sendback-why",
                           placeholder="e.g. Recheck the payroll accrual for September")
        if st.button("Send back", type="primary", disabled=not why):
            ok, msg = approval_store().decide(token, "send_back", why)
            (st.success if ok else st.error)("Sent back with your comment. You can close this tab." if ok else msg)
    with c2:
        st.markdown("**Approve instead**")
        if st.button("Approve"):
            ok, msg = approval_store().decide(token, "approve")
            (st.success if ok else st.error)("Approved. FAI has moved on – you can close this tab." if ok else msg)


# ------------------------------------------------------------------ main
if st.query_params.get("approval"):
    page_approval(st.query_params["approval"])
    st.caption("FAI prototype · synthetic data only · code calculates, Claude interprets, people approve.")
    st.stop()
S()
if "_goto" in st.session_state:
    st.session_state.page = st.session_state.pop("_goto")
if "page" not in st.session_state:
    st.session_state.page = PAGES[0]
apply_email_decisions()
sidebar()
auto_consolidate()
{PAGES[0]: page_overview, PAGES[1]: page_sub, PAGES[2]: page_fm, PAGES[3]: page_group,
 PAGES[4]: page_cons, PAGES[5]: page_ask, PAGES[6]: page_log}[st.session_state.page]()
st.caption("FAI prototype · synthetic data only · code calculates, Claude interprets, people approve.")
