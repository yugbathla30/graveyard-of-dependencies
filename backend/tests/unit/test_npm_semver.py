from __future__ import annotations

import random

import pytest

from app.services.versions.npm_semver import max_satisfying, parse_version, satisfies


@pytest.mark.parametrize(
    "s,expected",
    [
        ("1.2.3", (1, 2, 3, ())),
        ("v1.2.3", (1, 2, 3, ())),
        ("=1.2.3", (1, 2, 3, ())),
        ("=v1.2.3", (1, 2, 3, ())),
        (" 1.2.3 ", (1, 2, 3, ())),
        ("0.0.0", (0, 0, 0, ())),
        ("1.2.3-beta.1", (1, 2, 3, ("beta", 1))),
        ("1.2.3-alpha", (1, 2, 3, ("alpha",))),
        ("1.2.3-x.7.z.92", (1, 2, 3, ("x", 7, "z", 92))),
        ("1.2.3+build.5", (1, 2, 3, ())),
        ("1.2.3-rc.1+build", (1, 2, 3, ("rc", 1))),
        ("10.20.30", (10, 20, 30, ())),
        ("1.2.3-0", (1, 2, 3, (0,))),
        ("1.2.3-a-b", (1, 2, 3, ("a-b",))),
        ("123456789.0.0", (123456789, 0, 0, ())),
    ],
)
def test_parse_valid(s, expected):
    assert parse_version(s) == expected


@pytest.mark.parametrize(
    "s",
    ["", "1", "1.2", "1.2.3.4", "a.b.c", "01.2.3", "1.02.3", "1.2.03", "1.2.3-", "1.2.3-01", "1.2.3-a..b", "1.2.3+", "x.y.z", "latest", "^1.2.3", "1.2.3 4", "-1.2.3", None, 123, "v", "vv1.2.3"],
)
def test_parse_invalid(s):
    assert parse_version(s) is None


# ------------------------------------------------------------------ satisfies
@pytest.mark.parametrize("rng", ["", " ", "*", "x", "X", "  *  "])
def test_any(rng):
    assert satisfies("1.2.3", rng) and satisfies("0.0.1", rng) and satisfies("99.0.0", rng)


def test_any_excludes_prerelease():
    for rng in ("", "*", "x"):
        assert not satisfies("1.2.3-beta", rng)


