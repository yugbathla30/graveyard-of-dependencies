from __future__ import annotations

import pytest

from app.services.versions.pep440 import max_satisfying, poetry_to_pep440


@pytest.mark.parametrize(
    "c,expected",
    [
        ("^1.2.3", ">=1.2.3,<2.0.0"),
        ("^0.2.3", ">=0.2.3,<0.3.0"),
        ("^0.0.3", ">=0.0.3,<0.0.4"),
        ("^1.2", ">=1.2,<2.0.0"),
        ("^1", ">=1,<2.0.0"),
        ("^0", ">=0,<1.0.0"),
        ("^0.0", ">=0.0,<0.1.0"),
        ("^0.2", ">=0.2,<0.3.0"),
        ("^0.0.0", ">=0.0.0,<0.0.1"),
        ("^10.20.30", ">=10.20.30,<11.0.0"),
        ("^ 1.2.3", ">=1.2.3,<2.0.0"),
        ("~1.2.3", ">=1.2.3,<1.3.0"),
        ("~1.2", ">=1.2,<1.3.0"),
        ("~1", ">=1,<2.0.0"),
        ("~0.2.3", ">=0.2.3,<0.3.0"),
        ("~0", ">=0,<1.0.0"),
        ("1.2.*", "1.2.*"),
        ("==1.2.*", "==1.2.*"),
        ("*", ""),
        ("", ""),
        ("  ", ""),
        (">=1.0", ">=1.0"),
        (">=1.0,<2.0", ">=1.0,<2.0"),
        ("==1.2.3", "==1.2.3"),
        ("~=1.4", "~=1.4"),
        ("!=1.5", "!=1.5"),
        ("<3", "<3"),
        (">1 , <3", ">1,<3"),
        ("^1.2,!=1.3.0", ">=1.2,<2.0.0,!=1.3.0"),
        ("^1.2, !=1.3.0", ">=1.2,<2.0.0,!=1.3.0"),
        (">=1.0,^2", ">=1.0,>=2,<3.0.0"),
        ("1.2.3", "==1.2.3"),  # poetry: bare version is an exact pin (our reading)
        ("==2.0", "==2.0"),
    ],
)
def test_poetry_to_pep440(c, expected):
    assert poetry_to_pep440(c) == expected


def test_poetry_to_pep440_idempotent_on_pep440():
    for c in (">=1.2,<2.0.0", "==1.2.*", "~=1.4", ""):
        assert poetry_to_pep440(poetry_to_pep440(c)) == poetry_to_pep440(c)


V = ["0.9", "1.0", "1.1", "1.2.3", "1.10", "2.0a1", "2.0", "2.1.dev1", "2.1", "3.0b2", "garbage", "", "1.0.post1"]


@pytest.mark.parametrize(
    "c,expected",
    [
        ("", "2.1"),
        (">=1.0,<2.0", "1.10"),
        ("<2", "1.10"),
        ("==1.2.*", "1.2.3"),
        ("~=1.0", "1.10"),
        ("==1.1", "1.1"),
        ("!=2.1", "2.0"),
        (">=3.0", None),
        ("<0.1", None),
        (">=2.0a1", "3.0b2"),
        (">=2.0a1,<2.1", "2.0"),
        ("not a spec", None),
        ("==1.0", "1.0"),
        ("==1.0.post1", "1.0.post1"),
    ],
)
def test_max_satisfying(c, expected):
    assert max_satisfying(V, c) == expected


def test_prereleases_excluded_by_default():
    assert max_satisfying(["1.0", "2.0a1", "2.0.dev3"], ">=1.0") == "1.0"
    assert max_satisfying(["2.0a1"], ">=1.0") is None


def test_equivalent_forms_returns_listed_string():
    assert max_satisfying(["1.0.0"], "==1.0") == "1.0.0"


def test_empty_and_invalid_versions():
    assert max_satisfying([], "") is None
    assert max_satisfying(["x", "y"], "") is None


def test_numeric_not_lexicographic():
    assert max_satisfying(["1.9", "1.10", "1.2"], ">=1.0") == "1.10"
