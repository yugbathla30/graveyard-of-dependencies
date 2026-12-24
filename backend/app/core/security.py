"""SSRF-safe parsing of user-supplied GitHub repository references.

Only ``github.com`` / ``www.github.com`` are ever accepted; every other host, userinfo, port,
IP literal, scheme or odd character is rejected before any network call can be made.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Optional, Tuple

from app.domain import InvalidRepoURL

MAX_URL_LEN = 2048
_HOSTS = ("github.com", "www.github.com")
_OWNER_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})")
_REPO_RE = re.compile(r"[A-Za-z0-9._-]{1,100}")
_SCHEME_RE = re.compile(r"^([A-Za-z][A-Za-z0-9+.\-]*):")
_SCP_RE = re.compile(r"^git@github\.com:(.+)$", re.IGNORECASE)
# Pages of github.com itself. Nobody can have an account with these names, so github.com/sponsors/someone is a
# funding page and not the repository "someone".
_NOT_OWNERS = frozenset(
    "about account apps blog codespaces collections contact customer-stories dashboard enterprise explore features "
    "issues join login logout marketplace new notifications organizations orgs pricing pulls readme search security "
    "sessions settings signup site sponsors stars topics trending users".split())


def _has_bad_char(s: str) -> bool:
    return any(c.isspace() or unicodedata.category(c) in ("Cc", "Cf", "Cs") for c in s)


def _split_path(path: str) -> Tuple[str, str]:
    path = re.split(r"[?#]", path, maxsplit=1)[0]
    parts = path.split("/")
    if len(parts) < 2:
        raise InvalidRepoURL("repository URL must look like github.com/<owner>/<repo>")
    owner, repo = parts[0], parts[1]
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not _OWNER_RE.fullmatch(owner) or owner.lower() in _NOT_OWNERS:
        raise InvalidRepoURL("invalid GitHub owner name")
    if not _REPO_RE.fullmatch(repo) or repo in (".", ".."):
        raise InvalidRepoURL("invalid GitHub repository name")
    return owner, repo


def parse_github_repo_url(url: str) -> Tuple[str, str]:
    """Return ``(owner, repo)`` for a GitHub repository reference or raise ``InvalidRepoURL``."""
    if not isinstance(url, str) or not url:
        raise InvalidRepoURL("repository URL is empty")
    if len(url) > MAX_URL_LEN:
        raise InvalidRepoURL("repository URL is too long")
    if _has_bad_char(url):
        raise InvalidRepoURL("repository URL contains whitespace or control characters")

    scp = _SCP_RE.match(url)
    if scp:
        return _split_path(scp.group(1))

    sm = _SCHEME_RE.match(url)
    if sm:
        # "scheme:" is only legal as http(s)://host/...; anything else (file:, javascript:, host:port, ...) is rejected
        if sm.group(1).lower() not in ("http", "https") or not url[sm.end():].startswith("//"):
            raise InvalidRepoURL("unsupported URL scheme")
        rest = url[sm.end() + 2:]
        end = min((i for i in (rest.find(c) for c in "/?#") if i >= 0), default=len(rest))
        host, path = rest[:end], rest[end + 1:] if end < len(rest) and rest[end] == "/" else ""
    else:
        first, _, path = url.partition("/")
        if first.lower() in _HOSTS:
            host = first
        else:
            host, path = "github.com", url  # shorthand "owner/repo"
    if host.lower() not in _HOSTS or not host.isascii():
        raise InvalidRepoURL("only github.com repositories are supported")
    return _split_path(path)


def extract_github_repo(url: Optional[str]) -> Optional[Tuple[str, str]]:
    """Lenient extraction from registry metadata (``git+https://…``, ``github:o/r``, …). Never raises."""
    try:
        if not isinstance(url, str):
            return None
        s = url.strip()
        if not s:
            return None
        if s.startswith("git+"):
            s = s[4:]
        if s.lower().startswith("github:"):
            s = "https://github.com/" + s[7:]
        m = re.match(r"^(?:git|ssh)://(?:git@)?(github\.com|www\.github\.com)/(.*)$", s, re.IGNORECASE)
        if m:
            s = "https://" + m.group(1) + "/" + m.group(2)
        return parse_github_repo_url(s)
    except (InvalidRepoURL, ValueError):
        return None
