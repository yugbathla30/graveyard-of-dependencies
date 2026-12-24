"""Pure transforms from provider JSON (npm packument, PyPI JSON, GitHub, OSV) to partial signals.

No I/O. Every function tolerates missing/odd fields: missing data becomes ``None`` (never ``0``).

GitHub GraphQL contract with the provider: the repository selection set must come from
``github_repo_fields(now)`` so that the aliases (``openIssues``, ``openPrs``, ``closedIssues``,
``mergedPrs``, ``mentionable``, ``recentIssues``, ``recentCommits``, ``priorCommits``) match what
``github_missing`` and ``github_graphql_extract`` read.
"""
from __future__ import annotations

import re
import statistics
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from packaging.requirements import Requirement
from packaging.version import InvalidVersion, Version

from app.core.security import extract_github_repo
from app.domain import Vulnerability
from app.services.bots import is_bot
from app.services.cvss import severity_from_vector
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
    if out["repo"] is None:
        out.update(_repo_result(_repo_in_readme(info.get("name"), info.get("description"))))
    return out


_GITHUB_LINK_RE = re.compile(r"github\.com/([A-Za-z0-9-]+)/([A-Za-z0-9._-]+)", re.IGNORECASE)


def _repo_in_readme(name: Any, text: Any) -> Optional[str]:
    """The repository named after the package, when the README links to exactly one.

    About one in ten popular PyPI packages gives no repository in its metadata, only a documentation site.
    READMEs link to all kinds of projects, so the name must match and there must be no second candidate."""
    def key(s: str) -> str:
        return re.sub(r"[-_.]", "", s.lower())

    if not isinstance(name, str) or not isinstance(text, str):
        return None
    wanted = {pre + key(name) + post for pre, post in (("", ""), ("python", ""), ("py", ""), ("", "python"))}
    found: Dict[Tuple[str, str], str] = {}
    for owner, repo in _GITHUB_LINK_RE.findall(text):
        repo = re.sub(r"\.git$", "", repo.rstrip("."))
        if key(repo) in wanted:
            found.setdefault((owner.lower(), repo.lower()), f"https://github.com/{owner}/{repo}")
    return next(iter(found.values())) if len({owner for owner, _ in found}) == 1 else None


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


SAMPLE = 100  # GitHub's maximum page size

# What is asked about one repository, in two parts that can also be requested on their own, with the
# top-level names each part uses in the answer.
GITHUB_PARTS: Dict[str, Tuple[str, ...]] = {
    "issues": ("openIssues", "openPrs", "closedIssues", "mergedPrs", "mentionable", "recentIssues"),
    "commits": ("defaultBranchRef",),
}


def github_repo_fields(now: datetime, parts: Iterable[str] = tuple(GITHUB_PARTS)) -> str:
    """GraphQL selection set for one ``repository(...)`` node, matching ``github_graphql_extract``.

    Lists are requested together with their ``totalCount``, so ``github_missing`` can tell an empty list
    from one that GitHub left out."""
    s1, s2 = _iso_z(now - 365 * _DAY), _iso_z(now - 730 * _DAY)
    commits = "totalCount nodes { committedDate author { name user { login } } }"
    newest = "orderBy: {field: UPDATED_AT, direction: DESC}"
    fields = {
        "issues": (
            "openIssues: issues(states: OPEN) { totalCount }\n"
            "openPrs: pullRequests(states: OPEN) { totalCount }\n"
            # ``since`` filters on the last *update*, so closedAt is read to count issues closed in the window.
            f'closedIssues: issues(states: CLOSED, first: {SAMPLE}, filterBy: {{since: "{s1}"}}, {newest}) '
            "{ totalCount nodes { closedAt } }\n"
            f"mergedPrs: pullRequests(states: MERGED, first: {SAMPLE}, {newest}) "
            "{ totalCount nodes { mergedAt updatedAt } }\n"
            "mentionable: mentionableUsers { totalCount }\n"
            "recentIssues: issues(last: 30) { totalCount nodes { createdAt closedAt author { __typename login } "
            "comments(first: 5) { totalCount nodes { createdAt author { __typename login } } } } }"
        ),
        "commits": (
            "defaultBranchRef { target { ... on Commit {\n"
            "  committedDate\n"
            f'  recentCommits: history(first: {SAMPLE}, since: "{s1}") {{ {commits} }}\n'
            f'  priorCommits: history(first: {SAMPLE}, since: "{s2}", until: "{s1}") {{ {commits} }}\n'
            "} } }"
        ),
    }
    return "\n".join(["nameWithOwner isArchived isDisabled stargazerCount"] + [fields[p] for p in fields if p in set(parts)])


