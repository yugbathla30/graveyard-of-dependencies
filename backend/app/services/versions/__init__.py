"""Version resolution across ecosystems."""
from __future__ import annotations

from typing import Dict, List, Optional

from packaging.version import InvalidVersion, Version

from . import npm_semver, pep440

_LATEST_WORDS = ("", "*", "latest")


def _max_stable(ecosystem: str, versions: List[str]) -> Optional[str]:
    if ecosystem == "npm":
        best = npm_semver.max_satisfying(versions, "*")
        # only prereleases published: fall back to the highest one
        return best if best is not None else npm_semver.max_version(versions)
    best = pep440.max_satisfying(versions, "")
    if best is None:
        best = pep440.max_satisfying(versions, ">=0.dev0")
    return best


def resolve_version(
    ecosystem: str,
    constraint: str,
    versions: List[str],
    dist_tags: Optional[Dict[str, str]] = None,
    latest: Optional[str] = None,
) -> Optional[str]:
    """Pick the version a constraint resolves to, or None when nothing matches.

    ``""``/``*``/``latest`` -> ``latest`` argument, else ``dist_tags['latest']`` (npm), else the max stable version.
    """
    if ecosystem not in ("npm", "pypi"):
        raise ValueError(f"unknown ecosystem: {ecosystem!r}")
    c = (constraint or "").strip()
    versions = list(versions or [])
    if c in _LATEST_WORDS:
        if latest:
            return latest
        if ecosystem == "npm" and dist_tags and dist_tags.get("latest"):
            return dist_tags["latest"]
        return _max_stable(ecosystem, versions)
    if ecosystem == "npm":
        if dist_tags and c in dist_tags:
            return dist_tags[c]
        return npm_semver.max_satisfying(versions, c)
    return pep440.max_satisfying(versions, pep440.to_specifier(c))


def allows(ecosystem: str, constraint: str, version: str) -> Optional[bool]:
    """Does ``constraint`` accept ``version``? None when that cannot be told (a dist-tag, unreadable input)."""
    c = (constraint or "").strip()
    if c in _LATEST_WORDS:
        return True
    if ecosystem == "npm":
        if npm_semver.parse_version(version) is None or not npm_semver.is_range(c):
            return None
        return npm_semver.satisfies(version, c)
    return pep440.allows(pep440.to_specifier(c), version)


def is_outdated(ecosystem: str, resolved: Optional[str], latest: Optional[str]) -> Optional[bool]:
    """True when ``resolved`` is older than ``latest``; None if either is missing/invalid."""
    if not resolved or not latest:
        return None
    if ecosystem == "npm":
        cmp = npm_semver.compare_versions(resolved, latest)
        return None if cmp is None else cmp < 0
    try:
        return Version(resolved) < Version(latest)
    except InvalidVersion:
        return None
