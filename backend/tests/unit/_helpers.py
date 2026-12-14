"""Shared test helpers (not collected as tests)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import List

from app.domain import PackageSignals

NOW = datetime(2026, 6, 1, tzinfo=timezone.utc)


def days_ago(d: float) -> datetime:
    return NOW - timedelta(days=d)


def sig(**kw) -> PackageSignals:
    base = dict(ecosystem="npm", name="pkg", now=NOW)
    base.update(kw)
    return PackageSignals(**base)


def releases(intervals: List[float], gap: float) -> List[datetime]:
    """Release dates whose consecutive spacing is `intervals` (oldest -> newest);
    the newest release happened `gap` days before NOW."""
    last = days_ago(gap)
    out = [last]
    cur = last
    for iv in reversed(intervals):
        cur = cur - timedelta(days=iv)
        out.append(cur)
    return sorted(out)


def regular(n: int, every: float, gap: float) -> List[datetime]:
    """n releases `every` days apart, newest `gap` days ago."""
    return releases([every] * (n - 1), gap)
