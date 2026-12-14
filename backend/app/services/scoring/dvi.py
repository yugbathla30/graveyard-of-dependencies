"""Dependency Vitality Index (DVI): a transparent 0-100 maintenance-health score.

Pure functions only. ``score`` is deterministic: the same ``PackageSignals`` (including ``now``)
always produce the identical ``HealthResult``. Missing data is ``None`` and never counts as zero.
"""
from __future__ import annotations

import math
import statistics
from datetime import timedelta
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from app.domain import (
    MODEL_VERSION,
    ComponentScore,
    HealthResult,
    PackageSignals,
)
from app.services.detection.deterioration import detect

DEFAULT_WEIGHTS: Dict[str, float] = {
    "release_freshness": 0.20,
    "commit_activity": 0.15,
    "contributor_diversity": 0.15,
    "responsiveness": 0.15,
    "maintainer_activity": 0.15,
    "security": 0.15,
    "repository_status": 0.05,
}

_DAY = 86400.0
_MATURE_AGE = timedelta(days=3 * 365)
_PENALTY = {"critical": 50, "high": 35, "moderate": 20, "low": 10, "unknown": 20}
_REPO_SCORE = {"active": 100, "archived": 0, "disabled": 0, "not_found": 20}

Result = Tuple[Optional[float], str, List[str]]  # (score, explanation, evidence)


def interp(x: float, points: Sequence[Tuple[float, float]]) -> float:
    """Piecewise-linear interpolation, clamped to the first/last y value."""
    pts = sorted(points)
    if not pts:
        raise ValueError("interp needs at least one point")
    if x <= pts[0][0]:
        return float(pts[0][1])
    if x >= pts[-1][0]:
        return float(pts[-1][1])
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x0 <= x <= x1:
            return float(y0 + (y1 - y0) * (x - x0) / (x1 - x0))
    return float(pts[-1][1])  # pragma: no cover


def classify(dvi: int) -> str:
    if dvi >= 80:
        return "healthy"
    if dvi >= 60:
        return "stable"
    if dvi >= 40:
        return "at_risk"
    if dvi >= 20:
        return "critical"
    return "dormant"


def is_mature(s: PackageSignals) -> bool:
    """A long-lived, steadily released package with no known serious problems (may be 'finished', not dead)."""
    first = s.first_release or (min(s.release_dates) if s.release_dates else None)
    if first is None or first > s.now - _MATURE_AGE:
        return False
    if len(s.release_dates) < 10 or s.deprecated or s.repo_status in ("archived", "disabled"):
        return False
    return not any(v.severity in ("critical", "high") for v in s.vulnerabilities)


# ------------------------------------------------------------------ helpers
def _n(n: float, word: str, plural: Optional[str] = None) -> str:
    return f"{n} {word if n == 1 else (plural or word + 's')}"


def _num(x: float) -> str:
    return f"{x:.1f}".rstrip("0").rstrip(".") if x != int(x) else str(int(x))


