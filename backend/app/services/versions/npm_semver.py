"""node-semver compatible version parsing and range matching (pure, no deps).

Supported range grammar: ``""``/``*``/``x``, exact, ``= > >= < <=``, ``^``, ``~``/``~>``,
x-ranges (``1.x``, ``1.2.*``, ``1``), hyphen ranges (with partials), space-AND, ``||``-OR.
Unparseable ranges never match (``satisfies`` -> False, ``max_satisfying`` -> None).
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Iterable, List, Optional, Tuple

NpmVer = Tuple[int, int, int, tuple]  # (major, minor, patch, prerelease identifiers)

_NUM = r"(?:0|[1-9][0-9]*)"
_IDENT = r"[0-9A-Za-z-]+"
_PRE = rf"{_IDENT}(?:\.{_IDENT})*"
_VERSION_RE = re.compile(rf"^=?v?({_NUM})\.({_NUM})\.({_NUM})(?:-({_PRE}))?(?:\+({_PRE}))?$")
_PARTIAL_RE = re.compile(
    rf"^v?({_NUM}|[xX*])(?:\.({_NUM}|[xX*])(?:\.({_NUM}|[xX*])(?:-({_PRE}))?(?:\+{_PRE})?)?)?$"
)
_OP_SPACE_RE = re.compile(r"(<=|>=|~>|<|>|=|~|\^)\s+")
_HYPHEN_RE = re.compile(r"^(\S+)\s+-\s+(\S+)$")
_COMPARATOR_RE = re.compile(r"^(<=|>=|~>|<|>|=|~|\^)?(.*)$")


def _pre(text: Optional[str]) -> Optional[tuple]:
    """Parse prerelease identifiers; None when invalid (numeric ids may not have leading zeros)."""
    if not text:
        return ()
    out = []
    for part in text.split("."):
        if part.isdigit():
            if len(part) > 1 and part[0] == "0":
                return None
            out.append(int(part))
        else:
            out.append(part)
    return tuple(out)


def parse_version(s) -> Optional[NpmVer]:
    """``(major, minor, patch, prerelease_tuple)`` or None. Build metadata is ignored."""
    if not isinstance(s, str):
        return None
    m = _VERSION_RE.match(s.strip())
    if not m:
        return None
    pre = _pre(m.group(4))
    if pre is None:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), pre)


def _key(v: NpmVer):
    ident = tuple((0, x) if isinstance(x, int) else (1, x) for x in v[3])
    return (v[0], v[1], v[2], 0 if v[3] else 1, ident)


def compare_versions(a: str, b: str) -> Optional[int]:
    """-1/0/1 by semver precedence, None if either is not a valid version."""
    va, vb = parse_version(a), parse_version(b)
    if va is None or vb is None:
        return None
    ka, kb = _key(va), _key(vb)
    return (ka > kb) - (ka < kb)


# ------------------------------------------------------------------ ranges
Comparator = Tuple[str, NpmVer]
_ANY: List[Comparator] = []
_NOTHING: List[Comparator] = [("<", (0, 0, 0, ()))]


def _partial(s: str):
    """-> (major, minor, patch, pre) with None for wildcard/missing parts, or None if invalid."""
    m = _PARTIAL_RE.match(s)
    if not m:
        return None
    parts: List[Optional[int]] = []
    for g in m.group(1, 2, 3):
        parts.append(None if g is None or g in "xX*" else int(g))
    if parts[0] is None:
        parts[1] = parts[2] = None
    elif parts[1] is None:
        parts[2] = None
    pre = ()
    if m.group(4):
        if parts[2] is None:
            return None
        p = _pre(m.group(4))
        if p is None:
            return None
        pre = p
    return (parts[0], parts[1], parts[2], pre)


def _v(M, m=0, p=0, pre=()) -> NpmVer:
    return (M, m, p, pre)


def _comparators(op: str, part) -> List[Comparator]:
    M, m, p, pre = part
    full = p is not None
    if op in ("", "="):
        if M is None:
            return list(_ANY)
        if m is None:
            return [(">=", _v(M)), ("<", _v(M + 1))]
        if not full:
            return [(">=", _v(M, m)), ("<", _v(M, m + 1))]
        return [("=", _v(M, m, p, pre))]
    if op == ">":
        if M is None:
            return list(_NOTHING)
        if m is None:
            return [(">=", _v(M + 1))]
        if not full:
            return [(">=", _v(M, m + 1))]
        return [(">", _v(M, m, p, pre))]
    if op == ">=":
        if M is None:
            return list(_ANY)
        return [(">=", _v(M, m or 0, p or 0, pre))]
    if op == "<":
        if M is None:
            return list(_NOTHING)
        return [("<", _v(M, m or 0, p or 0, pre))]
    if op == "<=":
        if M is None:
            return list(_ANY)
        if m is None:
            return [("<", _v(M + 1))]
        if not full:
            return [("<", _v(M, m + 1))]
        return [("<=", _v(M, m, p, pre))]
    if op in ("~", "~>"):
        if M is None:
            return list(_ANY)
        if m is None:
            return [(">=", _v(M)), ("<", _v(M + 1))]
        return [(">=", _v(M, m, p or 0, pre)), ("<", _v(M, m + 1))]
    if op == "^":
        if M is None:
            return list(_ANY)
        low = (">=", _v(M, m or 0, p or 0, pre))
        if M > 0 or m is None:
            return [low, ("<", _v(M + 1))]
        if m > 0 or p is None:
            return [low, ("<", _v(0, m + 1))]
        return [low, ("<", _v(0, 0, p + 1))]
    return []  # unreachable


def _lower_of_hyphen(part) -> List[Comparator]:
    M, m, p, pre = part
    if M is None:
        return []
    return [(">=", _v(M, m or 0, p or 0, pre))]


def _upper_of_hyphen(part) -> List[Comparator]:
    M, m, p, pre = part
    if M is None:
        return []
    if m is None:
        return [("<", _v(M + 1))]
    if p is None:
        return [("<", _v(M, m + 1))]
    return [("<=", _v(M, m, p, pre))]


def _parse_set(text: str) -> Optional[List[Comparator]]:
    if not text:
        return []
    h = _HYPHEN_RE.match(text)
    if h:
        lo, hi = _partial(h.group(1)), _partial(h.group(2))
        if lo is None or hi is None:
            return None
        return _lower_of_hyphen(lo) + _upper_of_hyphen(hi)
    out: List[Comparator] = []
    for tok in _OP_SPACE_RE.sub(r"\1", text).split():
        m = _COMPARATOR_RE.match(tok)
        part = _partial(m.group(2)) if m else None
        if part is None:
            return None
        out.extend(_comparators(m.group(1) or "", part))
    return out


@lru_cache(maxsize=2048)
def _parse_range(rng: str) -> Optional[Tuple[Tuple[Comparator, ...], ...]]:
    sets = []
    for piece in rng.strip().split("||"):
        s = _parse_set(piece.strip())
        if s is None:
            return None
        sets.append(tuple(s))
    return tuple(sets)


def _test(op: str, cv: NpmVer, v: NpmVer) -> bool:
    kv, kc = _key(v), _key(cv)
    if op == "=":
        return kv == kc
    if op == ">":
        return kv > kc
    if op == ">=":
        return kv >= kc
    if op == "<":
        return kv < kc
    return kv <= kc


def _matches(v: NpmVer, sets) -> bool:
    for cset in sets:
        if not all(_test(op, cv, v) for op, cv in cset):
            continue
        if v[3] and not any(cv[3] and cv[:3] == v[:3] for _, cv in cset):
            continue  # prerelease only allowed when a comparator names the same [major,minor,patch]
        return True
    return False


def is_range(rng: str) -> bool:
    return isinstance(rng, str) and _parse_range(rng) is not None


def satisfies(version: str, rng: str) -> bool:
    v = parse_version(version)
    if v is None or not isinstance(rng, str):
        return False
    sets = _parse_range(rng)
    return sets is not None and _matches(v, sets)


def max_satisfying(versions: Iterable[str], rng: str) -> Optional[str]:
    """Highest satisfying version (original string); invalid versions are ignored."""
    if not isinstance(rng, str):
        return None
    sets = _parse_range(rng)
    if sets is None:
        return None
    best, best_key = None, None
    for s in versions:
        v = parse_version(s)
        if v is None or not _matches(v, sets):
            continue
        k = _key(v)
        if best_key is None or k > best_key:
            best, best_key = s, k
    return best


def max_version(versions: Iterable[str]) -> Optional[str]:
    """Highest valid version by semver precedence, prereleases included."""
    best, best_key = None, None
    for s in versions:
        v = parse_version(s)
        if v is None:
            continue
        k = _key(v)
        if best_key is None or k > best_key:
            best, best_key = s, k
    return best


def version_key(s: str):
    """Sortable precedence key for a valid npm version, else None."""
    v = parse_version(s)
    return _key(v) if v else None
