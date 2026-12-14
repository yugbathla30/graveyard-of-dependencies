"""Pure transforms from provider JSON (npm packument, PyPI JSON, GitHub, OSV) to partial signals.

No I/O. Every function tolerates missing/odd fields: missing data becomes ``None`` (never ``0``).

GitHub GraphQL contract with the provider: the repository selection set must come from
``github_repo_fields(now)`` so that the aliases (``openIssues``, ``openPrs``, ``closedIssues``,
``mergedPrs``, ``mentionable``, ``recentCount``, ``priorCount``, ``recentCommits``, ``priorCommits``,
``lastCommit``, ``recentIssues``) match what ``github_graphql_extract`` reads.
"""
from __future__ import annotations

import re
import statistics
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from packaging.requirements import Requirement
from packaging.version import InvalidVersion, Version

from app.core.security import extract_github_repo
from app.domain import Vulnerability
from app.services.normalize import normalize_name
from app.services.versions import npm_semver

REST_OPEN_ISSUES_NOTE = (
    "GitHub REST open_issues_count includes pull requests and cannot be split without extra calls, "
    "so open issue and pull request counts are left unknown when no GitHub token is configured."
)

_DAY = timedelta(days=1)
_ISO_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2}:\d{2})(?:\.(\d+))?)?\s*(Z|z|[+-]\d{2}:?\d{2})?$"
)


# ================================================================== helpers
def parse_iso(v: Any) -> Optional[datetime]:
    """Lenient ISO-8601 -> tz-aware UTC datetime; None when invalid. Naive input is taken as UTC."""
    if not isinstance(v, str):
        return None
    m = _ISO_RE.match(v.strip())
    if not m:
        return None
    date, clock, frac, tz = m.groups()
    text = f"{date}T{clock or '00:00:00'}.{((frac or '0') + '000000')[:6]}"
    if tz and tz not in ("Z", "z"):
        text += tz if ":" in tz else f"{tz[:3]}:{tz[3:]}"
    else:
        text += "+00:00"
    try:
        return datetime.fromisoformat(text).astimezone(timezone.utc)
    except ValueError:
        return None


def _s(v: Any) -> Optional[str]:
    return v.strip() if isinstance(v, str) and v.strip() else None


