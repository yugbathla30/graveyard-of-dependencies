from __future__ import annotations

import pytest

from app.core.security import extract_github_repo, parse_github_repo_url
from app.domain import InvalidRepoURL


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/octo/repo",
        "http://github.com/octo/repo",
        "https://www.github.com/octo/repo",
        "https://github.com/octo/repo/",
        "https://github.com/octo/repo.git",
        "https://github.com/octo/repo.git/",
        "https://github.com/octo/repo/tree/main/packages/x",
        "https://github.com/octo/repo/blob/main/README.md",
        "https://github.com/octo/repo/issues",
        "https://github.com/octo/repo/issues/12?x=1#c",
        "https://github.com/octo/repo?tab=readme",
        "https://github.com/octo/repo#readme",
        "github.com/octo/repo",
        "www.github.com/octo/repo",
        "octo/repo",
        "git@github.com:octo/repo.git",
        "git@github.com:octo/repo",
        "HTTPS://GITHUB.COM/octo/repo",
        "https://GitHub.com/octo/repo",
        "Https://Www.GitHub.Com/octo/repo",
    ],
)
def test_accepts(url):
    assert parse_github_repo_url(url) == ("octo", "repo")


def test_case_of_owner_and_repo_preserved():
    assert parse_github_repo_url("https://GITHUB.com/OctoCat/Hello-World") == ("OctoCat", "Hello-World")


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://github.com/o/r.js", ("o", "r.js")),
        ("https://github.com/o/.github", ("o", ".github")),
        ("https://github.com/o/r_x-y.z", ("o", "r_x-y.z")),
        ("https://github.com/a/b", ("a", "b")),
        ("https://github.com/" + "a" * 39 + "/" + "r" * 100, ("a" * 39, "r" * 100)),
        ("https://github.com/o-o/r", ("o-o", "r")),
        ("https://github.com/o/r.git.git", ("o", "r.git")),
        ("https://github.com/1/2", ("1", "2")),
    ],
)
def test_accepts_edge_names(url, expected):
    assert parse_github_repo_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        # empty / size
        "",
        "https://github.com/o/" + "r" * 2050,
        # other hosts
        "https://gitlab.com/o/r",
        "https://bitbucket.org/o/r",
        "https://github.com.evil.com/o/r",
        "https://evil.com/github.com/o/r",
        "https://evilgithub.com/o/r",
        "https://github.co/o/r",
        "https://githubusercontent.com/o/r",
        "https://raw.githubusercontent.com/o/r",
        "https://api.github.com/repos/o/r",
        "https://gist.github.com/o/r",
        "https://sub.github.com/o/r",
        "evil.com/github.com/o/r",
        "github.com.evil.com/o/r",
        "https://github.com./o/r",
        "https://github.com%2eevil.com/o/r",
        # userinfo
        "https://u:p@github.com/o/r",
        "https://user@github.com/o/r",
        "https://github.com@evil.com/o/r",
        "https://github.com:x@evil.com/o/r",
        "https://evil.com@github.com/o/r",
        "https://github.com\\@evil.com/o/r",
        "https://github.com\\o\\r",
        # ports
        "https://github.com:443/o/r",
        "https://github.com:8080/o/r",
        "https://github.com:/o/r",
        "github.com:80/o/r",
        # IP literals
        "https://127.0.0.1/o/r",
        "https://140.82.112.3/o/r",
        "https://[::1]/o/r",
        "https://[2606:50c0:8000::154]/o/r",
        "https://2130706433/o/r",
        "https://0x7f000001/o/r",
        "127.0.0.1/o/r",
        "http://localhost/o/r",
        # schemes
        "file:///etc/passwd",
        "file://github.com/o/r",
        "ftp://github.com/o/r",
        "javascript:alert(1)",
        "javascript://github.com/o/r%0aalert(1)",
        "data:text/html,hi",
        "ssh://git@github.com/o/r.git",
        "git://github.com/o/r",
        "gopher://github.com/o/r",
        "https:/github.com/o/r",
        "https:github.com/o/r",
        "//github.com/o/r",
        "///github.com/o/r",
        "mailto:o@github.com",
        # whitespace / control chars
        " https://github.com/o/r",
        "https://github.com/o/r ",
        "https://github.com/o /r",
        "https://github.com/o/r\n",
        "https://github.com/o/r\r\nHost: evil.com",
        "https://github.com/o/r\nhttps://evil.com",
        "https://github.com/o/r\t",
        "https://github.com/o/r\x00",
        "https://github.com/o/r\x7f",
        "https://github.com/o/r ",
        "https://github.com/o/r ",
        "\nhttps://github.com/o/r",
        # owner invalid
        "https://github.com/-o/r",
        "https://github.com/o_o/r",
        "https://github.com/o.o/r",
        "https://github.com/" + "a" * 40 + "/r",
        "https://github.com//r",
        "https://github.com/ö/r",
        "https://github.com/%6f/r",
        "https://github.com/o%2f/r",
        "https://github.com/..%2f/r",
        "https://github.com/../r",
        "https://github.com/./r",
        "https://github.com/o@x/r",
        # repo invalid
        "https://github.com/o/r%2e",
        "https://github.com/o/%72",
        "https://github.com/o/" + "r" * 101,
        "https://github.com/o/.",
        "https://github.com/o/..",
        "https://github.com/o/.git",
        "https://github.com/o/r r",
        "https://github.com/o/ré",
        "https://github.com/o/r*",
        "https://github.com/o/r$",
        "https://github.com/o/r:x",
        "https://github.com/o/r\\x",
        # missing repo / path
        "https://github.com",
        "https://github.com/",
        "https://github.com/o",
        "https://github.com/o/",
        "github.com",
        "github.com/o",
        "o",
        "/",
        "//",
        "o//",
        "git@github.com:o",
        "git@github.com:",
        # lookalike unicode hosts
        "https://ɡithub.com/o/r",
        "https://github.com。evil.com/o/r",
        "https://githuв.com/o/r",
        "https://ｇｉｔｈｕｂ.com/o/r",
        "https://github.com／o/r",
        "https://xn--github-9d0c.com/o/r",
        "git@evil.com:o/r.git",
        "git@github.com.evil.com:o/r.git",
        "git@github.com@evil.com:o/r",
        "user@github.com:o/r",
    ],
)
def test_rejects(url):
    with pytest.raises(InvalidRepoURL):
        parse_github_repo_url(url)


