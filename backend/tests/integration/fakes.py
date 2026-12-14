"""Fake providers and document builders shared by pipeline / API / CLI tests (no network)."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.domain import Vulnerability
from app.services.providers.base import NotFound, ProviderError, ProviderSet, RateLimited

NOW = datetime(2025, 6, 1, 12, 0, tzinfo=timezone.utc)


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def npm_doc(name: str, versions: Optional[Dict[str, Dict[str, str]]] = None, *, latest: Optional[str] = None,
            repo: Optional[str] = None, last_release_days: int = 30, deprecated: Optional[str] = None,
            description: str = "A test package", keywords: Optional[List[str]] = None) -> dict:
    versions = versions or {"1.0.0": {}}
    ordered = list(versions)
    latest = latest or ordered[-1]
    time: Dict[str, str] = {"created": iso(NOW - timedelta(days=2000)), "modified": iso(NOW)}
    n = len(ordered)
    for i, v in enumerate(ordered):
        age = last_release_days + (n - 1 - i) * 120
        time[v] = iso(NOW - timedelta(days=age))
    vdocs = {}
    for v, deps in versions.items():
        d: Dict[str, Any] = {"name": name, "version": v, "dependencies": dict(deps)}
        if deprecated and v == latest:
            d["deprecated"] = deprecated
        vdocs[v] = d
    doc: Dict[str, Any] = {
        "name": name, "description": description, "dist-tags": {"latest": latest}, "versions": vdocs,
        "time": time, "keywords": keywords or ["test"], "license": "MIT",
    }
    if repo:
        doc["repository"] = {"type": "git", "url": f"git+https://github.com/{repo}.git"}
    return doc


def pypi_doc(name: str, version: str = "1.0.0", *, requires: Optional[List[str]] = None, repo: Optional[str] = None,
             upload_days: int = 30) -> dict:
    releases = {
        f"0.{i}.0": [{"upload_time_iso_8601": iso(NOW - timedelta(days=upload_days + 200 * (i + 1))), "yanked": False}]
        for i in range(3)
    }
    releases[version] = [{"upload_time_iso_8601": iso(NOW - timedelta(days=upload_days)), "yanked": False}]
    info: Dict[str, Any] = {"name": name, "version": version, "summary": "A test package", "requires_dist": requires,
                            "classifiers": [], "keywords": "test", "license": "MIT", "project_urls": {}}
    if repo:
        info["project_urls"] = {"Source": f"https://github.com/{repo}"}
    return {"info": info, "releases": releases}


def healthy_repo(days_since_commit: int = 10) -> Dict[str, Any]:
    return {
        "repo_status": "active", "stars": 500, "last_commit": NOW - timedelta(days=days_since_commit),
        "commits_last_365d": 120, "commits_prev_365d": 100,
        "commit_authors_recent": {"alice": 60, "bob": 40, "carol": 20},
        "commit_authors_prior": {"alice": 50, "bob": 30, "carol": 20},
        "contributors_count": 25, "open_issues": 20, "open_prs": 3, "closed_issues_last_365d": 80,
        "merged_prs_last_365d": 60, "median_issue_response_days": 1.5,
    }


class FakeNpm:
    def __init__(self, docs: Optional[Dict[str, dict]] = None, delay: float = 0.0):
        self.docs = docs or {}
        self.delay = delay
        self.calls: List[str] = []
        self.fail: Dict[str, Exception] = {}

    async def fetch(self, name: str) -> dict:
        self.calls.append(name)
        if self.delay:
            await asyncio.sleep(self.delay)
        if name in self.fail:
            raise self.fail[name]
        if name not in self.docs:
            raise NotFound("not found")
        return self.docs[name]

    async def search(self, keyword: str, size: int = 10) -> List[dict]:
        return []


class FakePypi:
    def __init__(self, docs: Optional[Dict[str, dict]] = None, delay: float = 0.0):
        self.docs = docs or {}
        self.delay = delay
        self.calls: List[str] = []
        self.fail: Dict[str, Exception] = {}

    async def fetch(self, name: str) -> dict:
        self.calls.append(name)
        if self.delay:
            await asyncio.sleep(self.delay)
        if name in self.fail:
            raise self.fail[name]
        if name not in self.docs:
            raise NotFound("not found")
        return self.docs[name]


class FakeGithub:
    def __init__(self, has_token: bool = True, repos: Optional[Dict[Tuple[str, str], dict]] = None,
                 trees: Optional[Dict[Tuple[str, str], Tuple[str, List[str]]]] = None,
                 files: Optional[Dict[Tuple[str, str, str], str]] = None, delay: float = 0.0):
        self.has_token = has_token
        self.repos = repos or {}
        self.trees = trees or {}
        self.files = files or {}
        self.delay = delay
        self.fetch_calls: List[List[Tuple[str, str]]] = []
        self.fail: Optional[Exception] = None

    async def fetch_repos(self, repos, now):
        self.fetch_calls.append(list(repos))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail:
            raise self.fail
        return {r: self.repos.get(r, healthy_repo()) for r in repos}

    async def get_default_tree(self, owner, repo):
        if (owner, repo) not in self.trees:
            raise NotFound("not found")
        return self.trees[(owner, repo)]

    async def get_raw(self, owner, repo, sha, path, max_bytes=1_000_000):
        try:
            return self.files[(owner, repo, path)]
        except KeyError:
            raise NotFound("not found") from None


class FakeOsv:
    def __init__(self, vulns: Optional[Dict[Tuple[str, str], List[Vulnerability]]] = None, delay: float = 0.0):
        self.vulns = vulns or {}
        self.delay = delay
        self.calls: List[list] = []
        self.fail: Optional[Exception] = None

    async def query(self, items):
        self.calls.append(list(items))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail:
            raise self.fail
        return {(e, n, v): list(self.vulns.get((e, n), [])) for (e, n, v) in items if v}


def make_providers(npm=None, pypi=None, github=None, osv=None) -> ProviderSet:
    return ProviderSet(npm=npm or FakeNpm(), pypi=pypi or FakePypi(), github=github or FakeGithub(),
                       osv=osv or FakeOsv())


PACKAGE_JSON = '{"name": "demo", "dependencies": {"left-pad": "^1.0.0", "lodash": "^4.0.0"}, "devDependencies": {"jest": "^29.0.0"}}'
REQUIREMENTS = "requests==2.31.0\nflask>=2.0\n"


def standard_providers(**kw) -> ProviderSet:
    """left-pad(+dep one), lodash, jest (npm); requests, flask (pypi)."""
    npm = FakeNpm({
        "left-pad": npm_doc("left-pad", {"1.0.0": {}, "1.3.0": {"one": "^1.0.0"}}, repo="stevemao/left-pad"),
        "one": npm_doc("one", {"1.2.0": {"two": "^2.0.0"}}, repo="acme/one"),
        "two": npm_doc("two", {"2.1.0": {"three": "^3.0.0"}}, repo="acme/two"),
        "three": npm_doc("three", {"3.0.0": {}}, repo="acme/three"),
        "lodash": npm_doc("lodash", {"4.17.20": {}, "4.17.21": {}}, repo="lodash/lodash"),
        "jest": npm_doc("jest", {"29.7.0": {}}, repo="jestjs/jest"),
    }, **{k: v for k, v in kw.items() if k == "delay"})
    pypi = FakePypi({
        "requests": pypi_doc("requests", "2.31.0", requires=["urllib3>=1.21", "certifi", "PySocks; extra == 'socks'"],
                             repo="psf/requests"),
        "urllib3": pypi_doc("urllib3", "2.2.1", repo="urllib3/urllib3"),
        "certifi": pypi_doc("certifi", "2024.2.2", repo="certifi/python-certifi"),
        "flask": pypi_doc("flask", "3.0.0", requires=["werkzeug>=3"], repo="pallets/flask"),
        "werkzeug": pypi_doc("werkzeug", "3.0.1", repo="pallets/werkzeug"),
    })
    return make_providers(npm=npm, pypi=pypi, github=kw.get("github"), osv=kw.get("osv"))
