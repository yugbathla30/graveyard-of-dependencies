from __future__ import annotations

import pytest

from app.services.versions import is_outdated, resolve_version

NPM = ["1.0.0", "1.2.0", "1.10.0", "2.0.0-beta.1", "2.0.0", "2.1.0-rc.1"]
TAGS = {"latest": "2.0.0", "next": "2.1.0-rc.1", "legacy": "1.10.0"}


@pytest.mark.parametrize("c", ["", "*", "latest", "  ", " * "])
def test_npm_latest_aliases_use_latest_arg(c):
    assert resolve_version("npm", c, NPM, TAGS, latest="2.0.0") == "2.0.0"


@pytest.mark.parametrize("c", ["", "*", "latest"])
def test_npm_latest_aliases_without_latest_use_max_stable(c):
    assert resolve_version("npm", c, NPM) == "2.0.0"


def test_latest_falls_back_to_dist_tag_latest_then_max_stable():
    assert resolve_version("npm", "", NPM, {"latest": "1.2.0"}) == "1.2.0"


def test_only_prereleases_falls_back_to_highest():
    assert resolve_version("npm", "", ["1.0.0-alpha", "1.0.0-beta"]) == "1.0.0-beta"


@pytest.mark.parametrize(
    "c,expected",
    [
        ("next", "2.1.0-rc.1"),
        ("legacy", "1.10.0"),
        ("^1.0.0", "1.10.0"),
        ("~1.2.0", "1.2.0"),
        ("1.x", "1.10.0"),
        ("1.2.0", "1.2.0"),
        ("1.5.0", None),
        ("^3.0.0", None),
        ("nonsense-tag", None),
        (">=2.0.0-beta.0 <2.0.0", "2.0.0-beta.1"),
        ("^1.0.0 || ^2.0.0", "2.0.0"),
        ("git+https://x/y.git", None),
    ],
)
def test_npm_constraints(c, expected):
    assert resolve_version("npm", c, NPM, TAGS, latest="2.0.0") == expected


def test_npm_dist_tag_none_dict():
    assert resolve_version("npm", "next", NPM, None) is None


def test_npm_empty_versions():
    assert resolve_version("npm", "^1.0.0", []) is None
    assert resolve_version("npm", "", []) is None


PY = ["0.9", "1.0", "1.2.3", "1.10", "2.0a1", "2.0", "2.1"]


@pytest.mark.parametrize(
    "c,expected",
    [
        ("", "2.1"),
        ("*", "2.1"),
        (">=1.0,<2.0", "1.10"),
        ("^1.0", "1.10"),
        ("^0.9", "0.9"),
        ("~1.2", "1.2.3"),
        ("~1.2.3", "1.2.3"),
        ("1.2.*", "1.2.3"),
        ("==1.2.3", "1.2.3"),
        ("==1.2.4", None),
        ("==9.9", None),
        ("1.0", "1.0"),
        ("^1.2,!=1.10", "1.2.3"),
        (">=2.0a1", "2.1"),
        ("bogus spec", None),
        ("~=1.0", "1.10"),
    ],
)
def test_pypi_constraints(c, expected):
    assert resolve_version("pypi", c, PY, latest="2.1") == expected


def test_pypi_latest_used_for_empty_constraint():
    assert resolve_version("pypi", "", PY, latest="1.10") == "1.10"


def test_pypi_without_latest_max_stable_excludes_prerelease():
    assert resolve_version("pypi", "", ["1.0", "2.0a1"]) == "1.0"


def test_unknown_ecosystem():
    with pytest.raises(ValueError):
        resolve_version("cargo", "^1", ["1.0.0"])


@pytest.mark.parametrize(
    "eco,resolved,latest,expected",
    [
        ("npm", "1.0.0", "2.0.0", True),
        ("npm", "2.0.0", "2.0.0", False),
        ("npm", "2.1.0", "2.0.0", False),
        ("npm", "1.9.0", "1.10.0", True),
        ("npm", "1.0.0-beta.1", "1.0.0", True),
        ("npm", None, "1.0.0", None),
        ("npm", "1.0.0", None, None),
        ("npm", "garbage", "1.0.0", None),
        ("npm", "1.0.0", "garbage", None),
        ("npm", "", "1.0.0", None),
        ("pypi", "1.0", "2.0", True),
        ("pypi", "2.0", "2.0", False),
        ("pypi", "2.0.0", "2.0", False),
        ("pypi", "1.10", "1.9", False),
        ("pypi", "2.0a1", "2.0", True),
        ("pypi", None, "2.0", None),
        ("pypi", "x", "2.0", None),
        ("pypi", "2.0", "x", None),
        ("pypi", "", "", None),
    ],
)
def test_is_outdated(eco, resolved, latest, expected):
    assert is_outdated(eco, resolved, latest) is expected
