"""GitHub provider: repo health signals (GraphQL with token, REST without) and repo tree/file access."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

from .base import NotFound, ProviderError, RateLimited
from .http import HttpClient

API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"
GRAPHQL_BATCH = 10
Repo = Tuple[str, str]


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_repo_fragment(alias: str, owner: str, name: str, now: datetime) -> str:
    from app.services.extract import github_repo_fields

    return (f'{alias}: repository(owner: "{_quote_gql(owner)}", name: "{_quote_gql(name)}") {{\n'
            f"{github_repo_fields(now)}\n}}")


def _quote_gql(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


class GithubProvider:
    def __init__(self, http: HttpClient, token: Optional[str] = None, api_url: str = API, raw_url: str = RAW):
        self._http = http
        self._token = token or None
        self._api = api_url.rstrip("/")
        self._raw = raw_url.rstrip("/")

    def __repr__(self) -> str:
        return f"GithubProvider(has_token={self.has_token})"

    @property
    def has_token(self) -> bool:
        return bool(self._token)

    def _headers(self) -> Dict[str, str]:
        h = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if self._token:
            h["Authorization"] = f"Bearer {self._token}"
        return h

    # ------------------------------------------------------------------ repo signals
    async def fetch_repos(self, repos: List[Repo], now: datetime) -> Dict[Repo, Dict[str, Any]]:
        repos = list(dict.fromkeys(repos))
        out: Dict[Repo, Dict[str, Any]] = {}
        if self.has_token:
            for i in range(0, len(repos), GRAPHQL_BATCH):
                out.update(await self._graphql_batch(repos[i:i + GRAPHQL_BATCH], now))
        else:
            # Token-less REST mode: isolate failures per repository so one renamed/broken repo
            # never discards the others. Values may be exceptions; callers check per repo.
            for idx, repo in enumerate(repos):
                try:
                    out[repo] = await self._rest_repo(repo, now)
                except RateLimited as exc:
                    if idx == 0:
                        raise  # nothing fetched: let the caller stop asking GitHub for this scan
                    for rest in repos[idx:]:
                        out[rest] = exc  # type: ignore[assignment]
                    break
                except ProviderError as exc:
                    out[repo] = exc  # type: ignore[assignment]
        return out

    async def _graphql_batch(self, repos: List[Repo], now: datetime) -> Dict[Repo, Dict[str, Any]]:
        from app.services.extract import github_graphql_extract

        aliases = {f"r{i}": repo for i, repo in enumerate(repos)}
        query = "query {\n" + "\n".join(build_repo_fragment(a, o, n, now) for a, (o, n) in aliases.items()) + "\n}"
        resp = await self._http.post_json(f"{self._api}/graphql", {"query": query}, headers=self._headers())
        if not isinstance(resp, dict):
            raise ProviderError("github returned an unexpected response")
        data = resp.get("data") or {}
        errors = resp.get("errors") or []
        missing = set()
        for err in errors:
            path = err.get("path") or []
            alias = path[0] if path else None
            etype = (err.get("type") or "").upper()
            if etype == "RATE_LIMITED":
                raise RateLimited("github graphql rate limit exhausted")
            if alias in aliases and etype == "NOT_FOUND":
                missing.add(alias)
            elif alias is None and not data:
                raise ProviderError("github graphql error")
        out: Dict[Repo, Dict[str, Any]] = {}
        for alias, repo in aliases.items():
            node = data.get(alias)
            if node is None and alias in missing:
                out[repo] = {"repo_status": "not_found"}
            elif node is None and alias not in {(e.get("path") or [None])[0] for e in errors}:
                out[repo] = github_graphql_extract(None, now)
            elif node is not None:
                out[repo] = github_graphql_extract(node, now)
            # else: errored for another reason -> omitted (unknown)
        return out

    async def _rest_repo(self, repo: Repo, now: datetime) -> Dict[str, Any]:
        from app.services.extract import github_rest_extract

        o, n = quote(repo[0], safe=""), quote(repo[1], safe="")
        try:
            info = await self._http.get_json(f"{self._api}/repos/{o}/{n}", headers=self._headers())
        except NotFound:
            return {"repo_status": "not_found"}
        y1, y2 = _iso(now - timedelta(days=365)), _iso(now - timedelta(days=730))
        recent = await self._commits(o, n, {"since": y1, "per_page": 100})
        prior = await self._commits(o, n, {"since": y2, "until": y1, "per_page": 100})
        return github_rest_extract(info, recent, prior, now)

    async def _commits(self, o: str, n: str, params: Dict[str, Any]) -> List[dict]:
        try:
            data = await self._http.get_json(f"{self._api}/repos/{o}/{n}/commits", headers=self._headers(),
                                             params=params)
        except NotFound:
            return []
        except ProviderError as exc:
            if "HTTP 409" in str(exc):  # empty repository
                return []
            raise
        return data if isinstance(data, list) else []

    # ------------------------------------------------------------------ tree / raw
    async def get_default_tree(self, owner: str, repo: str) -> Tuple[str, List[str]]:
        """Return ``(ref, paths)`` for the default branch. ``ref`` is the branch name, usable with ``get_raw``."""
        o, n = quote(owner, safe=""), quote(repo, safe="")
        info = await self._http.get_json(f"{self._api}/repos/{o}/{n}", headers=self._headers())
        branch = (info or {}).get("default_branch") if isinstance(info, dict) else None
        if not branch:
            raise NotFound("repository has no default branch")
        tree = await self._http.get_json(
            f"{self._api}/repos/{o}/{n}/git/trees/{quote(branch, safe='')}", headers=self._headers(),
            params={"recursive": "1"}, max_bytes=20_000_000)
        paths = [e["path"] for e in (tree or {}).get("tree", []) if e.get("type") == "blob" and e.get("path")]
        if isinstance(tree, dict) and tree.get("truncated"):
            # Very large repo: the recursive listing was cut off. Make sure root-level manifests are
            # always discovered by merging the (small) non-recursive root listing.
            root = await self._http.get_json(
                f"{self._api}/repos/{o}/{n}/git/trees/{quote(branch, safe='')}", headers=self._headers())
            seen = set(paths)
            paths += [e["path"] for e in (root or {}).get("tree", [])
                      if e.get("type") == "blob" and e.get("path") and e["path"] not in seen]
        return branch, paths

    async def get_raw(self, owner: str, repo: str, sha: str, path: str, max_bytes: int = 1_000_000) -> str:
        segs = path.split("/")
        if any(s in ("", ".", "..") for s in segs):
            raise ProviderError("invalid path")
        url = "/".join([self._raw, quote(owner, safe=""), quote(repo, safe=""), quote(sha, safe="/")]
                       + [quote(s, safe="") for s in segs])
        # raw.githubusercontent.com serves public files without auth; never send the token there.
        return await self._http.get_text(url, max_bytes=max_bytes)
