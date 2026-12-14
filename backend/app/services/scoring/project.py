"""Project-level overall DVI: one definition used by the API, the pipeline and the CLI."""
from __future__ import annotations

from typing import Iterable, Optional, Tuple

# (dvi, classification, confidence, explicit_end) — explicit_end = deprecated / archived / disabled
Item = Tuple[Optional[int], Optional[str], Optional[int], bool]


def overall_dvi(items: Iterable[Item]) -> Optional[int]:
    """Confidence-weighted mean DVI over direct dependencies.

    Every scored dependency counts, weighted by its confidence (floor 0.1), so thin evidence
    cannot dominate. A dormant/critical package whose low score rests on explicit evidence
    (deprecated, archived, disabled) gets at least weight 0.5 even when other data is missing.
    Returns None when nothing is scored."""
    num = den = 0.0
    for dvi, cls, conf, explicit_end in items:
        if dvi is None:
            continue
        w = max((conf or 0) / 100.0, 0.1)
        if explicit_end and cls in ("dormant", "critical"):
            w = max(w, 0.5)
        num += w * dvi
        den += w
    return int(num / den + 0.5) if den else None
