"""Alternative-package ranking: curated replacements plus description similarity and health.

Never claims API compatibility: evidence only states curated status, text similarity, DVI and
shared keywords.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Tuple

from app.domain import CandidateInfo, RankedAlternative
from app.services.normalize import normalize_name

_STOPWORDS = frozenset(
    "the a an and for with to of in on is are it as by or at from this that be your you "
    "js node python library package module simple small fast lightweight".split()
)
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_CURATED_PATH = Path(__file__).with_name("curated.json")


def tokenize(text: str) -> List[str]:
    return [t for t in _TOKEN_RE.findall((text or "").lower()) if len(t) >= 2 and t not in _STOPWORDS]


def _tf(c: CandidateInfo) -> Counter:
    return Counter(tokenize(c.description) + tokenize(" ".join(c.keywords or [])))


def similarity(a: CandidateInfo, b: CandidateInfo) -> float:
    """Cosine similarity of term-frequency vectors over description + keywords (names are not used)."""
    ta, tb = _tf(a), _tf(b)
    if not ta or not tb:
        return 0.0
    dot = sum(n * tb[t] for t, n in ta.items() if t in tb)
    na = math.sqrt(sum(n * n for n in ta.values()))
    nb = math.sqrt(sum(n * n for n in tb.values()))
    return min(dot / (na * nb), 1.0) if dot else 0.0


@lru_cache(maxsize=1)
def _load() -> Dict[str, Dict[str, list]]:
    with _CURATED_PATH.open(encoding="utf-8") as f:
        return json.load(f)


def curated_for(ecosystem: str, normalized_name: str) -> List[dict]:
    """Curated replacements ``[{"name": str | None, "note": str}]`` (name None = built-in/no package needed)."""
    entries = _load().get(ecosystem, {}).get(normalized_name, [])
    return [dict(e) for e in entries]


def _key(c: CandidateInfo) -> str:
    try:
        return normalize_name(c.ecosystem, c.name)
    except ValueError:
        return (c.name or "").strip().lower()


def _shared_keywords(target: CandidateInfo, cand: CandidateInfo) -> List[str]:
    theirs = {k.strip().lower() for k in cand.keywords or []}
    out: List[str] = []
    for k in target.keywords or []:
        k = k.strip().lower()
        if k and k in theirs and k not in out:
            out.append(k)
    return out


NON_CURATED_MIN_SIMILARITY = 0.35
NON_CURATED_MIN_CONFIDENCE = 45


def _shared_terms(a: CandidateInfo, b: CandidateInfo) -> set:
    ta = set(tokenize(" ".join([a.description or ""] + list(a.keywords or []))))
    tb = set(tokenize(" ".join([b.description or ""] + list(b.keywords or []))))
    return ta & tb


def rank_candidates(target: CandidateInfo, candidates: List[CandidateInfo], limit: int = 5) -> List[RankedAlternative]:
    if limit <= 0:
        return []
    tkey = _key(target)
    scored: List[Tuple[float, str, RankedAlternative]] = []
    for c in candidates:
        if c.ecosystem != target.ecosystem or _key(c) == tkey or c.deprecated:
            continue
        if c.dvi is not None and c.dvi < 60:
            continue
        if target.dvi is not None and c.dvi is not None and c.dvi <= target.dvi:
            continue
        sim = similarity(target, c)
        if not c.curated:
            # Discovered (non-curated) candidates must clear a stricter bar, because short
            # descriptions make cosine noisy ("HTTP status utility" vs "HTTP request client"):
            # real topical overlap (>= 2 shared terms), and health we can actually vouch for.
            if sim < NON_CURATED_MIN_SIMILARITY or len(_shared_terms(target, c)) < 2:
                continue
            if c.confidence is not None and c.confidence < NON_CURATED_MIN_CONFIDENCE:
                continue
        rank = 0.5 * sim + 0.3 * (c.dvi / 100 if c.dvi is not None else 0.5) + (0.2 if c.curated else 0.0)
        ev: List[str] = []
        if c.curated:
            ev.append(f"Curated replacement: {c.curated_note}" if c.curated_note else "Curated replacement")
        if sim > 0:
            ev.append(f"Description similarity {sim:.2f}")
        if c.dvi is not None:
            ev.append(f"DVI {c.dvi} vs {target.dvi}" if target.dvi is not None else f"DVI {c.dvi}")
        shared = _shared_keywords(target, c)
        if shared:
            ev.append("Shared keywords: " + ", ".join(shared))
        scored.append(
            (rank, c.name, RankedAlternative(c.name, c.ecosystem, sim, rank, c.dvi, c.curated, ev, c.curated_note))
        )
    scored.sort(key=lambda t: (-t[0], t[1]))
    out: List[RankedAlternative] = []
    seen = set()
    for _, _, alt in scored:
        k = _key(CandidateInfo(alt.name, alt.ecosystem))
        if k in seen:
            continue
        seen.add(k)
        out.append(alt)
        if len(out) >= limit:
            break
    return out