@pytest.mark.parametrize(
    "version,rng,ok",
    [
        ("1.2.3", "1.2.3", True),
        ("1.2.3", "=1.2.3", True),
        ("1.2.3", "v1.2.3", True),
        ("1.2.3", "= 1.2.3", True),
        ("1.2.4", "1.2.3", False),
        ("1.2.3+build", "1.2.3", True),
        ("1.2.3", "1.2.3+other", True),
        ("v1.2.3", "1.2.3", True),
        # comparators
        ("1.2.4", ">1.2.3", True),
        ("1.2.3", ">1.2.3", False),
        ("1.2.3", ">=1.2.3", True),
        ("1.2.2", ">=1.2.3", False),
        ("1.2.2", "<1.2.3", True),
        ("1.2.3", "<1.2.3", False),
        ("1.2.3", "<=1.2.3", True),
        ("1.2.4", "<=1.2.3", False),
        ("1.2.3", ">= 1.2.3", True),
        ("1.2.3", ">=  1.2.3", True),
        ("1.2.3", "<  1.2.4", True),
        ("1.2.3", ">=1.2.3 <1.2.3", False),
        # partial comparators
        ("1.2.9", ">1.2", False),
        ("1.3.0", ">1.2", True),
        ("1.3.0", "<=1.2", False),
        ("1.2.9", "<=1.2", True),
        ("1.2.0", ">=1.2", True),
        ("1.1.9", ">=1.2", False),
        ("1.2.0", "<1.2", False),
        ("1.1.9", "<1.2", True),
        ("1.9.9", ">1", False),
        ("2.0.0", ">1", True),
        ("1.9.9", "<=1", True),
        ("2.0.0", "<=1", False),
        ("1.9.9", ">=1", True),
        ("0.9.9", ">=1", False),
        ("1.0.0", "<1", False),
        ("0.9.9", "<1", True),
        # AND
        ("1.5.0", ">=1.2.3 <2.0.0", True),
        ("2.0.0", ">=1.2.3 <2.0.0", False),
        ("1.2.2", ">=1.2.3 <2.0.0", False),
        ("1.5.0", ">= 1.2.3 < 2.0.0", True),
        ("1.5.0", "  >=1.2.3    <2.0.0  ", True),
        ("1.5.0", ">=1.2.3 <2.0.0 >1.4.0", True),
        ("1.4.0", ">=1.2.3 <2.0.0 >1.4.0", False),
        # OR
        ("1.5.0", "1.x || 2.x", True),
        ("2.5.0", "1.x || 2.x", True),
        ("3.0.0", "1.x || 2.x", False),
        ("3.1.0", "^1.0.0 || ^3.0.0", True),
        ("2.1.0", "^1.0.0 || ^3.0.0", False),
        ("1.0.0", "<1.0.0 || >=1.0.0", True),
        ("1.2.3", "1.2.3||1.2.4", True),
        ("1.2.4", "  1.2.3  ||  1.2.4  ", True),
        ("5.0.0", "1.0.0 || ", True),
        # x-ranges
        ("1.9.9", "1.x", True),
        ("1.0.0", "1.x", True),
        ("2.0.0", "1.x", False),
        ("0.9.9", "1.x", False),
        ("1.2.9", "1.2.x", True),
        ("1.3.0", "1.2.x", False),
        ("1.2.9", "1.2.*", True),
        ("1.3.0", "1.2.*", False),
        ("1.9.0", "1", True),
        ("2.0.0", "1", False),
        ("1.2.9", "1.2", True),
        ("1.3.0", "1.2", False),
        ("1.2.9", "1.X", True),
        ("1.2.9", "1.2.X", True),
        ("7.0.0", "x.x.x", True),
        ("1.5.5", "1.x.x", True),
        ("1.5.5", "1.*.*", True),
        ("0.0.0", "0", True),
        ("0.9.9", "0.x", True),
        ("1.0.0", "0.x", False),
        # caret
        ("1.2.3", "^1.2.3", True),
        ("1.9.9", "^1.2.3", True),
        ("2.0.0", "^1.2.3", False),
        ("1.2.2", "^1.2.3", False),
        ("0.2.3", "^0.2.3", True),
        ("0.2.9", "^0.2.3", True),
        ("0.3.0", "^0.2.3", False),
        ("0.2.2", "^0.2.3", False),
        ("0.0.3", "^0.0.3", True),
        ("0.0.4", "^0.0.3", False),
        ("0.0.2", "^0.0.3", False),
        ("1.9.9", "^1.2", True),
        ("2.0.0", "^1.2", False),
        ("1.1.9", "^1.2", False),
        ("0.2.9", "^0.2", True),
        ("0.3.0", "^0.2", False),
        ("0.0.9", "^0.0", True),
        ("0.1.0", "^0.0", False),
        ("0.9.9", "^0", True),
        ("1.0.0", "^0", False),
        ("1.9.9", "^1", True),
        ("2.0.0", "^1", False),
        ("1.9.9", "^1.x", True),
        ("2.0.0", "^1.x", False),
        ("0.9.9", "^0.x", True),
        ("1.0.0", "^0.x", False),
        ("1.2.3", "^ 1.2.3", True),
        ("1.0.0", "^0.0.0", False),
        ("0.0.0", "^0.0.0", True),
        # tilde
        ("1.2.3", "~1.2.3", True),
        ("1.2.9", "~1.2.3", True),
        ("1.3.0", "~1.2.3", False),
        ("1.2.2", "~1.2.3", False),
        ("1.2.9", "~1.2", True),
        ("1.3.0", "~1.2", False),
        ("1.9.9", "~1", True),
        ("2.0.0", "~1", False),
        ("0.2.9", "~0.2.3", True),
        ("0.3.0", "~0.2.3", False),
        ("0.9.9", "~0", True),
        ("1.0.0", "~0", False),
        ("1.2.9", "~>1.2.3", True),
        ("1.3.0", "~>1.2.3", False),
        ("1.2.9", "~1.2.x", True),
        ("1.3.0", "~1.2.x", False),
        # hyphen
        ("1.2.3", "1.2.3 - 2.3.4", True),
        ("2.3.4", "1.2.3 - 2.3.4", True),
        ("2.3.5", "1.2.3 - 2.3.4", False),
        ("1.2.2", "1.2.3 - 2.3.4", False),
        ("1.2.0", "1.2 - 2.3.4", True),
        ("1.1.9", "1.2 - 2.3.4", False),
        ("2.3.9", "1.2.3 - 2.3", True),
        ("2.4.0", "1.2.3 - 2.3", False),
        ("2.9.9", "1.2.3 - 2", True),
        ("3.0.0", "1.2.3 - 2", False),
        ("1.0.0", "1 - 2", True),
        ("2.9.9", "1 - 2", True),
        ("3.0.0", "1 - 2", False),
        ("0.9.9", "1 - 2", False),
        ("1.2.5", "1.2.x - 2.x", True),
        ("2.9.0", "1.2.x - 2.x", True),
        ("3.0.0", "1.2.x - 2.x", False),
        ("1.5.0", "1.0.0   -   2.0.0", True),
        ("5.0.0", "1.0.0 - *", True),
        ("0.5.0", "* - 1.0.0", True),
        ("1.5.0", "1.0.0 - 2.0.0 || 4.0.0", True),
        ("4.0.0", "1.0.0 - 2.0.0 || 4.0.0", True),
        # prerelease semantics
        ("1.2.3-beta.2", ">=1.2.3-beta.1", True),
        ("1.2.3-beta.1", ">=1.2.3-beta.1", True),
        ("1.2.3-beta.0", ">=1.2.3-beta.1", False),
        ("1.2.3", ">=1.2.3-beta.1", True),
        ("1.2.4-beta.1", ">=1.2.3-beta.1", False),
        ("1.2.4", ">=1.2.3-beta.1", True),
        ("1.2.3-beta.4", "^1.2.3-beta.2", True),
        ("1.2.4-beta.1", "^1.2.3-beta.2", False),
        ("1.2.3-beta.1", "^1.2.3-beta.2", False),
        ("1.2.3", "^1.2.3-beta.2", True),
        ("1.2.3-beta", "^1.0.0", False),
        ("2.0.0-alpha", "<2.0.0", False),
        ("2.0.0-alpha", "<2.0.0-beta", True),
        ("1.0.0-rc.1", "1.0.0-rc.1", True),
        ("1.0.0-rc.2", "1.0.0-rc.1", False),
        ("1.0.0-rc.1", "*", False),
        ("1.0.0-rc.1", "1.x", False),
        ("1.2.3-rc", ">=1.2.3-beta || ^2", True),
        ("1.2.3-rc", ">=1.2.3 <2", False),
        ("1.2.3-rc", ">=1.2.3-beta <2", True),
        ("1.0.0-beta.11", ">1.0.0-beta.2", True),
        ("1.0.0-beta.2", ">1.0.0-beta.11", False),
        ("1.0.0-beta", ">1.0.0-alpha.beta", True),
        ("1.0.0-alpha.1", ">1.0.0-alpha", True),
        ("1.0.0-alpha.beta", ">1.0.0-alpha.1", True),
        ("1.0.0-rc.1", "<1.0.0 >=1.0.0-0", True),
        ("1.0.0", ">1.0.0-rc.1", True),
        ("1.0.0-rc.1", "<1.0.0-rc.2", True),
        ("2.0.0-beta.1", ">=1.0.0-0 <3", False),
        ("1.0.0-beta", "1.0.0-beta+exp.sha", True),
        # large numbers
        ("99999999999.0.0", ">=1.0.0", True),
        ("1.2.3", ">=0.0.0", True),
    ],
)
def test_satisfies(version, rng, ok):
    assert satisfies(version, rng) is ok, f"{version!r} vs {rng!r}"


