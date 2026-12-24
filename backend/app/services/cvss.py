"""Severity label from a CVSS v3 vector (https://www.first.org/cvss/v3.1/specification-document)."""
from __future__ import annotations

import math
from typing import Optional

_AV = {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2}
_AC = {"L": 0.77, "H": 0.44}
_PR = {"N": 0.85, "L": 0.62, "H": 0.27}
_PR_CHANGED = {"N": 0.85, "L": 0.68, "H": 0.5}
_UI = {"N": 0.85, "R": 0.62}
_CIA = {"H": 0.56, "L": 0.22, "N": 0.0}


def _roundup(x: float) -> float:
    n = round(x * 100000)
    return n / 100000 if n % 10000 == 0 else (math.floor(n / 10000) + 1) / 10


def base_score(vector: str) -> Optional[float]:
    """CVSS v3.0/v3.1 base score, or None for anything else (v2, v4, malformed)."""
    if not isinstance(vector, str) or not vector.startswith(("CVSS:3.0/", "CVSS:3.1/")):
        return None
    m = dict(p.split(":", 1) for p in vector.split("/")[1:] if ":" in p)
    try:
        changed = {"U": False, "C": True}[m["S"]]
        iss = 1 - (1 - _CIA[m["C"]]) * (1 - _CIA[m["I"]]) * (1 - _CIA[m["A"]])
        exploit = 8.22 * _AV[m["AV"]] * _AC[m["AC"]] * (_PR_CHANGED if changed else _PR)[m["PR"]] * _UI[m["UI"]]
    except KeyError:
        return None
    impact = 7.52 * (iss - 0.029) - 3.25 * (iss - 0.02) ** 15 if changed else 6.42 * iss
    if impact <= 0:
        return 0.0
    return _roundup(min((1.08 if changed else 1.0) * (impact + exploit), 10))


def severity_from_vector(vector: str) -> Optional[str]:
    """``critical`` / ``high`` / ``moderate`` / ``low``, or None when the vector cannot be read or scores 0."""
    s = base_score(vector)
    if not s:
        return None
    return "critical" if s >= 9 else "high" if s >= 7 else "moderate" if s >= 4 else "low"
