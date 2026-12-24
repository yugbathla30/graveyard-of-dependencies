"""How often does this package normally release?"""
from __future__ import annotations

from datetime import datetime
from typing import List, Optional, Sequence

_DAY = 86400.0


def release_gaps(dates: Sequence[datetime]) -> List[float]:
    """Days between consecutive releases, oldest first."""
    ds = sorted(dates)
    return [(b - a).total_seconds() / _DAY for a, b in zip(ds, ds[1:])]


def typical_gap(gaps: Sequence[float]) -> Optional[float]:
    """Time-weighted median gap: half of the covered time was spent inside gaps at least this long.

    A plain median is misleading here. Releases come in bursts (a minor release, then three patches in a
    week), so most *gaps* are tiny even when most *time* passes between bursts. Requests has a plain median
    of 9 days, yet it normally goes months without a release. Weighting each gap by its own length gives
    the wait an observer would normally see."""
    ordered = sorted(g for g in gaps if g > 0)
    if not ordered:
        return None
    half, seen = sum(ordered) / 2, 0.0
    for g in ordered:
        seen += g
        if seen >= half:
            return g
    return ordered[-1]  # pragma: no cover - float rounding only