def _days(s: PackageSignals, d) -> int:
    return int(max((s.now - d).total_seconds(), 0) // _DAY)


def _band(score: float, good: str, mid: str, bad: str) -> str:
    return good if score >= 70 else (mid if score >= 40 else bad)


def _mature_note(floor: int) -> str:
    return f"Treated as a mature package (10+ releases over 3+ years, no known serious problems), so this component is floored at {floor}"


# --------------------------------------------------------------- components
def _release_freshness(s: PackageSignals, mature: bool) -> Result:
    dates = sorted(s.release_dates)
    if not dates:
        return None, "No release dates were available, so release freshness could not be scored.", []
    days = (s.now - dates[-1]).total_seconds() / _DAY
    d = int(max(days, 0))
    if len(dates) >= 3:
        gaps = [(b - a).total_seconds() / _DAY for a, b in zip(dates, dates[1:])]
        median = statistics.median(gaps)
        baseline = min(max(median, 30.0), 365.0)
        ratio = days / baseline
        sc = interp(ratio, [(0, 100), (1.5, 100), (4, 40), (10, 10)])
        ev = [
            f"Last release {d} days ago ({ratio:.1f}× the usual {round(baseline)}-day interval)",
            f"{len(dates)} releases on record; median gap between releases is {round(median)} days",
        ]
        phrase = _band(sc, "on schedule for this package", "somewhat overdue for this package", "well overdue for this package")
    else:
        sc = interp(days, [(0, 100), (180, 100), (365, 75), (730, 50), (1460, 25), (2920, 10)])
        ev = [f"Last release {d} days ago", f"Only {len(dates)} release(s) on record, so no release cadence could be measured"]
        phrase = _band(sc, "which is recent", "which is getting old", "which is a long time ago")
    if mature and sc < 50:
        sc = 50.0
        ev.append(_mature_note(50))
    return sc, f"The latest release was {d} days ago, {phrase}.", ev


def _commit_activity(s: PackageSignals, mature: bool) -> Result:
    subs: List[float] = []
    ev: List[str] = []
    if s.commits_last_365d is not None:
        c = s.commits_last_365d
        subs.append(interp(c, [(0, 0), (1, 30), (12, 70), (52, 100)]))
        ev.append(f"{_n(c, 'commit')} in the last 365 days")
    if s.last_commit is not None:
        d = _days(s, s.last_commit)
        subs.append(interp((s.now - s.last_commit).total_seconds() / _DAY, [(0, 100), (90, 100), (365, 60), (730, 25), (1460, 0)]))
        ev.append(f"Last commit {d} days ago")
    if not subs:
        return None, "No commit data was available (repository not found or not queried), so commit activity could not be scored.", []
    sc = sum(subs) / len(subs)
    if mature and sc < 40:
        sc = 40.0
        ev.append(_mature_note(40))
    return sc, "Commit activity is " + _band(sc, "steady.", "slowing.", "very low.") , ev


def _contributor_diversity(s: PackageSignals, mature: bool) -> Result:
    R = s.commit_authors_recent
    ev: List[str] = []
    sc: Optional[float] = None
    if R:
        n = len(R)
        sc = interp(n, [(0, 0), (1, 30), (2, 55), (3, 70), (5, 90), (8, 100)])
        total, top = sum(R.values()), max(R.values())
        ev.append(f"{_n(n, 'contributor')} made commits in the last 12 months")
        if total > 0:
            ev.append(f"Top contributor made {top} of {_n(total, 'commit')}")
            if n >= 2 and top / total > 0.9:
                sc -= 15
                ev.append("One person wrote more than 90% of recent commits, so 15 points were deducted")
        sc = min(max(sc, 0.0), 100.0)
    elif s.contributors_count is not None:
        sc = interp(s.contributors_count, [(0, 0), (1, 25), (3, 50), (10, 80), (30, 100)])
        ev.append(f"GitHub lists {_n(s.contributors_count, 'contributor')} (recent commit authors were not available)")
    elif R == {}:
        sc = 0.0
        ev.append("No commits were found in the last 12 months")
    if sc is None:
        return None, "No contributor data was available, so contributor diversity could not be scored.", []
    if mature and sc < 30:
        sc = 30.0
        ev.append(_mature_note(30))
    return sc, "Work is " + _band(sc, "shared across several contributors.", "carried by a small group.", "carried by very few people or nobody recently."), ev


def _responsiveness(s: PackageSignals) -> Result:
    subs: List[float] = []
    ev: List[str] = []
    if s.median_issue_response_days is not None:
        d = s.median_issue_response_days
        subs.append(interp(d, [(0, 100), (2, 100), (14, 70), (60, 35), (180, 0)]))
        ev.append(f"Median first response to issues is {_num(d)} days")
    if s.closed_issues_last_365d is not None and s.open_issues is not None:
        tot = s.closed_issues_last_365d + s.open_issues
        if tot > 0:
            r = s.closed_issues_last_365d / tot
            subs.append(interp(r, [(0, 0), (0.5, 60), (0.8, 100)]))
            ev.append(f"{s.closed_issues_last_365d} issues closed in the last 12 months vs {s.open_issues} open")
    if s.merged_prs_last_365d is not None and s.open_prs is not None:
        tot = s.merged_prs_last_365d + s.open_prs
        if tot > 0:
            r = s.merged_prs_last_365d / tot
            subs.append(interp(r, [(0, 0), (0.5, 60), (0.8, 100)]))
            ev.append(f"{s.merged_prs_last_365d} pull requests merged in the last 12 months vs {s.open_prs} open")
    if not subs:
        return None, "No issue or pull request data was available, so responsiveness could not be scored.", []
    sc = sum(subs) / len(subs)
    return sc, "Maintainers " + _band(sc, "respond to issues and pull requests promptly.", "respond to issues and pull requests slowly.", "rarely respond to issues and pull requests."), ev


def _maintainer_activity(s: PackageSignals, mature: bool) -> Result:
    R, P = s.commit_authors_recent, s.commit_authors_prior
    if R is None and P is None:
        return None, "No commit author data was available, so maintainer continuity could not be scored.", []
    ev: List[str] = []
    rset = set(R or {})
    if P:
        pset = set(P)
        kept = len(pset & rset)
        retention = kept / len(pset)
        sc = interp(retention, [(0, 10), (0.5, 60), (1, 100)])
        new = len(rset - pset)
        ev.append(f"{kept} of {len(pset)} contributors from the prior 12 months still committed in the last 12 months")
        if retention < 1 and new >= 1:
            sc = min(sc + 10, 100.0)
            ev.append(f"{_n(new, 'new contributor')} appeared (+10)")
        what = _band(sc, "continuity is good.", "continuity is partial.", "most earlier contributors are no longer committing.")
    elif R:
        sc = interp(len(rset), [(1, 60), (3, 100)])
        ev.append(f"{_n(len(rset), 'contributor')} committed in the last 12 months; no earlier-period data to compare")
        what = "recent activity exists but continuity cannot be compared."
    else:
        sc = 5.0
        ev.append("No contributors committed in the last 12 months and none are recorded for the 12 months before")
        what = "no commit authors were seen in either period."
    if mature and sc < 30:
        sc = 30.0
        ev.append(_mature_note(30))
    return sc, "Maintainer continuity: " + what, ev


def _security(s: PackageSignals) -> Result:
    if not s.vulns_checked:
        return None, "Vulnerabilities were not checked, so the security component could not be scored.", []
    if not s.vulnerabilities:
        return 100.0, "No known vulnerabilities affect the resolved version.", ["0 vulnerabilities found in the OSV database for this version"]
    total = 0
    ev: List[str] = []
    for v in sorted(s.vulnerabilities, key=lambda v: (-_PENALTY.get(v.severity, 20), v.id)):
        pen = _PENALTY.get(v.severity, _PENALTY["unknown"])
        sev = v.severity if v.severity in _PENALTY else "unknown"
        if v.fixed_in is None:
            pen += 10
            ev.append(f"{v.id} ({sev}, no fix known)")
        else:
            ev.append(f"{v.id} ({sev}, fixed in {v.fixed_in})")
        total += pen
    sc = float(max(0, 100 - total))
    ev.append(f"Total deduction: {total} points")
    return sc, f"{_n(len(s.vulnerabilities), 'known vulnerability', 'known vulnerabilities')} {'affects' if len(s.vulnerabilities) == 1 else 'affect'} the resolved version.", ev


def _repository_status(s: PackageSignals) -> Result:
    st = s.repo_status
    if st not in _REPO_SCORE:
        return None, "The repository status is unknown (no source repository was found or queried).", []
    ev = [f"Repository status: {st.replace('_', ' ')}"]
    if s.stars is not None:
        ev.append(f"{s.stars:,} stars")
    text = {
        "active": "The source repository is active and not archived.",
        "archived": "The source repository is archived, so it is read-only and no longer accepts changes.",
        "disabled": "The source repository has been disabled on GitHub.",
        "not_found": "The source repository could not be found; it may have been renamed, made private or deleted.",
    }[st]
    return float(_REPO_SCORE[st]), text, ev


# -------------------------------------------------------------------- score
def _validate_weights(weights: Optional[Mapping[str, float]]) -> Dict[str, float]:
    if weights is None:
        w = dict(DEFAULT_WEIGHTS)
    else:
        w = {k: 0.0 for k in DEFAULT_WEIGHTS}
        for k, v in weights.items():
            if k not in DEFAULT_WEIGHTS:
                raise ValueError(f"unknown weight key: {k!r}")
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                raise ValueError(f"weight for {k!r} must be a finite number")
            if v < 0:
                raise ValueError(f"weight for {k!r} must not be negative")
            w[k] = float(v)
    total = sum(w.values())
    if total <= 0:
        raise ValueError("weights must sum to more than zero")
    return {k: v / total for k, v in w.items()}


def score(s: PackageSignals, weights: Optional[Mapping[str, float]] = None) -> HealthResult:
    w = _validate_weights(weights)
    mature = is_mature(s)
    results = {
        "release_freshness": _release_freshness(s, mature),
        "commit_activity": _commit_activity(s, mature),
        "contributor_diversity": _contributor_diversity(s, mature),
        "responsiveness": _responsiveness(s),
        "maintainer_activity": _maintainer_activity(s, mature),
        "security": _security(s),
        "repository_status": _repository_status(s),
    }
    components = [ComponentScore(k, w[k], results[k][0], results[k][1], results[k][2]) for k in DEFAULT_WEIGHTS]

    available = sum(c.weight for c in components if c.score is not None)
    if available > 0:
        raw = sum(c.weight * c.score for c in components if c.score is not None) / available
    else:
        raw = 0.0

    caps: List[str] = []
    dvi = int(min(max(raw, 0.0), 100.0) + 0.5)
    if s.deprecated:
        msg = f" ({s.deprecation_message.strip()})" if s.deprecation_message and s.deprecation_message.strip() else ""
        caps.append(f"Score limited to at most 15 because the package is marked deprecated{msg}.")
        dvi = min(dvi, 15)
    if s.repo_status in ("archived", "disabled"):
        caps.append(f"Score limited to at most 25 because the source repository is {s.repo_status}.")
        dvi = min(dvi, 25)

    confidence = min(max(int(available * 100 + 0.5), 0), 100)
    label = "high" if confidence >= 75 else ("medium" if confidence >= 45 else "low")
    forced = s.deprecated or s.repo_status in ("archived", "disabled")
    if available < 0.35 - 1e-9 and not forced:
        classification = "insufficient_data"
    else:
        classification = classify(dvi)

    return HealthResult(
        dvi=dvi,
        classification=classification,
        confidence=confidence,
        confidence_label=label,
        components=components,
        caps=caps,
        deterioration=detect(s),
        model_version=MODEL_VERSION,
    )