def github_parts_at(path: List[Any]) -> Set[str]:
    """The parts an error path inside a repository node belongs to (all of them when it does not say)."""
    return {p for p, names in GITHUB_PARTS.items() if path and path[0] in names} or set(GITHUB_PARTS)


def _nodes(conn: Any) -> Optional[List[Any]]:
    """The entries of a list, or None when GitHub did not send them: an empty list next to a total above zero
    does not mean that there is nothing."""
    conn = _dict(conn)
    nodes = conn.get("nodes")
    if not isinstance(nodes, list) or (not nodes and (_int(conn.get("totalCount")) or 0) > 0):
        return None
    return nodes


def _cut(conn: Any) -> bool:
    nodes = _nodes(conn)
    return nodes is None or _int(_dict(conn).get("totalCount")) is None or any(not isinstance(n, dict) for n in nodes)


def _unsigned(commit: dict) -> bool:
    author = _dict(commit.get("author"))
    return not _s(author.get("name")) and not _dict(author.get("user")).get("login")


def github_missing(node: Any, now: datetime, parts: Iterable[str] = tuple(GITHUB_PARTS)) -> Set[str]:
    """The parts of a ``repository`` node that GitHub did not answer in full.

    GitHub cuts a query short when it takes too much effort. The status is still 200 and most of the answer
    is fine, but some fields are null and some lists are empty. Taking those at face value would read
    "nobody committed" into a busy repository."""
    node, out = _dict(node), set()
    if "commits" in parts:  # strict, because the REST API can give a second opinion on commits
        target = _dict(_dict(node.get("defaultBranchRef")).get("target"))
        windows = [target.get("recentCommits"), target.get("priorCommits")]
        head = parse_iso(target.get("committedDate"))
        if head is None or any(_cut(w) for w in windows):
            out.add("commits")
        elif any(len(w["nodes"]) < min(w["totalCount"], SAMPLE) or any(_unsigned(c) for c in w["nodes"]) for w in windows):
            out.add("commits")
        elif head > now - 365 * _DAY and not windows[0]["nodes"]:  # the newest commit itself is missing
            out.add("commits")
    if "issues" in parts:
        lists = [node.get(k) for k in ("closedIssues", "mergedPrs", "recentIssues")]
        if any(_count(node, k) is None for k in ("openIssues", "openPrs")) or any(_cut(x) for x in lists) \
                or any(_cut(i.get("comments")) for i in lists[2]["nodes"]):
            out.add("issues")
    return out


def _count(node: dict, key: str) -> Optional[int]:
    return _int(_dict(node.get(key)).get("totalCount"))


def _login(a: Any) -> Optional[str]:
    return _s(_dict(a).get("login"))


def _is_bot_actor(a: Any) -> bool:
    return _dict(a).get("__typename") == "Bot" or is_bot(_login(a) or "")


ISSUE_RESPONSE_WINDOW = 730 * _DAY


def compute_issue_response(issues: List[dict], now: datetime) -> Optional[float]:
    """Median days to first response. See docs/DESIGN.md (open+unanswered issues count only after 30 days).

    Issues older than two years say nothing about how the project responds today, so they are ignored:
    otherwise a dormant repository is credited with the quick replies it gave long ago. Issues opened by
    bots and automated replies are ignored too."""
    vals: List[float] = []
    for it in issues or []:
        if not isinstance(it, dict):
            continue
        created = parse_iso(it.get("createdAt"))
        if created is None or now - created > ISSUE_RESPONSE_WINDOW or _is_bot_actor(it.get("author")):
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
            if at is not None and _login(c.get("author")) != author and not _is_bot_actor(c.get("author")):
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


def _authors(nodes: Any, getter) -> Tuple[Optional[Dict[str, int]], Optional[int]]:
    """-> (person -> commits, number of automated commits)."""
    if not isinstance(nodes, list):
        return None, None
    out: Dict[str, int] = {}
    bots = 0
    for n in nodes:
        k = getter(_dict(n))
        if is_bot(k):
            bots += 1
        else:
            out[k] = out.get(k, 0) + 1
    return out, bots


def _last_human(windows: Iterable[Any], getter, date) -> Optional[datetime]:
    """Newest commit by a person across the commit windows (newest window first)."""
    for nodes in windows:
        found = [d for n in _list(nodes) if not is_bot(getter(_dict(n))) and (d := date(_dict(n))) is not None]
        if found:
            return max(found)
    return None


