"""Rule-based deterioration signals.

Reports observed facts only (counts, gaps, dates). It never predicts abandonment and never
speculates about individual people.

Level reading (design choice): the total is the sum of finding severities *plus* the
severities of abandonment evidence (deprecated / archived / disabled / repo unavailable), so a
deprecated package never reads as "none".
"""
from __future__ import annotations

import statistics
from typing import Dict, List, Optional

from app.domain import DeteriorationResult, Finding, PackageSignals

_DAY = 86400.0
_EPS = 1e-9


def _plural(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


def _release_drought(s: PackageSignals) -> Optional[Finding]:
    dates = sorted(s.release_dates)
    if len(dates) < 5:
        return None
    intervals = [(b - a).total_seconds() / _DAY for a, b in zip(dates, dates[1:])]
    baseline = max(statistics.median(intervals[:-2]), 14.0)
    gap = (s.now - dates[-1]).total_seconds() / _DAY
    recent = max(sum(intervals[-2:]) / 2, gap)
    if gap > 6 * baseline and gap > 365:
        sev = 3
    elif recent > 3 * baseline and gap > 180:
        sev = 2
    else:
        return None
    return Finding(
        "release_drought",
        sev,
        f"The last release was {int(gap)} days ago; earlier releases came about every {round(baseline)} days.",
    )


def _commit_decline(s: PackageSignals) -> Optional[Finding]:
    prev, cur = s.commits_prev_365d, s.commits_last_365d
    if prev is None or cur is None or prev < 10:
        return None
    if cur == 0:
        sev = 3
    elif cur < 0.3 * prev - _EPS:
        sev = 2
    else:
        return None
    return Finding("commit_decline", sev, f"Commits fell from {prev} in the earlier 12 months to {cur} in the last 12 months.")


def _maintainer_disappearance(s: PackageSignals) -> Optional[Finding]:
    prior = s.commit_authors_prior or {}
    core = [a for a, n in prior.items() if n >= 5]
    if not core:
        return None
    recent = s.commit_authors_recent or {}
    absent = sum(1 for a in core if recent.get(a, 0) <= 0)
    if absent / len(core) < 0.5 - _EPS:
        return None
    return Finding(
        "maintainer_disappearance",
        2,
        f"{absent} of {len(core)} previously core contributors have no commits in the last 12 months",
    )


def _share(counts: Optional[Dict[str, int]]):
    if not counts:
        return 0, 0.0
    total = sum(counts.values())
    return total, (max(counts.values()) / total if total > 0 else 0.0)


def _contributor_concentration(s: PackageSignals) -> Optional[Finding]:
    total, share = _share(s.commit_authors_recent)
    if total < 10 or share < 0.9 - _EPS:
        return None
    sev = 1
    ptotal, pshare = _share(s.commit_authors_prior)
    note = ""
    if ptotal >= 10 and share - pshare >= 0.2 - _EPS:
        sev = 2
        note = f"; in the earlier 12 months the top contributor wrote {round(pshare * ptotal)} of {ptotal}"
    top = max(s.commit_authors_recent.values())  # type: ignore[union-attr]
    return Finding(
        "contributor_concentration",
        sev,
        f"One contributor wrote {top} of the last {total} sampled commits{note}.",
    )


def _community_backlog(s: PackageSignals) -> Optional[Finding]:
    op, merged = s.open_prs, s.merged_prs_last_365d
    if op is None or merged is None or op < 10 or merged >= 0.2 * op - _EPS:
        return None
    return Finding("community_backlog", 1, f"{op} pull requests are open while only {merged} were merged in the last 12 months.")


def _slow_response(s: PackageSignals) -> Optional[Finding]:
    d = s.median_issue_response_days
    if d is None or d <= 60:
        return None
    return Finding("slow_response", 1, f"The median first response to an issue takes {round(d)} days (threshold: 60 days).")


def _abandonment(s: PackageSignals) -> List[Finding]:
    out: List[Finding] = []
    if s.deprecated:
        msg = (s.deprecation_message or "").strip()
        out.append(Finding("deprecated", 3, "The package is marked deprecated by its registry" + (f": {msg}" if msg else ".")))
    if s.repo_status == "archived":
        out.append(Finding("archived", 3, "The source repository is archived and read-only."))
    elif s.repo_status == "disabled":
        out.append(Finding("disabled", 3, "The source repository has been disabled on GitHub."))
    elif s.repo_status == "not_found":
        out.append(Finding("repo_unavailable", 1, "The source repository could not be found; it may have been renamed, made private or deleted."))
    return out


def detect(s: PackageSignals) -> DeteriorationResult:
    findings = [
        f
        for f in (
            _release_drought(s),
            _commit_decline(s),
            _maintainer_disappearance(s),
            _contributor_concentration(s),
            _community_backlog(s),
            _slow_response(s),
        )
        if f is not None
    ]
    evidence = _abandonment(s)
    if not s.release_dates and s.commits_last_365d is None and s.last_commit is None:
        level = "unknown"
    else:
        total = sum(f.severity for f in findings) + sum(f.severity for f in evidence)
        level = "none" if total == 0 else ("low" if total <= 2 else ("moderate" if total <= 4 else "high"))
    return DeteriorationResult(level=level, findings=findings, abandonment_evidence=evidence)
