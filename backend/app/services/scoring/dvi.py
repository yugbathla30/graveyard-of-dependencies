"""Dependency Vitality Index (DVI): a transparent 0-100 maintenance-health score.

Pure functions only. ``score`` is deterministic: the same ``PackageSignals`` (including ``now``)
always produce the identical ``HealthResult``. Missing data is ``None`` and never counts as zero.
"""
from __future__ import annotations

import math
import re
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from app.domain import (
    MODEL_VERSION,
    ComponentScore,
    HealthResult,
    PackageSignals,
)
from app.services.cadence import release_gaps, typical_gap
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
_MATURE_AGE_DAYS = 3 * 365
_FINISHED_MIN_AGE_DAYS, _FINISHED_OLD_DAYS = 2 * 365, 5 * 365
_FINISHED_MAX_RELEASES = (10, 50)  # at those two ages
_FINISHED_MAX_WAITING = (5, 30)    # open issues and pull requests, at those two ages
_LONG_AGO = 730  # days without a release
# Lowest score per component for packages that are quiet because they are old and stable, not because they died.
_MATURE_FLOORS = {"release_freshness": 50, "commit_activity": 40, "contributor_diversity": 30, "maintainer_activity": 30}
_FINISHED_FLOORS = {"release_freshness": 70, "commit_activity": 50, "contributor_diversity": 40, "maintainer_activity": 40}
MIN_AVAILABLE = 0.35
# Release dates and a vulnerability check alone cannot tell a finished package from a dead one, so a
# classification also needs at least one of these.
_REPO_EVIDENCE = ("commit_activity", "contributor_diversity", "responsiveness", "maintainer_activity")
_PENALTY = {"critical": 50, "high": 35, "moderate": 20, "low": 10, "unknown": 20}
_REPO_SCORE = {"active": 100, "archived": 0, "disabled": 0, "not_found": 20}

Result = Tuple[Optional[float], str, List[str]]  # (score, explanation, evidence)
Floors = Tuple[Mapping[str, int], str]           # (component -> lowest score, why)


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


def is_malicious(s: PackageSignals) -> bool:
    """OSV lists the resolved version as malware (``MAL-`` records)."""
    return any(i.startswith("MAL-") for v in s.vulnerabilities for i in (v.id, *v.aliases))


def open_items(s: PackageSignals) -> Optional[int]:
    """Open issues and pull requests together."""
    if s.open_issues is not None and s.open_prs is not None:
        return s.open_issues + s.open_prs
    return s.open_items


def _age_days(s: PackageSignals) -> float:
    first = s.first_release or (min(s.release_dates) if s.release_dates else None)
    return (s.now - first).total_seconds() / _DAY if first else 0.0


def is_finished(s: PackageSignals) -> bool:
    """A small library that needed few releases and has nothing visibly wrong with it.

    ``once``, ``inherits`` and ``es-errors`` are the typical case: nothing happens because nothing has to.
    The repository must have been seen and still be open. Issues and pull requests that pile up rule it out,
    because people are then asking for changes that nobody makes. The younger the package, the stricter the
    limits: many releases in a short time followed by silence is a project that stopped, not one that is done."""
    age = _age_days(s)
    if age < _FINISHED_MIN_AGE_DAYS or s.deprecated or s.repo_status != "active" or s.vulnerabilities:
        return False

    def allowed(limits: Tuple[int, int]) -> float:
        return interp(age, [(_FINISHED_MIN_AGE_DAYS, limits[0]), (_FINISHED_OLD_DAYS, limits[1])])

    if not 1 <= len(s.release_dates) <= allowed(_FINISHED_MAX_RELEASES):
        return False
    waiting = open_items(s)
    if waiting is None:  # not known: only trust a package that has stood the test of time
        return age >= _FINISHED_OLD_DAYS and (s.open_issues or 0) <= _FINISHED_MAX_WAITING[1]
    return waiting <= allowed(_FINISHED_MAX_WAITING)