def _closed_in_window(conn: dict, now: datetime) -> Tuple[Optional[int], bool]:
    """-> (issues closed in the last 365 days, is it an estimate).

    ``totalCount`` covers closed issues *updated* in the window (someone commenting on an old issue is
    enough), so only the share that was really closed in the window is counted."""
    total, nodes = _int(conn.get("totalCount")), _nodes(conn)
    if total is None or nodes is None:
        return None, False
    cutoff = now - 365 * _DAY
    n = sum(1 for x in nodes if (t := parse_iso(_dict(x).get("closedAt"))) is not None and t >= cutoff)
    if total <= len(nodes):
        return n, False
    return round(total * n / len(nodes)), True


def _merged_in_window(conn: dict, now: datetime) -> Tuple[Optional[int], bool]:
    """-> (pull requests merged in the last 365 days, is it an estimate).

    The nodes are the most recently *updated* merged PRs. A PR is updated when it is merged, so every PR
    merged after the oldest update in the sample is in the sample. When the sample does not reach back a
    full year, that complete stretch gives the merge rate, which is scaled to 365 days."""
    nodes = _nodes(conn)
    if nodes is None:
        return None, False
    cutoff = now - 365 * _DAY
    merged = [t for x in nodes if (t := parse_iso(_dict(x).get("mergedAt"))) is not None]
    n = sum(1 for t in merged if t >= cutoff)
    total = _int(conn.get("totalCount"))
    updated = [t for x in nodes if (t := parse_iso(_dict(x).get("updatedAt"))) is not None]
    if len(nodes) < SAMPLE or (total is not None and total <= len(nodes)) or not updated or min(updated) < cutoff:
        return n, False
    since = min(updated)
    covered = sum(1 for t in merged if t >= since)
    if covered >= 10:  # too few merges in the covered stretch would make the rate meaningless
        days = max((now - since) / _DAY, 1.0)
        n = max(n, round(covered * 365 / days))
    return (min(n, total) if total is not None else n), True


