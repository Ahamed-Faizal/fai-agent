"""
FAI - real email approvals (Resend).

Code sends; people approve. FAI emails the approver a summary with two buttons. Each button opens the FAI app
with a one-time token; the approver confirms there (a click is needed, so mail scanners that open links cannot
approve anything). The waiting session sees the decision and moves on.

  ApprovalStore   in-memory, shared by every session of the running app (st.cache_resource), with send limits
  send()          Resend REST API (https://api.resend.com/emails); transport is injectable for tests
  *_email()       the fixed email layouts (users never type free text into an email body except the query text
                  the Group Finance Manager approves)

Secrets: RESEND_API_KEY, FAI_EMAIL_FROM, FAI_APP_URL, optional FAI_REPLY_TO. Without them FAI keeps the in-app
approve buttons.
"""
from __future__ import annotations

import base64
import html
import json
import re
import secrets
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

API = "https://api.resend.com/emails"
EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")
MAX_PER_SESSION = 12         # emails a browser session may trigger (a full demo run uses 5; re-runs send by themselves)
MAX_PER_DAY = 50             # across the whole app (Resend free plan: 100 a day)
TOKEN_HOURS = 24


def now():
    return datetime.now(timezone.utc)


def valid_email(addr: str | None) -> bool:
    return bool(addr) and len(addr) <= 254 and bool(EMAIL_RE.match(addr.strip()))


@dataclass
class MailConfig:
    api_key: str
    sender: str
    app_url: str
    reply_to: str | None = None

    @classmethod
    def from_secrets(cls, get) -> "MailConfig | None":
        key, sender = get("RESEND_API_KEY"), get("FAI_EMAIL_FROM")
        if not key or not sender:
            return None
        return cls(key, sender, (get("FAI_APP_URL") or "https://fai-agent.streamlit.app").rstrip("/"),
                   get("FAI_REPLY_TO") or None)


def _http(url, payload: dict, headers: dict, timeout=20):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read() or b"{}")
        except ValueError:
            body = {}
        return e.code, body


def send(cfg: MailConfig, to: str, subject: str, html_body: str, text_body: str,
         attachments: list[tuple[str, bytes]] | None = None, idempotency_key: str | None = None,
         transport=None) -> dict:
    """Send one email. Returns {"ok": bool, "id": str|None, "error": str|None}. Never raises."""
    if not valid_email(to):
        return {"ok": False, "id": None, "error": "invalid recipient address"}
    payload = {"from": cfg.sender, "to": [to.strip()], "subject": subject, "html": html_body, "text": text_body}
    if cfg.reply_to:
        payload["reply_to"] = cfg.reply_to
    if attachments:
        payload["attachments"] = [{"filename": n, "content": base64.b64encode(b).decode()} for n, b in attachments]
    headers = {"Authorization": f"Bearer {cfg.api_key}", "Content-Type": "application/json",
               "Accept": "application/json", "User-Agent": "fai-agent/1.0"}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key[:256]
    try:
        status, body = (transport or _http)(API, payload, headers)
    except Exception as e:  # noqa: BLE001 - network problems must not break the app
        return {"ok": False, "id": None, "error": f"{type(e).__name__}: {e}"}
    if 200 <= status < 300 and body.get("id"):
        return {"ok": True, "id": body["id"], "error": None}
    return {"ok": False, "id": None, "error": f"HTTP {status}: {body.get('message') or body.get('name') or body}"}


# ------------------------------------------------------------------ approval store
class ApprovalStore:
    """One per running app. Tokens are single-use, expire after 24 hours and carry no secrets."""

    def __init__(self):
        self._lock = threading.Lock()
        self._items: dict[str, dict] = {}
        self._sent: dict[str, int] = {}          # session id -> emails sent
        self._day: tuple[str, int] = ("", 0)

    def can_send(self, session_id: str) -> tuple[bool, str]:
        with self._lock:
            today = now().date().isoformat()
            day_n = self._day[1] if self._day[0] == today else 0
            if self._sent.get(session_id, 0) >= MAX_PER_SESSION:
                return False, f"This session has sent its {MAX_PER_SESSION} emails. Use the in-app buttons."
            if day_n >= MAX_PER_DAY:
                return False, "The demo's daily email limit is reached. Use the in-app buttons."
            return True, ""

    def count_send(self, session_id: str):
        with self._lock:
            today = now().date().isoformat()
            day_n = self._day[1] if self._day[0] == today else 0
            self._day = (today, day_n + 1)
            self._sent[session_id] = self._sent.get(session_id, 0) + 1

    def sent_by(self, session_id: str) -> int:
        return self._sent.get(session_id, 0)

    def create(self, session_id: str, kind: str, ref: str, to: str, summary: dict) -> str:
        token = secrets.token_urlsafe(24)
        with self._lock:
            self._items[token] = {"token": token, "session": session_id, "kind": kind, "ref": ref, "to": to,
                                  "summary": summary, "created": now().isoformat(timespec="seconds"),
                                  "expires": (now() + timedelta(hours=TOKEN_HOURS)).isoformat(timespec="seconds"),
                                  "status": "Pending", "decision": None, "comment": None, "decided_at": None,
                                  "email_id": None}
        return token

    def set_email_id(self, token: str, email_id: str | None):
        with self._lock:
            if token in self._items:
                self._items[token]["email_id"] = email_id

    def get(self, token: str | None) -> dict | None:
        with self._lock:
            it = self._items.get(token or "")
            return dict(it) if it else None

    def decide(self, token: str, decision: str, comment: str | None = None) -> tuple[bool, str]:
        if decision not in ("approve", "send_back"):
            return False, "Unknown decision."
        with self._lock:
            it = self._items.get(token)
            if not it:
                return False, "This approval link is not valid (the demo may have restarted)."
            if it["status"] != "Pending":
                return False, f"Already decided: {it['status']} at {it['decided_at']} UTC."
            if now().isoformat() > it["expires"]:
                it["status"] = "Expired"
                return False, "This approval link has expired."
            if decision == "send_back" and not (comment or "").strip():
                return False, "Please say what needs to change."
            it.update(status="Approved" if decision == "approve" else "Sent back", decision=decision,
                      comment=(comment or "").strip()[:500] or None,
                      decided_at=now().isoformat(timespec="seconds"))
            return True, it["status"]

    def cancel(self, token: str):
        with self._lock:
            if token in self._items and self._items[token]["status"] == "Pending":
                self._items[token]["status"] = "Cancelled"