@pytest.mark.parametrize("bad", [None, 123, b"https://github.com/o/r", ["a"]])
def test_non_string_rejected(bad):
    with pytest.raises(InvalidRepoURL):
        parse_github_repo_url(bad)  # type: ignore[arg-type]


def test_exactly_2048_chars_boundary():
    pad = "/" + "x" * (2048 - len("https://github.com/o/r/"))
    url = "https://github.com/o/r" + pad
    assert len(url) == 2048
    assert parse_github_repo_url(url) == ("o", "r")
    with pytest.raises(InvalidRepoURL):
        parse_github_repo_url(url + "x")


def test_invalid_repo_url_is_value_error():
    with pytest.raises(ValueError):
        parse_github_repo_url("nope")


# ------------------------------------------------------------- extract (lenient)
@pytest.mark.parametrize(
    "url",
    [
        "git+https://github.com/o/r.git",
        "git://github.com/o/r",
        "git://github.com/o/r.git",
        "git+ssh://git@github.com/o/r.git",
        "ssh://git@github.com/o/r",
        "git+http://github.com/o/r.git",
        "github:o/r",
        "o/r",
        "https://github.com/o/r/tree/main/packages/x",
        "https://www.github.com/o/r#readme",
        "https://github.com/o/r.git#main",
        "http://github.com/o/r",
        "git@github.com:o/r.git",
        "github.com/o/r",
        "  https://github.com/o/r  ",
        "https://github.com/o/r/",
        "github:o/r#semver:^1.0.0",
        "https://github.com/o/r/issues",
        "git+https://www.github.com/o/r.git",
    ],
)
def test_extract_ok(url):
    assert extract_github_repo(url) == ("o", "r")


@pytest.mark.parametrize(
    "url",
    [
        None,
        "",
        "   ",
        "https://gitlab.com/o/r",
        "gitlab:o/r",
        "bitbucket:o/r",
        "https://bitbucket.org/o/r",
        "git+https://gitlab.com/o/r.git",
        "https://github.com.evil.com/o/r",
        "https://example.com",
        "https://github.com/o",
        "file:///x",
        "javascript:alert(1)",
        "@scope/pkg",
        "not a url",
        "git+ssh://git@evil.com/o/r.git",
        "https://u:p@github.com/o/r",
        123,
        ["github:o/r"],
        {"url": "github:o/r"},
        "https://127.0.0.1/o/r",
    ],
)
def test_extract_none(url):
    assert extract_github_repo(url) is None  # type: ignore[arg-type]


def test_extract_never_raises_on_garbage():
    for s in ["\x00", "\ud800", "%%%", "http://[", "a/b/c/d", "://", "git+", "github:", "github:/", "git@github.com:"]:
        extract_github_repo(s)


@pytest.mark.parametrize("page", ["sponsors/octocat", "orgs/python", "users/octocat", "marketplace/actions", "topics/python", "Settings/profile"])
def test_github_pages_are_not_repositories(page):
    url = f"https://github.com/{page}"
    assert extract_github_repo(url) is None
    with pytest.raises(InvalidRepoURL):
        parse_github_repo_url(url)
