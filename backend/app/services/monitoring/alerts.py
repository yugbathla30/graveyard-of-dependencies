"""Snapshot diffing for monitoring: turn two health snapshots into human-readable alerts."""
from __future__ import annotations

from typing import Dict, List

from app.domain import Alert, SnapshotSummary

_RANK = {"healthy": 0, "stable": 1, "at_risk": 2, "critical": 3, "dormant": 4}
_LABEL = {
    "healthy": "Healthy",
    "stable": "Stable",
    "at_risk": "At Risk",
    "critical": "Critical",
    "dormant": "Dormant",
    "insufficient_data": "Insufficient data",
}


def _display(key: str) -> str:
    return key.split(":", 1)[1] if ":" in key else key


def diff_snapshots(prev: Dict[str, SnapshotSummary], curr: Dict[str, SnapshotSummary], *,
                   same_model: bool = True) -> List[Alert]:
    """Alerts for packages present in both snapshots, sorted by (package, kind).

    With ``same_model=False`` the snapshots come from different scoring models. Scores and deterioration
    levels are then not comparable, so only observed facts (deprecated, archived, vulnerabilities) alert."""
    alerts: List[Alert] = []
    for key in sorted(set(prev) & set(curr)):
        p, c = prev[key], curr[key]
        name = f"`{_display(key)}`"
        if same_model and p.classification in _RANK and c.classification in _RANK and _RANK[c.classification] > _RANK[p.classification]:
            alerts.append(
                Alert(
                    "classification_drop",
                    key,
                    f"{name} moved from {_LABEL[p.classification]} to {_LABEL[c.classification]} (DVI {p.dvi} → {c.dvi})",
                )
            )
        if c.deprecated and not p.deprecated:
            alerts.append(Alert("deprecated", key, f"{name} is now marked deprecated by its registry"))
        if c.archived and not p.archived:
            alerts.append(Alert("archived", key, f"{name} source repository is now archived"))
        new_ids = sorted(set(c.vuln_ids) - set(p.vuln_ids))
        if new_ids:
            noun = "vulnerability" if len(new_ids) == 1 else "vulnerabilities"
            alerts.append(Alert("new_vulnerability", key, f"{name} has {len(new_ids)} new {noun}: {', '.join(new_ids)}"))
        if same_model and c.deterioration_level == "high" and p.deterioration_level != "high":
            alerts.append(Alert("deterioration", key, f"{name} now shows high deterioration signals (was {p.deterioration_level})"))
    alerts.sort(key=lambda a: (a.package, a.kind))
    return alerts