# ------------------------------------------------------------------ email layouts
NAVY, TEAL, GREY = "#1F3864", "#0E7C86", "#5b6475"


def _rows(summary_rows):
    return "".join(f"<tr><td style='padding:4px 10px 4px 0;color:{GREY}'>{html.escape(k)}</td>"
                   f"<td style='padding:4px 0;font-weight:600'>{html.escape(str(v))}</td></tr>"
                   for k, v in summary_rows)


def _button(url, label, colour):
    return (f"<a href='{html.escape(url)}' style='display:inline-block;background:{colour};color:#ffffff;"
            f"text-decoration:none;font-weight:700;padding:10px 18px;border-radius:6px;margin-right:8px'>"
            f"{html.escape(label)}</a>")


def _frame(title, intro, body_html, footer):
    return (f"<div style='font-family:Arial,Helvetica,sans-serif;color:#1d2330;max-width:640px'>"
            f"<div style='color:{TEAL};font-weight:700;font-size:12px;letter-spacing:.5px'>FAI · FINANCE AI</div>"
            f"<h2 style='color:{NAVY};margin:6px 0 10px'>{html.escape(title)}</h2>"
            f"<p>{html.escape(intro)}</p>{body_html}"
            f"<p style='font-size:12px;color:{GREY};margin-top:22px;border-top:1px solid #e4e8ef;padding-top:8px'>"
            f"{html.escape(footer)}</p></div>")


FOOTER = ("Synthetic demo data: Falcon Crest Group, Dune & Date Foods and Mirage Sips are fictional. You received "
          "this because this address was entered in the FAI demo. Approve takes effect when you click it; Send back opens FAI so you can add a comment.")


def approval_email(cfg: MailConfig, token: str, role: str, title: str, intro: str,
                   summary_rows: list[tuple[str, str]], extra_html: str = "", extra_text: str = ""):
    """Subject, HTML and text of an approval request."""
    url = f"{cfg.app_url}/?approval={token}"
    body = (f"<table style='border-collapse:collapse;margin:8px 0 14px'>{_rows(summary_rows)}</table>"
            f"{extra_html}<p style='margin:18px 0'>{_button(url + '&action=approve', 'Approve', '#1E6B48')}"
            f"{_button(url + '&action=send_back', 'Send back with a comment', '#A3271B')}</p>"
            f"<p style='font-size:12px;color:{GREY}'>Approval requested from: {html.escape(role)}. "
            f"The link works once and expires in {TOKEN_HOURS} hours.</p>")
    text = (f"{title}\n\n{intro}\n\n" + "\n".join(f"{k}: {v}" for k, v in summary_rows)
            + (f"\n\n{extra_text}" if extra_text else "")
            + f"\n\nApprove: {url}&action=approve\nSend back: {url}&action=send_back\n\n{FOOTER}")
    return f"[FAI] Approval needed: {title}", _frame(title, intro, body, FOOTER), text


def notice_email(title: str, intro: str, body_text: str):
    """A plain notice (e.g. the approved query email delivered to the subsidiary Finance Manager)."""
    body = (f"<div style='white-space:pre-wrap;background:#F3F5F9;border-radius:8px;padding:12px 14px;"
            f"font-size:14px'>{html.escape(body_text)}</div>")
    text = f"{title}\n\n{intro}\n\n{body_text}\n\n{FOOTER}"
    return f"[FAI] {title}", _frame(title, intro, body, FOOTER), text


RECORDS_FOOTER = ("Synthetic demo data: Falcon Crest Group, Dune & Date Foods and Mirage Sips are fictional. You received "
                  "this because this address was entered in the FAI demo. No action is needed.")


def records_email(title: str, intro: str, summary_rows: list[tuple[str, str]]):
    """A for-your-records notice with the files attached and no buttons (e.g. the final group pack)."""
    body = f"<table style='border-collapse:collapse;margin:8px 0 14px'>{_rows(summary_rows)}</table>"
    text = f"{title}\n\n{intro}\n\n" + "\n".join(f"{k}: {v}" for k, v in summary_rows) + f"\n\n{RECORDS_FOOTER}"
    return f"[FAI] For your records: {title}", _frame(title, intro, body, RECORDS_FOOTER), text


def test_email():
    return notice_email("Test email from FAI", "Email delivery from the FAI app is working.",
                        "If you can read this, Resend, the domain and the Streamlit secrets are set up correctly.")