def github_graphql_extract(repo_node: Optional[dict], now: datetime, missing: Iterable[str] = ()) -> Dict[str, Any]:
    """Repo signals from one GraphQL ``repository`` node (see ``github_repo_fields``).

    ``missing`` names parts to leave out because GitHub did not answer them in full (``github_missing``)."""
    if not isinstance(repo_node, dict):
        return {"repo_status": "not_found"}
    left_out = {name for p in missing for name in GITHUB_PARTS[p]}
    n = {k: v for k, v in repo_node.items() if k not in left_out}
    target = _dict(_dict(n.get("defaultBranchRef")).get("target"))

    def gql_author(c: dict) -> str:
        a = _dict(c.get("author"))
        return _author_key(_dict(a.get("user")).get("login"), a.get("name"))

    merged_count, merged_est = _merged_in_window(_dict(n.get("mergedPrs")), now)
    closed_count, closed_est = _closed_in_window(_dict(n.get("closedIssues")), now)
    issues = _nodes(n.get("recentIssues"))
    recent_nodes = _nodes(target.get("recentCommits"))
    prior_nodes = _nodes(target.get("priorCommits"))
    recent, recent_bots = _authors(recent_nodes, gql_author)
    prior, prior_bots = _authors(prior_nodes, gql_author)
    recent_total = _count(target, "recentCommits")
    sampled = isinstance(recent_nodes, list) and recent_total is not None and recent_total > len(recent_nodes)
    return {
        "repo_status": _status(n, "isArchived", "isDisabled"),
        "repo_name": _s(n.get("nameWithOwner")),
        "stars": _int(n.get("stargazerCount")),
        "last_commit": parse_iso(target.get("committedDate")),
        "commits_last_365d": recent_total,
        "commits_prev_365d": _count(target, "priorCommits"),
        "commit_authors_recent": recent,
        "commit_authors_prior": prior,
        "bot_commits_recent": recent_bots,
        "bot_commits_prior": prior_bots,
        # With a sampled recent window the gap between the windows is unseen, so do not look past it.
        "last_human_commit": _last_human([recent_nodes] if sampled else [recent_nodes, prior_nodes], gql_author,
                                         lambda c: parse_iso(c.get("committedDate"))),
        "recent_authors_sampled": sampled,
        "contributors_count": _count(n, "mentionable"),
        "open_issues": _count(n, "openIssues"),
        "open_prs": _count(n, "openPrs"),
        "open_items": None,  # known separately
        "closed_issues_last_365d": closed_count,
        "merged_prs_last_365d": merged_count,
        "estimated": [k for k, e in (("closed_issues_last_365d", closed_est), ("merged_prs_last_365d", merged_est)) if e],
        "median_issue_response_days": compute_issue_response(issues, now) if issues is not None else None,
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
    recent, recent_bots = _authors(commits_recent, rest_author)
    prior, prior_bots = _authors(commits_prior, rest_author)
    # One page was requested per window, so a full page means "at least this many".
    full = [k for k, c in (("commits_last_365d", commits_recent), ("commits_prev_365d", commits_prior))
            if isinstance(c, list) and len(c) >= SAMPLE]
    sampled = "commits_last_365d" in full
    return {
        "repo_status": _status(repo, "archived", "disabled"),
        "repo_name": _s(repo.get("full_name")),
        "stars": _int(repo.get("stargazers_count")),
        "last_commit": max(all_dates) if all_dates else None,
        "commits_last_365d": len(commits_recent) if isinstance(commits_recent, list) else None,
        "commits_prev_365d": len(commits_prior) if isinstance(commits_prior, list) else None,
        "commit_authors_recent": recent,
        "commit_authors_prior": prior,
        "bot_commits_recent": recent_bots,
        "bot_commits_prior": prior_bots,
        "last_human_commit": _last_human([commits_recent] if sampled else [commits_recent, commits_prior],
                                         rest_author, commit_date),
        "recent_authors_sampled": sampled,
        "estimated": full,
        "contributors_count": None,
        "open_items": _int(repo.get("open_issues_count")),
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


def _first_fix(fixed: List[str], eco: str, version: Optional[str]) -> Optional[str]:
    """Lowest fixed version above ``version``: each maintained release line usually gets its own fix."""
    if not fixed:
        return None
    ordered = sorted(fixed, key=lambda v: _version_sort_key(eco, v))
    if version:
        cur = _version_sort_key(eco, version)
        if cur[0] == 0:
            return next((v for v in ordered if (k := _version_sort_key(eco, v))[0] == 0 and k > cur), None)
    return ordered[0]


def _osv_severity(vuln: dict, vid: str) -> str:
    if vid.startswith("MAL-"):  # OSV's malicious-package reports carry no severity of their own
        return "critical"
    raw = _dict(vuln.get("database_specific")).get("severity")
    known = _SEVERITY.get(raw.strip().lower()) if isinstance(raw, str) else None
    if known:
        return known
    # PyPA and other databases publish a CVSS vector instead of a label.
    vectors = [s for s in (_dict(x).get("score") for x in _list(vuln.get("severity"))) if isinstance(s, str)]
    return next((sev for sev in map(severity_from_vector, vectors) if sev), "unknown")


def merge_duplicate_vulns(vulns: List[Vulnerability]) -> List[Vulnerability]:
    """Collapse records that describe the same flaw (GHSA and PYSEC entries for one CVE) into one."""
    groups: List[Tuple[set, List[Vulnerability]]] = []
    for v in vulns:
        ids, members = {v.id, *v.aliases}, [v]
        rest = []
        for g_ids, g_members in groups:
            if g_ids & ids:
                ids |= g_ids
                members = g_members + members
            else:
                rest.append((g_ids, g_members))
        groups = rest + [(ids, members)]
    order = {v.id: i for i, v in enumerate(vulns)}
    rank = {"critical": 4, "high": 3, "moderate": 2, "low": 1, "unknown": 0}
    out: List[Vulnerability] = []
    for ids, members in groups:
        # GitHub's advisories are reviewed and carry a severity, so prefer them as the visible record.
        members.sort(key=lambda v: (not v.id.startswith("MAL-"), not v.id.startswith("GHSA-"), order[v.id]))
        best = members[0]
        out.append(Vulnerability(
            id=best.id,
            summary=next((m.summary for m in members if m.summary), ""),
            severity=max((m.severity for m in members), key=lambda s: rank.get(s, 0)),
            aliases=sorted(ids - {best.id}),
            fixed_in=next((m.fixed_in for m in members if m.fixed_in), None),
            url=best.url,
        ))
    out.sort(key=lambda v: min(order[i] for i in {v.id, *v.aliases} if i in order))
    return out


def osv_extract(vuln: dict, ecosystem: str, name: str, version: Optional[str] = None) -> Vulnerability:
    """Convert one OSV record to ``Vulnerability`` for a given package (at ``version``, when known)."""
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
            if str(_dict(rng).get("type", "")).upper() == "GIT":
                continue  # commit hashes, not versions anyone can install
            for ev in _list(_dict(rng).get("events")):
                f = _s(_dict(ev).get("fixed"))
                if f:
                    fixed.append(f)

    vid = _s(vuln.get("id")) or ""
    severity = _osv_severity(vuln, vid)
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
        fixed_in=_first_fix(fixed, eco, version),
        url=url or f"https://osv.dev/vulnerability/{vid}",
    )
