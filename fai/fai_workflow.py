"""
FAI workflow helpers: Finance Manager approval of a FAI Sub. Agent package.

An approved package = engine results + checked commentary + FM reasons +
approval stamp + audit log. Only approved packages are accepted by FAI Grp. Agent.
In the web app these steps are buttons on the FM approval screen; here they
are plain functions so the workflow can be tested end to end.
"""
from __future__ import annotations

import copy
import json
from datetime import datetime, timezone

import fai_commentary_check as chk
import fai_sub_prompt as sp


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _plain(obj):
    """numpy -> python types (JSON-safe)."""
    return json.loads(json.dumps(obj, default=float))


def submit_for_approval(engine_res: dict, commentary: dict, forecast: dict | None = None,
                        fm_reasons: dict | None = None) -> dict:
    """FAI Sub. Agent attaches the forecast, FM reasons and checked commentary -> 'Pending approval'."""
    pkg = copy.deepcopy(engine_res)
    if forecast is not None:
        pkg["forecast"] = _plain(forecast)
    pkg["fm_reasons"] = fm_reasons or {}
    check = chk.check(commentary, sp.build_payload(pkg, pkg["fm_reasons"]))
    if check["status"] != "PASS":
        raise ValueError(f"Commentary failed the check and cannot be submitted: {check['errors'][:3]}")
    pkg["commentary"] = commentary
    pkg["commentary_check"] = check
    pkg["header"]["status"] = "Pending approval"
    pkg["audit_log"].append({"at": now(), "event": "submitted_for_approval", "by": "FAI Sub. Agent",
                             "detail": f"commentary check PASS ({check['numbers_checked']} numbers)"})
    return pkg


def fm_manual_edit(pkg: dict, path: list, value, by: str, note: str) -> dict:
    """A Finance Manager overrides a value in the pack during review (logged)."""
    node = pkg
    for p in path[:-1]:
        node = node[p]
    old = node[path[-1]]
    node[path[-1]] = value
    pkg["audit_log"].append({"at": now(), "event": "manual_edit", "by": by,
                             "detail": f"{'/'.join(map(str, path))}: {old!r} -> {value!r} ({note})"})
    return pkg


def approve(pkg: dict, approver: str, fm_reasons: dict | None = None) -> dict:
    pkg = copy.deepcopy(pkg)
    if pkg["header"]["status"] != "Pending approval":
        raise ValueError(f"Cannot approve a pack in status {pkg['header']['status']!r}")
    if fm_reasons is not None:
        pkg["fm_reasons"] = fm_reasons
    pkg.setdefault("fm_reasons", {})
    pkg["header"]["status"] = "Approved"
    pkg["header"]["approved_by"] = approver
    pkg["header"]["approved_at"] = now()
    pkg["audit_log"].append({"at": pkg["header"]["approved_at"], "event": "approved", "by": approver,
                             "detail": f"report version {pkg['header']['report_version']}"})
    return pkg


def reject(pkg: dict, approver: str, comments: str) -> dict:
    pkg = copy.deepcopy(pkg)
    pkg["header"]["status"] = "Rejected"
    rounds = sum(1 for e in pkg["audit_log"] if e["event"] == "rejected") + 1
    pkg["audit_log"].append({"at": now(), "event": "rejected", "by": approver, "detail": comments,
                             "round": rounds})
    if rounds >= 3:
        pkg["header"]["status"] = "Escalated to Group Finance Manager"
        pkg["audit_log"].append({"at": now(), "event": "escalated", "by": "FAI",
                                 "detail": "3 rejections: escalated to Group Finance Manager"})
    return pkg
