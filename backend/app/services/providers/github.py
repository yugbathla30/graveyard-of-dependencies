"""GitHub provider: repo health signals (GraphQL with token, REST without) and repo tree/file access."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import quote

from .base import BadCredentials, NotFound, ProviderError, RateLimited
from .http import HttpClient

API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"
# Repositories per query. GitHub cuts a query short when it takes too much effort: ten repositories were too
# many. Three also cost the same single point of the hourly budget as one.
GRAPHQL_BATCH = 3
Repo = Tuple[str, str]


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_repo_fragment(alias: str, owner: str, name: str, now: datetime, parts: Optional[Iterable[str]] = None) -> str:
    from app.services.extract import GITHUB_PARTS, github_repo_fields

    return (f'{alias}: repository(owner: "{_quote_gql(owner)}", name: "{_quote_gql(name)}") {{\n'
            f"{github_repo_fields(now, GITHUB_PARTS if parts is None else parts)}\n}}")


def _quote_gql(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def _fill_in(signals: Dict[str, Any], rest: Dict[str, Any]) -> Dict[str, Any]:
    """REST signals, completed with what only GraphQL knows (issues and pull requests)."""
    if rest["repo_status"] == "not_found":
        return rest
    out = {**signals, **{k: v for k, v in rest.items() if v is not None}}
    out["estimated"] = rest["estimated"] + signals.get("estimated", [])
    return out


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
    async def fetch_repos(self, repos: List[Repo], now: datetime) -> Dict[Repo, Any]:
        """Signals per repository. One that could not be read maps to the exception instead, so a single broken
        repository never discards the others. Signals that lack something GitHub would not answer name it under
        ``missing``. A refusal (rate limit, rejected token) before any result is raised: stop asking."""
        repos = list(dict.fromkeys(repos))
        size, fetch = (GRAPHQL_BATCH, self._graphql_repos) if self.has_token else (1, self._rest_repos)
        out: Dict[Repo, Any] = {}
        for i in range(0, len(repos), size):
            batch = repos[i:i + size]
            try:
                out.update(await fetch(batch, now))
            except ProviderError as exc:
                refused = isinstance(exc, (RateLimited, BadCredentials))
                if not out and (refused or self.has_token):
                    raise
                out.update(dict.fromkeys(repos[i:] if refused else batch, exc))
                if refused:
                    break
        return out

    async def _graphql_repos(self, repos: List[Repo], now: datetime) -> Dict[Repo, Any]:
        """One batch. GitHub may leave parts out of its answer (see ``github_missing``). Those are asked for
        again on their own, and commits are read through the REST API when that does not help either."""
        from app.services.extract import GITHUB_PARTS, github_graphql_extract

        answers: Dict[Repo, Tuple[Optional[dict], Set[str]]] = {}
        down: Optional[ProviderError] = None  # set when the batch got no answer at all
        try:
            answers = await self._ask(repos, GITHUB_PARTS, now)
        except ProviderError as exc:
            if isinstance(exc, (RateLimited, BadCredentials)) or "HTTP 403" in str(exc):
                raise  # it refuses us, so no other query will do better
            down = exc
        failures, refused = 0, None  # refused: rate limited halfway, so keep what there is and stop asking
        out: Dict[Repo, Any] = {}
        for repo in repos:
            node, missing = answers.get(repo, ({}, set(GITHUB_PARTS)))
            error = down
            for part in sorted(missing):
                if refused or (down is not None and failures > 1):
                    break  # in the second case only GraphQL is out of order: the REST API still answers
                try:
                    more, still = (await self._ask([repo], [part], now))[repo]
                except RateLimited as exc:
                    refused = exc
                    break
                except ProviderError:
                    if down is None:
                        continue
                    failures += 1
                    if failures > 1 and not any(isinstance(v, dict) for v in out.values()):
                        raise down  # two repositories in a row: an outage, not one that is too big for GitHub
                    break
                if more is None:
                    node = None
                    break
                node = {**(node or {}), **more}
                if not still:
                    missing.discard(part)
            if node is None:
                out[repo] = {"repo_status": "not_found"}
                continue
            signals = github_graphql_extract(node, now, missing) if node else {}
            if "commits" in missing and not refused:
                try:
                    signals = _fill_in(signals, await self._rest_repo(repo, now))
                    missing.discard("commits")
                except ProviderError as exc:
                    error = exc
                    refused = exc if isinstance(exc, RateLimited) else None
            if not signals:
                out[repo] = refused or error
                continue
            if missing and signals["repo_status"] != "not_found":
                signals["missing"] = sorted(missing)
            out[repo] = signals
        if down is not None and not any(isinstance(v, dict) for v in out.values()):
            raise down
        return out

    async def _ask(self, repos: List[Repo], parts: Iterable[str], now: datetime) -> Dict[Repo, Tuple[Optional[dict], Set[str]]]:
        """One query -> repository -> (its node, the parts GitHub did not answer in full). The node is None when
        GitHub says there is no such repository."""
        from app.services.extract import github_missing, github_parts_at

        aliases = {f"r{i}": repo for i, repo in enumerate(repos)}
        query = "query {\n" + "\n".join(build_repo_fragment(a, o, n, now, parts) for a, (o, n) in aliases.items()) + "\n}"
        resp = await self._http.post_json(f"{self._api}/graphql", {"query": query}, headers=self._headers())
        if not isinstance(resp, dict):
            raise ProviderError("github returned an unexpected response")
        data, errors = resp.get("data"), [e for e in resp.get("errors") or [] if isinstance(e, dict)]
        gone: Set[str] = set()
        cut: Dict[str, Set[str]] = {a: set() for a in aliases}
        for err in errors:
            path, etype = err.get("path") or [], str(err.get("type") or "").upper()
            if etype == "RATE_LIMITED" or "secondary rate limit" in str(err.get("message") or "").lower():
                raise RateLimited("github graphql rate limit exhausted")
            alias = path[0] if path and path[0] in aliases else None
            if alias and etype == "NOT_FOUND" and len(path) == 1:
                gone.add(alias)
                continue
            for a in [alias] if alias else aliases:  # an error that names no repository puts all of them in doubt
                cut[a] |= github_parts_at(path[1:] if alias else [])
        if not isinstance(data, dict):
            raise ProviderError("github graphql error")
        out: Dict[Repo, Tuple[Optional[dict], Set[str]]] = {}
        for alias, repo in aliases.items():
            node = data.get(alias)
            if alias in gone:
                out[repo] = (None, set())
            elif not isinstance(node, dict):
                out[repo] = ({}, set(parts))
            else:
                out[repo] = (node, (cut[alias] | github_missing(node, now, parts)) & set(parts))
        return out

    async def _rest_repos(self, repos: List[Repo], now: datetime) -> Dict[Repo, Any]:
        return {repo: await self._rest_repo(repo, now) for repo in repos}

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