@pytest.mark.parametrize(
    "rng",
    ["foo", ">=", "^", "~", "1.2.3.4", "1.2.3 -", "- 1.2.3", "latest", "next", "git+https://github.com/u/r.git", "user/repo", "^abc", ">=a.b.c", "1.2.3-", "1..2", ">>1.0.0", "=>1.0.0", "file:../x", "http://x/y.tgz", "1.2.3 - - 2.0.0", "<>1"],
)
def test_unparseable_range_is_false(rng):
    assert satisfies("1.2.3", rng) is False


@pytest.mark.parametrize("version", ["", "1", "1.2", "abc", None, "1.2.3.4", "^1.2.3"])
def test_invalid_version_is_false(version):
    assert satisfies(version, "*") is False  # type: ignore[arg-type]
    assert satisfies(version, "") is False  # type: ignore[arg-type]


def test_bad_or_member_poisons_nothing_but_is_false_for_that_member():
    # a wholly unparseable set makes the range invalid (node-semver throws)
    assert satisfies("1.0.0", "1.0.0 || foo") is False


# --------------------------------------------------------------- max_satisfying
VERSIONS = ["1.0.0", "1.2.0", "1.10.0", "1.9.0", "2.0.0-beta.1", "2.0.0", "2.1.0", "0.9.0", "garbage", "1.2", ""]