def is_mature(s: PackageSignals) -> bool:
    """A long-lived package with many releases and no known serious problems."""
    if _age_days(s) < _MATURE_AGE_DAYS or len(s.release_dates) < 10:
        return False
    if s.deprecated or s.repo_status in ("archived", "disabled"):
        return False
    return not any(v.severity in ("critical", "high") for v in s.vulnerabilities)


def _idle_days(s: PackageSignals) -> Optional[int]:
    return _days(s, max(s.release_dates)) if s.release_dates else None


def _people_commits(s: PackageSignals) -> Optional[int]:
    return human_commits(s.commits_last_365d, s.commit_authors_recent, s.bot_commits_recent)


def quiet_floors(s: PackageSignals) -> Floors:
    """How low each component may go when nothing happens in a package.

    Quiet is fine for a finished library. It is not when nobody releases or commits any more while issues and
    pull requests pile up: the more of them wait, the less the age of the package excuses the silence."""
    if is_finished(s):
        # Below 1.0 the author never called it done, so it gets the lower floors.
        major = (s.latest_version or "").lstrip("v").split(".", 1)[0]
        done = major.isdigit() and int(major) >= 1
        return _FINISHED_FLOORS if done else _MATURE_FLOORS, "Treated as a finished library (few releases, hardly any open issues)"
    if not is_mature(s):
        return {}, ""
    waiting, commits = open_items(s), _people_commits(s)
    if waiting is not None and commits is not None and commits <= 2 and (_idle_days(s) or 0) >= _LONG_AGO:
        share = interp(waiting, [(30, 1), (150, 0)])
        if share < 1:
            return ({k: round(v * share) for k, v in _MATURE_FLOORS.items()},
                    f"Treated as a mature package, but {waiting} issues and pull requests are waiting while nobody works on it")
    return _MATURE_FLOORS, "Treated as a mature package (long-lived, no known serious problems)"


_TYPE_STUBS = ("definitelytyped/definitelytyped", "python/typeshed")


def _bare(name: str) -> str:
    """'python-dateutil', '@scope/thing.js' -> 'dateutil', 'thing': enough to tell whose repository it is."""
    n = re.sub(r"[-_.]", "", name.lower().rsplit("/", 1)[-1])
    n = re.sub(r"^(python|node|py)(?=...)|(?<=...)(python|js|py)$", "", n)
    return n


def left_behind(s: PackageSignals) -> Optional[int]:
    """Days since the last release of a package whose repository is busy with other things.

    ``babel-core`` lives in the very active Babel repository, but has not been released since it became
    ``@babel/core``. The activity of a repository says nothing about a package that no longer gets any of it.
    A repository named after the package gets more time: there, work without a release may just be slow."""
    repo = (s.repo_name or (s.repo_url or "").replace("https://github.com/", "")).lower()
    idle, commits = _idle_days(s), _people_commits(s)
    if not repo or idle is None or commits is None or commits < 50 or s.repo_status != "active" or len(s.release_dates) < 10:
        return None
    if repo == _TYPE_STUBS[0]:
        return None  # npm marks type stubs that are no longer needed as deprecated
    limit = 2 * _LONG_AGO if repo in _TYPE_STUBS or _bare(repo) == _bare(s.name) else _LONG_AGO
    usual = typical_gap(release_gaps(s.release_dates)) or 0
    return idle if idle >= max(limit, min(6 * usual, 3 * 365)) else None


# ------------------------------------------------------------------ helpers
def _n(n: float, word: str, plural: Optional[str] = None) -> str:
    return f"{n} {word if n == 1 else (plural or word + 's')}"


def _num(x: float) -> str:
    return f"{x:.1f}".rstrip("0").rstrip(".") if x != int(x) else str(int(x))