def _int(v: Any) -> Optional[int]:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _dict(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


def _list(v: Any) -> list:
    return v if isinstance(v, list) else []


def _keywords(v: Any) -> List[str]:
    if isinstance(v, str):
        items: Iterable[Any] = re.split(r"[,\s]+", v)
    elif isinstance(v, list):
        items = v
    else:
        return []
    out: List[str] = []
    for k in items:
        k = _s(k)
        if k and k not in out:
            out.append(k)
    return out


def _repo_result(*candidates: Any) -> Dict[str, Any]:
    for c in candidates:
        repo = extract_github_repo(c) if isinstance(c, str) else None
        if repo:
            return {"repo": repo, "repo_url": f"https://github.com/{repo[0]}/{repo[1]}"}
    return {"repo": None, "repo_url": None}


# ====================================================================== npm
def _license(v: Any) -> Optional[str]:
    if isinstance(v, dict):
        v = v.get("type")
    return _s(v)


def _npm_repo_text(v: Any) -> Optional[str]:
    if isinstance(v, dict):
        v = v.get("url")
    return _s(v)


def npm_extract(doc: dict, now: datetime) -> Dict[str, Any]:
    """Partial signals from a full npm packument. Raises ``LookupError`` for unpublished/empty packages."""
    if not isinstance(doc, dict):
        raise LookupError("not a packument")
    time = _dict(doc.get("time"))
    if "unpublished" in time:
        raise LookupError("package has been unpublished")
    versions = doc.get("versions")
    if not isinstance(versions, dict) or not versions:
        raise LookupError("package has no published versions")

    vlist = list(versions)
    tags = {k: v for k, v in _dict(doc.get("dist-tags")).items() if isinstance(k, str) and isinstance(v, str)}
    latest = tags.get("latest") or npm_semver.max_satisfying(vlist, "*") or npm_semver.max_version(vlist)
    latest_doc = _dict(versions.get(latest))

    release_dates: List[datetime] = []
    all_dates: List[datetime] = []
    for v in vlist:
        t = parse_iso(time.get(v))
        if t is None:
            continue
        all_dates.append(t)
        pv = npm_semver.parse_version(v)
        if pv is not None and not pv[3]:
            release_dates.append(t)
    first = min(all_dates) if all_dates else parse_iso(time.get("created"))

    dep_msg = latest_doc.get("deprecated")
    dep_msg = dep_msg.strip() if isinstance(dep_msg, str) else ""
    desc = doc.get("description")
    if not isinstance(desc, str) or not desc:
        desc = latest_doc.get("description")
    licenses = doc.get("licenses")
    lic = (
        _license(doc.get("license"))
        or (_license(licenses[0]) if isinstance(licenses, list) and licenses else None)
        or _license(latest_doc.get("license"))
    )
    out: Dict[str, Any] = {
        "latest_version": latest,
        "versions": vlist,
        "dist_tags": tags,
        "release_dates": sorted(release_dates),
        "first_release": first,
        "deprecated": bool(dep_msg),
        "deprecation_message": dep_msg or None,
        "description": desc if isinstance(desc, str) else "",
        "keywords": _keywords(doc.get("keywords")) or _keywords(latest_doc.get("keywords")),
        "license": lic,
    }
    out.update(
        _repo_result(
            _npm_repo_text(doc.get("repository")),
            _npm_repo_text(latest_doc.get("repository")),
            _s(doc.get("homepage")),
            _s(latest_doc.get("homepage")),
        )
    )
    return out


def dependencies_of(doc: dict, version: str) -> Dict[str, str]:
    """Runtime ``dependencies`` declared by one version of an npm packument."""
    entry = _dict(_dict(_dict(doc).get("versions")).get(version))
    return {k: v for k, v in _dict(entry.get("dependencies")).items() if isinstance(k, str) and isinstance(v, str)}


# ==================================================================== PyPI
_INACTIVE = "Development Status :: 7 - Inactive"


def _pypi_license(info: dict) -> Optional[str]:
    expr = _s(info.get("license_expression"))
    if expr:
        return expr
    lic = _s(info.get("license"))
    if lic and len(lic) <= 100 and "\n" not in lic:
        return lic
    for c in _list(info.get("classifiers")):
        if isinstance(c, str) and c.startswith("License ::"):
            return c.split("::")[-1].strip() or None
    return None


def pypi_extract(doc: dict, now: datetime) -> Dict[str, Any]:
    """Partial signals from the PyPI JSON API document."""
    doc = _dict(doc)
    info = _dict(doc.get("info"))
    releases = _dict(doc.get("releases"))

    release_dates: List[datetime] = []
    uploads: List[datetime] = []
    for v, files in releases.items():
        times = []
        for f in _list(files):
            if not isinstance(f, dict) or f.get("yanked"):
                continue
            t = parse_iso(f.get("upload_time_iso_8601")) or parse_iso(f.get("upload_time"))
            if t is not None:
                times.append(t)
        if not times:
            continue
        uploads.append(min(times))
        try:
            ver = Version(v)
        except (InvalidVersion, TypeError):
            continue
        if not (ver.is_prerelease or ver.is_devrelease):
            release_dates.append(min(times))

    deprecated = _INACTIVE in _list(info.get("classifiers"))

    urls = _dict(info.get("project_urls"))
    preferred = [v for k, v in urls.items() if isinstance(k, str) and re.search(r"source|repository|code|github", k, re.I)]
    others = [v for k, v in urls.items() if not (isinstance(k, str) and re.search(r"source|repository|code|github", k, re.I))]

    requires: List[str] = []
    for line in _list(info.get("requires_dist")):
        if not isinstance(line, str):
            continue
        try:
            req = Requirement(line)
        except ValueError:
            continue
        if req.marker is not None and re.search(r"\bextra\b", str(req.marker)):
            continue
        n = normalize_name("pypi", req.name)
        if n not in requires:
            requires.append(n)

    out: Dict[str, Any] = {
        "latest_version": _s(info.get("version")),
        "versions": list(releases),
        "release_dates": sorted(release_dates),
        "first_release": min(uploads) if uploads else None,
        "deprecated": deprecated,
        "deprecation_message": f"Marked '{_INACTIVE}' on PyPI" if deprecated else None,
        "description": info.get("summary") if isinstance(info.get("summary"), str) else "",
        "keywords": _keywords(info.get("keywords")),
        "license": _pypi_license(info),
        "requires": requires,
    }
    out.update(_repo_result(*preferred, *others, _s(info.get("home_page"))))
    return out


# ================================================================== GitHub
def _author_key(login: Any, name: Any) -> str:
    if _s(login):
        return _s(login)  # type: ignore[return-value]
    if _s(name):
        return _s(name).lower()  # type: ignore[union-attr]
    return "unknown"


def _status(node: dict, archived: str, disabled: str) -> str:
    if node.get(disabled):
        return "disabled"
    return "archived" if node.get(archived) else "active"


def _iso_z(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def github_repo_fields(now: datetime) -> str:
    """GraphQL selection set for one ``repository(...)`` node, matching ``github_graphql_extract``."""
    s1, s2 = _iso_z(now - 365 * _DAY), _iso_z(now - 730 * _DAY)
    commit = "nodes { committedDate author { name user { login } } }"
    return (
        "isArchived isDisabled stargazerCount\n"
        "openIssues: issues(states: OPEN) { totalCount }\n"
        "openPrs: pullRequests(states: OPEN) { totalCount }\n"
        f'closedIssues: issues(states: CLOSED, filterBy: {{since: "{s1}"}}) {{ totalCount }}\n'
        "mergedPrs: pullRequests(states: MERGED, last: 50) { nodes { mergedAt } }\n"
        "mentionable: mentionableUsers { totalCount }\n"
        "defaultBranchRef { target { ... on Commit {\n"
        f'  recentCount: history(since: "{s1}") {{ totalCount }}\n'
        f'  priorCount: history(since: "{s2}", until: "{s1}") {{ totalCount }}\n'
        f'  recentCommits: history(first: 100, since: "{s1}") {{ {commit} }}\n'
        f'  priorCommits: history(first: 100, since: "{s2}", until: "{s1}") {{ {commit} }}\n'
        "  lastCommit: history(first: 1) { nodes { committedDate } }\n"
        "} } }\n"
        "recentIssues: issues(last: 30) { nodes { createdAt closedAt author { login } "
        "comments(first: 5) { nodes { createdAt author { login } } } } }"
    )


def _count(node: dict, key: str) -> Optional[int]:
    return _int(_dict(node.get(key)).get("totalCount"))


def _login(a: Any) -> Optional[str]:
    return _s(_dict(a).get("login"))


def compute_issue_response(issues: List[dict], now: datetime) -> Optional[float]:
    """Median days to first response. See docs/DESIGN.md (open+unanswered issues count only after 30 days)."""
    vals: List[float] = []
    for it in issues or []:
        if not isinstance(it, dict):
            continue
        created = parse_iso(it.get("createdAt"))
        if created is None:
            continue
        author = _login(it.get("author"))
        comments = it.get("comments")
        if isinstance(comments, dict):
            comments = comments.get("nodes")
        replies = []
        for c in _list(comments):
            if not isinstance(c, dict):
                continue
            at = parse_iso(c.get("createdAt"))
            if at is not None and _login(c.get("author")) != author:
                replies.append(at)
        closed = parse_iso(it.get("closedAt"))
        if replies:
            end = min(replies)
        elif closed is not None:
            end = closed
        elif now - created > 30 * _DAY:
            end = now
        else:
            continue
        vals.append(max((end - created).total_seconds(), 0.0) / 86400.0)
    return float(statistics.median(vals)) if vals else None


def _authors(nodes: Any, getter) -> Optional[Dict[str, int]]:
    if not isinstance(nodes, list):
        return None
    out: Dict[str, int] = {}
    for n in nodes:
        k = getter(_dict(n))
        out[k] = out.get(k, 0) + 1
    return out


def github_graphql_extract(repo_node: Optional[dict], now: datetime) -> Dict[str, Any]:
    """Repo signals from one GraphQL ``repository`` node (see ``github_repo_fields``)."""
    if not isinstance(repo_node, dict):
        return {"repo_status": "not_found"}
    n = repo_node
    target = _dict(_dict(n.get("defaultBranchRef")).get("target"))

    def gql_author(c: dict) -> str:
        a = _dict(c.get("author"))
        return _author_key(_dict(a.get("user")).get("login"), a.get("name"))

    last_nodes = _list(_dict(target.get("lastCommit")).get("nodes"))
    merged = _dict(n.get("mergedPrs")).get("nodes")
    merged_count = None
    if isinstance(merged, list):
        cutoff = now - 365 * _DAY
        merged_count = sum(1 for m in merged if (t := parse_iso(_dict(m).get("mergedAt"))) is not None and t >= cutoff)
    issues = _dict(n.get("recentIssues")).get("nodes")
    return {
        "repo_status": _status(n, "isArchived", "isDisabled"),
        "stars": _int(n.get("stargazerCount")),
        "last_commit": parse_iso(_dict(last_nodes[0]).get("committedDate")) if last_nodes else None,
        "commits_last_365d": _count(target, "recentCount"),
        "commits_prev_365d": _count(target, "priorCount"),
        "commit_authors_recent": _authors(_dict(target.get("recentCommits")).get("nodes"), gql_author),
        "commit_authors_prior": _authors(_dict(target.get("priorCommits")).get("nodes"), gql_author),
        "contributors_count": _count(n, "mentionable"),
        "open_issues": _count(n, "openIssues"),
        "open_prs": _count(n, "openPrs"),
        "closed_issues_last_365d": _count(n, "closedIssues"),
        "merged_prs_last_365d": merged_count,
        "median_issue_response_days": compute_issue_response(issues, now) if isinstance(issues, list) else None,
    }


def github_rest_extract(repo: dict, commits_recent: list, commits_prior: list, now: datetime) -> Dict[str, Any]:
    """Repo signals from REST ``/repos/o/r`` plus the two commit-list windows (no token mode).

    Open issue/PR counts, closed issues, merged PRs, contributors and response time stay ``None``:
    see ``REST_OPEN_ISSUES_NOTE``. Commit counts are capped by the page size the provider requests.
    """
    repo = _dict(repo)

    def rest_author(c: dict) -> str:
        return _author_key(_dict(c.get("author")).get("login"), _dict(_dict(c.get("commit")).get("author")).get("name"))

    def commit_date(c: dict) -> Optional[datetime]:
        commit = _dict(_dict(c).get("commit"))
        return parse_iso(_dict(commit.get("committer")).get("date")) or parse_iso(_dict(commit.get("author")).get("date"))

    def dates(commits: Any) -> List[datetime]:
        return [d for d in (commit_date(c) for c in _list(commits)) if d is not None]

    all_dates = dates(commits_recent) or dates(commits_prior)
    return {
        "repo_status": _status(repo, "archived", "disabled"),
        "stars": _int(repo.get("stargazers_count")),
        "last_commit": max(all_dates) if all_dates else None,
        "commits_last_365d": len(commits_recent) if isinstance(commits_recent, list) else None,
        "commits_prev_365d": len(commits_prior) if isinstance(commits_prior, list) else None,
        "commit_authors_recent": _authors(commits_recent, rest_author),
        "commit_authors_prior": _authors(commits_prior, rest_author),
        "contributors_count": None,
        "open_issues": None,
        "open_prs": None,
        "closed_issues_last_365d": None,
        "merged_prs_last_365d": None,
        "median_issue_response_days": None,
    }


# ===================================================================== OSV
_SEVERITY = {"critical": "critical", "high": "high", "moderate": "moderate", "medium": "moderate", "low": "low"}


def _version_sort_key(eco: str, v: str):
    if eco == "npm":
        k = npm_semver.version_key(v)
        return (0, k, "") if k is not None else (1, (), v)
    try:
        return (0, Version(v), "")
    except InvalidVersion:
        return (1, (), v)


def osv_extract(vuln: dict, ecosystem: str, name: str) -> Vulnerability:
    """Convert one OSV record to ``Vulnerability`` for a given package."""
    vuln = _dict(vuln)
    eco = (ecosystem or "").lower()
    try:
        target = normalize_name(eco, name)
    except ValueError:
        target = (name or "").strip()

    fixed: List[str] = []
    for aff in _list(vuln.get("affected")):
        pkg = _dict(_dict(aff).get("package"))
        pkg_name = pkg.get("name")
        if not isinstance(pkg_name, str) or str(pkg.get("ecosystem", "")).lower() != eco:
            continue
        try:
            if normalize_name(eco, pkg_name) != target:
                continue
        except ValueError:
            continue
        for rng in _list(_dict(aff).get("ranges")):
            for ev in _list(_dict(rng).get("events")):
                f = _s(_dict(ev).get("fixed"))
                if f:
                    fixed.append(f)

    raw_sev = _dict(vuln.get("database_specific")).get("severity")
    severity = _SEVERITY.get(raw_sev.strip().lower(), "unknown") if isinstance(raw_sev, str) else "unknown"
    vid = _s(vuln.get("id")) or ""
    url = None
    for ref in _list(vuln.get("references")):
        ref = _dict(ref)
        if str(ref.get("type", "")).upper() == "ADVISORY" and _s(ref.get("url")):
            url = _s(ref.get("url"))
            break
    return Vulnerability(
        id=vid,
        summary=vuln.get("summary") if isinstance(vuln.get("summary"), str) else "",
        severity=severity,
        aliases=[a for a in _list(vuln.get("aliases")) if isinstance(a, str)],
        fixed_in=min(fixed, key=lambda v: _version_sort_key(eco, v)) if fixed else None,
        url=url or f"https://osv.dev/vulnerability/{vid}",
    )
