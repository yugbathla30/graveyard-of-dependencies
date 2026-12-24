"""Poetry constraint conversion and PEP 440 resolution (via ``packaging``)."""
from __future__ import annotations

import re
from typing import Iterable, Optional

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version

_CARET_TILDE = re.compile(r"^([\^~])\s*(\d+(?:\.\d+)*)$")
_BARE = re.compile(r"^\d+(?:\.\d+)*$")


def _bump(parts, idx: int) -> str:
    out = [int(x) for x in parts[:idx]] + [int(parts[idx]) + 1]
    out += [0] * (3 - len(out))
    return ".".join(str(x) for x in out[:3])


def _convert_part(part: str) -> str:
    part = part.strip()
    if part in ("", "*"):
        return ""
    m = _CARET_TILDE.match(part)
    if m:
        op, ver = m.groups()
        nums = ver.split(".")
        if op == "^":
            # bump the left-most non-zero component (or the last one given)
            idx = len(nums) - 1
            for i, n in enumerate(nums[:3]):
                if int(n) != 0:
                    idx = i
                    break
            else:
                idx = min(len(nums), 3) - 1
            if len(nums) == 1 and int(nums[0]) == 0:
                idx = 0
            upper = _bump(nums, min(idx, 2))
        else:  # tilde: bump minor when given, else major
            upper = _bump(nums, 1 if len(nums) >= 2 else 0)
        return f">={ver},<{upper}"
    if _BARE.match(part):
        return f"=={part}"  # poetry: a bare version is an exact pin
    return part


def poetry_to_pep440(c: str) -> str:
    """Convert a Poetry constraint (``^1.2``, ``~1.2.3``, ``*``, comma lists) to PEP 440."""
    pieces = [_convert_part(p) for p in (c or "").split(",")]
    return ",".join(p for p in pieces if p)


def _names_prerelease(spec: SpecifierSet) -> bool:
    for s in spec:
        try:
            v = Version(s.version.rstrip(".*"))
        except InvalidVersion:
            continue
        if v.is_prerelease or v.is_devrelease:
            return True
    return False


def allows(constraint: str, version: str) -> Optional[bool]:
    try:
        return SpecifierSet(constraint or "").contains(Version(version), prereleases=True)
    except (InvalidSpecifier, InvalidVersion):
        return None


def max_satisfying(versions: Iterable[str], constraint: str) -> Optional[str]:
    """Highest version satisfying a PEP 440 specifier; prereleases only if the specifier names one."""
    try:
        spec = SpecifierSet(constraint or "")
    except InvalidSpecifier:
        return None
    allow_pre = _names_prerelease(spec)
    best, best_v = None, None
    for s in versions:
        try:
            v = Version(s)
        except (InvalidVersion, TypeError):
            continue
        if (v.is_prerelease or v.is_devrelease) and not allow_pre:
            continue
        if not spec.contains(v, prereleases=True):
            continue
        if best_v is None or v > best_v:
            best, best_v = s, v
    return best


def to_specifier(c: str) -> str:
    """Poetry/loose constraint -> valid PEP 440 specifier (bare ``1.2.*`` / ``1.2`` mean ``==``)."""
    out = []
    for part in poetry_to_pep440(c).split(","):
        part = part.strip()
        if part and part[0].isdigit():
            part = "==" + part
        if part:
            out.append(part)
    return ",".join(out)
