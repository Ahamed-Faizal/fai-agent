"""
FAI - live Claude calls with the guardrail loop.

    payload (numbers from code) -> Claude writes JSON commentary -> checker
        PASS -> return
        FAIL -> Claude gets the error list for ONE rewrite -> checker
            PASS -> return
            FAIL -> status "needs_person": nothing is submitted; a person decides

Every call is logged (model, tokens, cost estimate, seconds, attempt, check result)
so the web app can show cost and time per task from real runs.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

PROMPTS = Path(__file__).resolve().parent / "prompts"
DEFAULT_MODEL = "claude-sonnet-5-5"
# USD per million tokens (input, output) - Claude API list prices, update if they change
PRICES = {"claude-sonnet-5-5": (2.0, 10.0), "claude-sonnet-5": (2.0, 10.0),
          "claude-opus-5-5": (4.0, 20.0), "claude-haiku-4-5": (1.0, 5.0)}
MAX_TOKENS = 16000
# Effort steers how much the model thinks before answering. The default on Sonnet is "high";
# measured on 4 Dec 2026, "high" used ~13k output tokens and 76 s for one subsidiary.
# The calculations are already done by code, so "medium" is enough for commentary.
DEFAULT_EFFORT = "medium"


class LLMError(RuntimeError):
    pass


def cost_usd(model: str, usage: dict) -> float | None:
    p = PRICES.get(model)
    if not p:
        return None
    return round(usage.get("input_tokens", 0) / 1e6 * p[0] + usage.get("output_tokens", 0) / 1e6 * p[1], 4)


def parse_json(text: str) -> dict:
    """Claude is asked for JSON only; tolerate code fences or stray text around one object."""
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        a = t.find("{")
        if a < 0:
            raise
        # first complete object; anything after it is ignored (live runs 10 Dec: "Extra data" after a valid
        # object cost a retry twice). The guardrail checker still checks every field of what was read.
        obj, _end = json.JSONDecoder().raw_decode(t[a:])
        return obj


def _call(client, model, system, messages, effort=DEFAULT_EFFORT):
    t0 = time.perf_counter()
    extra = {"output_config": {"effort": effort}} if effort else None
    resp = client.messages.create(model=model, max_tokens=MAX_TOKENS, system=system, messages=messages,
                                  extra_body=extra)
    secs = round(time.perf_counter() - t0, 1)
    text = "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", "") == "text")
    usage = {"input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens}
    return text, usage, secs, getattr(resp, "stop_reason", None)


# Wording-only rules: if these are all that is left after the rewrite, one more short pass is allowed.
# Rules about numbers, directions, reasons and coverage never get the extra pass.
STYLE_RULES = {"too_long", "too_many_items", "unit_style", "terminology", "plain_language", "missing_title",
               "bridge_without_total", "vague_forecast"}


def _first_messages(kind: str, payload: dict) -> list:
    task = ("Write the commentary for this subsidiary's YTD MIS/BRM report." if kind == "sub"
            else "Write the commentary for the consolidated group YTD MIS/BRM report.")
    must = (" The JSON must include the `working_capital` object (balance sheet headlines and overview); a reply "
            "without it is rejected." if payload.get("working_capital") else "")
    return [{"role": "user", "content": f"{task} Use only the figures in the data package. "
             "Return JSON only, in the schema from your instructions." + must + "\n\n<data_package>\n"
             + json.dumps(payload, indent=1, ensure_ascii=False) + "\n</data_package>\n\nChecklist before you "
             "answer: every key of the schema is present" + (", including working_capital" if must else "") + "."}]


def _fix_request(errors: list) -> dict:
    return {"role": "user", "content": "The FAI checker rejected this commentary. Fix every error below and "
            "return the full corrected JSON only. Keep everything that was not flagged. For a too_long error, "
            "shorten that text to well under the limit (drop a clause; keep the numbers).\n\n"
            + json.dumps(errors[:40], indent=1, ensure_ascii=False)}


def _style_only(check: dict) -> bool:
    errs = check.get("errors", [])
    return bool(errs) and all(e.get("rule") in STYLE_RULES for e in errs)


def _run(client, kind, payload, check_fn, model, effort, messages, max_attempts, attempt0=0):
    system = (PROMPTS / f"fai_{kind}_commentary_system.md").read_text()
    calls, com, check, attempt = [], None, None, attempt0
    spare = 1   # an unreadable reply (broken JSON) gets one retry that does not use up the content rewrite
    while True:
        attempt += 1
        text, usage, secs, stop = _call(client, model, system, messages, effort)
        call = {"attempt": attempt, "model": model, "effort": effort, **usage, "seconds": secs,
                "cost_usd": cost_usd(model, usage), "stop_reason": stop}
        try:
            com = parse_json(text)
            check = check_fn(com, payload)
        except (json.JSONDecodeError, KeyError, TypeError, AttributeError) as e:
            com = None
            check = {"status": "FAIL", "errors": [{"rule": "invalid_json", "where": "output",
                                                    "detail": f"output could not be read as the JSON schema ({e})"}]}
        call["check"] = check["status"]
        call["errors"] = len(check.get("errors", []))
        # keep what the checker found, so failures can be studied and the instructions improved
        call["error_detail"] = "; ".join(f"{e.get('rule')} @ {e.get('where')}: {e.get('detail')}"
                                         for e in check.get("errors", [])[:10])
        calls.append(call)
        if check["status"] == "PASS":
            return {"status": "PASS", "commentary": com, "check": check, "calls": calls}
        if spare and [e.get("rule") for e in check.get("errors", [])] == ["invalid_json"]:
            spare -= 1
            attempt0 += 1
        done = attempt - attempt0
        # max_attempts tries in total; one extra short pass only when wording is all that is left
        if done >= max_attempts and not (done == max_attempts and _style_only(check)):
            return {"status": "needs_person", "commentary": com, "check": check, "calls": calls}
        messages = messages + [{"role": "assistant", "content": text}, _fix_request(check.get("errors", []))]


def write_commentary(client, kind: str, payload: dict, check_fn, model: str = DEFAULT_MODEL,
                     max_attempts: int = 2, effort: str | None = DEFAULT_EFFORT) -> dict:
    """kind: 'sub' or 'grp'. check_fn(commentary, payload) -> {"status", "errors", ...}.

    Write -> check -> one rewrite with the checker's findings -> (wording-only issues left: one short extra pass).
    Returns {"status": "PASS" | "needs_person", "commentary", "check", "calls": [...]}.
    """
    return _run(client, kind, payload, check_fn, model, effort, _first_messages(kind, payload), max_attempts)


def revise(client, kind: str, payload: dict, commentary: dict, check: dict, check_fn,
           model: str = DEFAULT_MODEL, effort: str | None = DEFAULT_EFFORT, prev_attempts: int = 0) -> dict:
    """A person sends a failed draft back to Claude with the checker's findings (one call)."""
    messages = _first_messages(kind, payload) + [
        {"role": "assistant", "content": json.dumps(commentary, ensure_ascii=False)},
        _fix_request(check.get("errors", []))]
    return _run(client, kind, payload, check_fn, model, effort, messages, 1, attempt0=prev_attempts)


def make_client(api_key: str):
    import anthropic
    return anthropic.Anthropic(api_key=api_key, timeout=300, max_retries=2)