def _days(s: PackageSignals, d) -> int:
    return int(max((s.now - d).total_seconds(), 0) // _DAY)


def _years(days: float) -> str:
    return f"{days / 365.25:.1f} years"


def _band(score: float, good: str, mid: str, bad: str) -> str:
    return good if score >= 70 else (mid if score >= 40 else bad)


def _apply_floor(key: str, sc: float, floors: Floors, ev: List[str]) -> float:
    values, why = floors
    if not values:
        return sc
    floor, usual = values[key], _MATURE_FLOORS[key]
    if sc < floor:
        ev.append(f"{why}, so this component is floored at {floor}")
        return float(floor)
    if sc < usual:  # only when the floor was lowered
        ev.append(f"{why}, so the usual floor of {usual} does not apply")
    return sc


def _about(s: PackageSignals, field_name: str) -> str:
    return "about " if field_name in s.estimated else ""


def human_commits(total: Optional[int], authors: Optional[Mapping[str, int]], bots: Optional[int]) -> Optional[int]:
    """Commits by people: the total minus the share of automated commits seen in the author sample."""
    people = sum((authors or {}).values())
    if total is None or not bots:
        return total
    return int(total * people / (people + bots) + 0.5)


# --------------------------------------------------------------- components
def _release_freshness(s: PackageSignals, floors: Floors) -> Result:
    dates = sorted(s.release_dates)
    if not dates:
        return None, "No release dates were available, so release freshness could not be scored.", []
    days = (s.now - dates[-1]).total_seconds() / _DAY
    d = int(max(days, 0))
    if len(dates) >= 3:
        usual = typical_gap(release_gaps(dates)) or 0.0
        baseline = min(max(usual, 30.0), 365.0)
        ratio = days / baseline
        sc = interp(ratio, [(0, 100), (1.5, 100), (4, 40), (10, 10)])
        ev = [
            f"Last release {d} days ago ({ratio:.1f}× the usual {round(baseline)}-day interval)",
            f"{len(dates)} releases on record; the typical wait between releases is {round(usual)} days",
        ]
        phrase = _band(sc, "on schedule for this package", "somewhat overdue for this package", "well overdue for this package")
    else:
        sc = interp(days, [(0, 100), (180, 100), (365, 75), (730, 50), (1460, 25), (2920, 10)])
        ev = [f"Last release {d} days ago", f"Only {len(dates)} release(s) on record, so no release cadence could be measured"]
        phrase = _band(sc, "which is recent", "which is getting old", "which is a long time ago")
    sc = _apply_floor("release_freshness", sc, floors, ev)
    return sc, f"The latest release was {d} days ago, {phrase}.", ev


def _commit_activity(s: PackageSignals, floors: Floors) -> Result:
    subs: List[float] = []
    ev: List[str] = []
    if s.commits_last_365d is not None:
        total = s.commits_last_365d
        c = human_commits(total, s.commit_authors_recent, s.bot_commits_recent) or 0
        subs.append(interp(c, [(0, 0), (1, 30), (12, 70), (52, 100)]))
        least = "At least " if "commits_last_365d" in s.estimated else ""
        ev.append(f"{least}{_n(total, 'commit')} in the last 365 days")
        if c < total:
            about = "about " if s.recent_authors_sampled else ""  # the share seen in the sample, applied to the year
            ev.append(f"Not counted: {about}{_n(total - c, 'commit')} by bots")
    # A dependency bot can keep committing long after the people have left, so prefer the last human commit.
    last = s.last_human_commit or (None if s.bot_commits_recent and not s.commit_authors_recent else s.last_commit)
    if last is not None:
        by = " by a person" if s.last_commit is not None and last < s.last_commit else ""
        subs.append(interp((s.now - last).total_seconds() / _DAY, [(0, 100), (90, 100), (365, 60), (730, 25), (1460, 0)]))
        ev.append(f"Last commit{by} {_days(s, last)} days ago")
    if not subs:
        return None, "No commit data was available (repository not found or not queried), so commit activity could not be scored.", []
    sc = sum(subs) / len(subs)
    sc = _apply_floor("commit_activity", sc, floors, ev)
    return sc, "Commit activity is " + _band(sc, "steady.", "slowing.", "very low.") , ev


def _contributor_diversity(s: PackageSignals, floors: Floors) -> Result:
    R = s.commit_authors_recent
    ev: List[str] = []
    sc: Optional[float] = None
    if R:
        n = len(R)
        sc = interp(n, [(0, 0), (1, 30), (2, 55), (3, 70), (5, 90), (8, 100)])
        total, top = sum(R.values()), max(R.values())
        if s.recent_authors_sampled:
            ev.append(f"{_n(n, 'contributor')} wrote the newest {_n(total, 'commit')} (older ones in the year were not sampled)")
        else:
            ev.append(f"{_n(n, 'contributor')} made commits in the last 12 months")
        if total > 0:
            ev.append(f"Top contributor made {top} of {_n(total, 'commit')}")
            if n >= 2 and top / total > 0.9:
                sc -= 15
                ev.append("One person wrote more than 90% of recent commits, so 15 points were deducted")
        sc = min(max(sc, 0.0), 100.0)
    elif R is not None:
        # Checked before contributors_count: that total covers everyone who ever took part, so it says
        # nothing about a repository that went quiet.
        sc = 0.0
        ev.append("Only bots committed in the last 12 months" if s.bot_commits_recent
                  else "No commits were found in the last 12 months")
    elif s.contributors_count is not None:
        sc = interp(s.contributors_count, [(0, 0), (1, 25), (3, 50), (10, 80), (30, 100)])
        ev.append(f"GitHub lists {_n(s.contributors_count, 'contributor')} (recent commit authors were not available)")
    if sc is None:
        return None, "No contributor data was available, so contributor diversity could not be scored.", []
    sc = _apply_floor("contributor_diversity", sc, floors, ev)
    return sc, "Work is " + _band(sc, "shared across several contributors.", "carried by a small group.", "carried by very few people or nobody recently."), ev


_ENOUGH = 10  # issues, or pull requests, in a year that make a ratio meaningful


def _responsiveness(s: PackageSignals) -> Result:
    subs: List[Tuple[float, float]] = []  # (score, how much there was to judge: 0 to 1)
    ev: List[str] = []
    issues = None if s.closed_issues_last_365d is None or s.open_issues is None else s.closed_issues_last_365d + s.open_issues
    if s.median_issue_response_days is not None:
        d = s.median_issue_response_days
        subs.append((interp(d, [(0, 100), (2, 100), (14, 70), (60, 35), (180, 0)]), 1.0 if issues is None else min(issues / _ENOUGH, 1.0)))
        ev.append(f"Median first response to issues is {_num(d)} days")
    if issues:
        r = s.closed_issues_last_365d / issues  # type: ignore[operator]
        subs.append((interp(r, [(0, 0), (0.5, 60), (0.8, 100)]), min(issues / _ENOUGH, 1.0)))
        ev.append(f"{_about(s, 'closed_issues_last_365d').capitalize()}{s.closed_issues_last_365d} issues closed "
                  f"in the last 12 months vs {s.open_issues} open")
    prs = None if s.merged_prs_last_365d is None or s.open_prs is None else s.merged_prs_last_365d + s.open_prs
    if prs:
        r = s.merged_prs_last_365d / prs  # type: ignore[operator]
        subs.append((interp(r, [(0, 0), (0.5, 60), (0.8, 100)]), min(prs / _ENOUGH, 1.0)))
        ev.append(f"{_about(s, 'merged_prs_last_365d').capitalize()}{s.merged_prs_last_365d} pull requests merged "
                  f"in the last 12 months vs {s.open_prs} open")
    if not subs:
        return None, "No issue or pull request data was available, so responsiveness could not be scored.", []
    if (issues is not None or prs is not None) and (issues or 0) + (prs or 0) < _ENOUGH:
        return None, "There were too few issues and pull requests to judge how maintainers respond.", ev
    sc = sum(v * w for v, w in subs) / sum(w for _, w in subs)
    return sc, "Maintainers " + _band(sc, "respond to issues and pull requests promptly.", "respond to issues and pull requests slowly.", "rarely respond to issues and pull requests."), ev


def _maintainer_activity(s: PackageSignals, floors: Floors) -> Result:
    R, P = s.commit_authors_recent, s.commit_authors_prior
    if R is None and P is None:
        return None, "No commit author data was available, so maintainer continuity could not be scored.", []
    ev: List[str] = []
    rset = set(R or {})
    if P:
        # Weighted by commits: most projects have many one-off contributors who are not expected back,
        # and losing them says nothing. Losing whoever wrote most of the code does.
        pset = set(P)
        kept = len(pset & rset)
        retention = sum(n for a, n in P.items() if a in rset) / sum(P.values())
        sc = interp(retention, [(0, 10), (0.5, 60), (1, 100)])
        new = len(rset - pset)
        ev.append(f"People who wrote {round(retention * 100)}% of the prior 12 months' commits are still committing "
                  f"({kept} of {_n(len(pset), 'contributor')})")
        if retention < 1 and new >= 1:
            sc = min(sc + 10, 100.0)
            ev.append(f"{_n(new, 'new contributor')} appeared (+10)")
        if s.recent_authors_sampled:
            floor = interp(len(rset), [(1, 60), (3, 100)]) if rset else 0.0
            if floor > sc:  # anyone missing from the sample may simply have committed earlier in the year
                sc = floor
                ev.append(f"Too many commits to read them all; {_n(len(rset), 'person', 'people')} wrote the newest "
                          f"{sum((R or {}).values())}, so the project clearly has active maintainers")
        what = _band(sc, "continuity is good.", "continuity is partial.", "most earlier contributors are no longer committing.")
    elif R:
        commits = sum(R.values())  # a stray fix or two does not make someone a maintainer
        sc = interp(len(rset), [(1, 60), (3, 100)]) * interp(commits, [(1, 0.3), (12, 1)])
        ev.append(f"{_n(len(rset), 'contributor')} made {_n(commits, 'commit')} in the last 12 months; no earlier-period data to compare")
        what = "recent activity exists but continuity cannot be compared."
    else:
        sc = 5.0
        ev.append("No contributors committed in the last 12 months and none are recorded for the 12 months before")
        what = "no commit authors were seen in either period."
    sc = _apply_floor("maintainer_activity", sc, floors, ev)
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
    floors = quiet_floors(s)
    results = {
        "release_freshness": _release_freshness(s, floors),
        "commit_activity": _commit_activity(s, floors),
        "contributor_diversity": _contributor_diversity(s, floors),
        "responsiveness": _responsiveness(s),
        "maintainer_activity": _maintainer_activity(s, floors),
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
    worst = {v.severity for v in s.vulnerabilities}
    if is_malicious(s):
        caps.append("Score limited to at most 5 because OSV reports this version as malicious.")
        dvi = min(dvi, 5)
    elif "critical" in worst and dvi > 59:
        caps.append("Score limited to at most 59 because a critical vulnerability affects this version.")
        dvi = 59
    elif "high" in worst and dvi > 79:
        caps.append("Score limited to at most 79 because a high-severity vulnerability affects this version.")
        dvi = 79

    idle = _idle_days(s) or 0
    behind = left_behind(s)
    gone = s.repo_status == "not_found" and idle >= _LONG_AGO
    if behind and dvi > 49:
        caps.append(f"Score limited to at most 49 because the repository is active, but this package has had no release from it for {_years(behind)}. "
                    "It may have been replaced.")
        dvi = 49
    if gone and dvi > 49:
        caps.append(f"Score limited to at most 49 because the source repository no longer exists and the last release is {_years(idle)} old.")
        dvi = 49

    confidence = min(max(int(available * 100 + 0.5), 0), 100)
    label = "high" if confidence >= 75 else ("medium" if confidence >= 45 else "low")
    forced = s.deprecated or s.repo_status in ("archived", "disabled") or is_malicious(s) or gone
    wanted = [k for k in _REPO_EVIDENCE if w[k] > 0]
    repo_evidence = not wanted or any(results[k][0] is not None for k in wanted)
    if (available < MIN_AVAILABLE - 1e-9 or not repo_evidence) and not forced:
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
