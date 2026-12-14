"""Package-name normalisation per ecosystem."""
from __future__ import annotations

import re

_PEP503 = re.compile(r"[-_.]+")


def normalize_name(ecosystem: str, name: str) -> str:
    """Canonical identity of a package name.

    pypi -> PEP 503 (lower-case, runs of ``-_.`` collapsed to ``-``).
    npm  -> stripped only: legacy packages (e.g. ``JSONStream``) are case sensitive.
    """
    if ecosystem not in ("npm", "pypi"):
        raise ValueError(f"unknown ecosystem: {ecosystem!r}")
    if not isinstance(name, str):
        raise ValueError("package name must be a string")
    n = name.strip()
    if not n:
        raise ValueError("package name is empty")
    if ecosystem == "pypi":
        return _PEP503.sub("-", n).lower()
    return n