@pytest.mark.parametrize(
    "rng,expected",
    [
        ("^1.0.0", "1.10.0"),
        ("1.x", "1.10.0"),
        ("~1.2.0", "1.2.0"),
        ("*", "2.1.0"),
        ("", "2.1.0"),
        ("<2", "1.10.0"),
        (">=2.0.0-beta.0 <2.0.0", "2.0.0-beta.1"),
        ("^2.0.0-alpha", "2.1.0"),
        ("^3", None),
        ("nonsense", None),
        ("1.2.0 || 0.9.0", "1.2.0"),
        ("0.9.0 || 1.0.0", "1.0.0"),
    ],
)
def test_max_satisfying(rng, expected):
    assert max_satisfying(VERSIONS, rng) == expected


def test_max_satisfying_numeric_not_lexicographic():
    assert max_satisfying(["1.9.0", "1.10.0", "1.2.0"], "^1.0.0") == "1.10.0"


def test_max_satisfying_empty_and_invalid_only():
    assert max_satisfying([], "*") is None
    assert max_satisfying(["x", "y"], "*") is None


def test_max_satisfying_order_independent():
    vs = ["1.0.0", "1.1.0", "1.2.0-rc.1", "1.2.0", "1.3.0-beta", "0.5.0"]
    expected = max_satisfying(vs, "^1.0.0")
    assert expected == "1.2.0"
    for seed in range(10):
        shuffled = vs[:]
        random.Random(seed).shuffle(shuffled)
        assert max_satisfying(shuffled, "^1.0.0") == expected


def test_max_satisfying_returns_original_string():
    assert max_satisfying(["v1.2.3", "1.2.0"], "^1.0.0") == "v1.2.3"


def test_max_satisfying_prerelease_ordering():
    vs = ["1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-beta", "1.0.0-beta.2", "1.0.0-beta.11", "1.0.0-rc.1"]
    assert max_satisfying(vs, ">=1.0.0-0 <1.0.0") == "1.0.0-rc.1"
    assert max_satisfying(vs, "<1.0.0-beta.11 >=1.0.0-0") == "1.0.0-beta.2"
