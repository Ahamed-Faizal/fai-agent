"""House number style (CFO review, Dec 2026).

* Amounts: 'm' from 1,000,000 upwards (1,267,000 -> 1.27m); 'k' below (968,000 -> 968k).
* Percentages only - margin changes are shown as % too, always next to both margins.
* 'Operating profit' (not 'operating result').
"""
from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal


def _half_up(v: float, dp: int) -> Decimal:
    return Decimal(repr(v)).quantize(Decimal(1).scaleb(-dp), rounding=ROUND_HALF_UP)


def amt(x) -> str | None:
    """AED amount in house style, sign kept: 1.27m / -968k / 0k (finance rounding: half up)."""
    if x is None:
        return None
    v = float(x)
    if abs(v) >= 1e6 or _half_up(abs(v) / 1e3, 0) >= 1000:
        return f"{_half_up(v / 1e6, 2):.2f}m"
    return f"{_half_up(v / 1e3, 0):.0f}k"


def aed(x, signed=False) -> str:
    """'AED 152k'; signed: '+AED 152k' / '−AED 1.56m'."""
    s = f"AED {amt(abs(x))}"
    if not signed:
        return s
    return ("+" if x >= 0 else "−") + s


_KEY_FIXES = [(re.compile(r"_(m|k)$"), "_aed"), (re.compile(r"_k_"), "_"), (re.compile(r"^(effects|bridge)_k$"), r"\1"),
              (re.compile(r"(revenue|gp)_bridge_k$"), r"\1_bridge")]


def tidy_keys(node):
    """Rename unit-suffixed keys (amounts are now strings carrying their own unit) and
    'operating_result' -> 'operating_profit' so the model sees the house terminology."""
    if isinstance(node, list):
        return [tidy_keys(v) for v in node]
    if not isinstance(node, dict):
        return node
    out = {}
    for k, v in node.items():
        nk = k.replace("operating_result", "operating_profit")
        for rx, rep in _KEY_FIXES:
            nk = rx.sub(rep, nk)
        out[nk] = tidy_keys(v)
    return out


AMT_RE = re.compile(r"^-?\d+(\.\d+)?[mk]$")
