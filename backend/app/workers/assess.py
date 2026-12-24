"""Package assessment engine shared by the scan pipeline, ``/packages/check`` and alternatives.

Stages (all network work is async, all DB work uses short synchronous sessions):
registry fetch (cache aware) -> transitive expansion -> GitHub collection -> OSV -> scoring + persistence.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field, fields as dc_fields
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.db.models import HealthSnapshot, Package
from app.db.session import session_scope
from app.domain import (MODEL_VERSION, PackageSignals, SourceRef, Vulnerability, _pdt, health_to_dict,
                        signals_from_dict, signals_to_dict)
from app.services.providers.base import BadCredentials, NotFound, ProviderError, RateLimited
from app.services.providers.github import GRAPHQL_BATCH
from app.workers.runner import SingleFlight, fetch_many

log = logging.getLogger("graveyard.assess")

GH_PARALLEL = 4  # GraphQL queries at a time: GitHub also limits the total effort per minute
GH_GIVE_UP = 3   # batches without any answer before the rest of the scan goes on without GitHub
TOKEN_REJECTED = "GitHub rejected the token in GITHUB_TOKEN. Check that it is correct and has not expired."
OSV_BATCH = 500
SIGNAL_FIELDS = {f.name for f in dc_fields(PackageSignals)}
REG_FIELDS = {"latest_version", "release_dates", "first_release", "deprecated", "deprecation_message", "description",
              "keywords", "license"}
REPO_FIELDS = {"repo_status", "repo_name", "open_items", "stars", "last_commit", "commits_last_365d", "commits_prev_365d",
               "commit_authors_recent", "commit_authors_prior", "contributors_count", "open_issues", "open_prs",
               "closed_issues_last_365d", "merged_prs_last_365d", "median_issue_response_days",
               "bot_commits_recent", "bot_commits_prior", "last_human_commit", "recent_authors_sampled", "estimated"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def pkg_key(ecosystem: str, normalized: str) -> str:
    return f"{ecosystem}:{normalized}"


def registry_url(ecosystem: str, name: str) -> str:
    return f"https://www.npmjs.com/package/{name}" if ecosystem == "npm" else f"https://pypi.org/project/{name}/"


@dataclass
class PipelineContext:
    settings: Any
    session_factory: Any
    providers: Any
    flights: SingleFlight = field(default_factory=SingleFlight)
    clock: Callable[[], datetime] = utcnow


@dataclass
class PkgState:
    ecosystem: str
    norm: str
    display: str
    key: str = ""
    # registry
    fields: Dict[str, Any] = field(default_factory=dict)      # extracted registry fields (fresh fetch)
    meta: Dict[str, Any] = field(default_factory=dict)        # versions, dist_tags, deps, requires, vulns, partial
    repo: Optional[Tuple[str, str]] = None
    fetched_at: Optional[datetime] = None
    error: Optional[str] = None                               # registry fetch error (user-safe)
    not_found: bool = False
    # cache
    cached: Optional[Dict[str, Any]] = None                   # row snapshot when fresh and complete
    # per-assessment
    constraint: str = ""
    locked: Optional[str] = None                              # version from a lock file
    dep_type: str = "prod"
    resolved: Optional[str] = None
    direct: bool = False
    depth: int = 0
    repo_data: Optional[Dict[str, Any]] = None
    repo_error: Optional[str] = None
    vulns_error: bool = False
    dirty: bool = False
    package_id: Optional[int] = None
    info: Optional[Dict[str, Any]] = None                     # dvi/classification/... after scoring or cache hit

    def __post_init__(self) -> None:
        self.key = pkg_key(self.ecosystem, self.norm)

    @property
    def usable(self) -> bool:
        return self.error is None and (bool(self.fields) or self.cached is not None)

    @property
    def versions(self) -> List[str]:
        return self.meta.get("versions") or []

    @property
    def latest(self) -> Optional[str]:
        if self.cached is not None:
            return (self.cached.get("signals") or {}).get("latest_version")
        return self.fields.get("latest_version")


def _dt(v: Any) -> Any:
    return _pdt(v) if isinstance(v, str) else v


def _coerce(fields: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(fields)
    for k in ("first_release", "last_commit", "last_human_commit"):
        if k in out:
            out[k] = _dt(out[k])
    if "release_dates" in out:
        out["release_dates"] = [_dt(d) for d in out["release_dates"] or []]
    return out


class Assessor:
    def __init__(self, ctx: PipelineContext, *, now: Optional[datetime] = None,
                 progress: Optional[Callable[[int, int], None]] = None):
        self.ctx = ctx
        self.s = ctx.settings
        self.now = now or ctx.clock()
        self.states: Dict[str, PkgState] = {}
        self.warnings: List[str] = []
        self.partial = False
        self._sem = asyncio.Semaphore(max(1, int(self.s.fetch_concurrency)))
        self._progress = progress
        self.total = 0
        self.done = 0
        self._gh_stop: Optional[ProviderError] = None  # set once GitHub refuses, so it is not asked again
        self._gh_failures = 0
        self._warned: set = set()

    # ------------------------------------------------------------------ helpers
    def warn(self, msg: str, *, partial: bool = False, once: Optional[str] = None) -> None:
        if once:
            if once in self._warned:
                if partial:
                    self.partial = True
                return
            self._warned.add(once)
        self.warnings.append(msg)
        if partial:
            self.partial = True

    def _tick(self, total_delta: int = 0, done_delta: int = 0) -> None:
        self.total += total_delta
        self.done += done_delta
        if self._progress:
            self._progress(self.done, self.total)

    def _db(self, fn):
        with session_scope(self.ctx.session_factory) as session:
            return fn(session)

    def state(self, ecosystem: str, norm: str, display: str) -> PkgState:
        key = pkg_key(ecosystem, norm)
        st = self.states.get(key)
        if st is None:
            st = self.states[key] = PkgState(ecosystem, norm, display)
        return st

    def _provider(self, ecosystem: str):
        return self.ctx.providers.npm if ecosystem == "npm" else self.ctx.providers.pypi

    def _ttl(self) -> timedelta:
        return timedelta(hours=float(self.s.cache_ttl_hours))

    # ------------------------------------------------------------------ stage: registry
    async def ensure_registry(self, st: PkgState) -> None:
        """Fill registry data for ``st`` (cache hit => no HTTP). Single-flight across concurrent scans."""
        if st.fetched_at is not None or st.error is not None:
            return
        async with self._sem:
            payload = await self.ctx.flights.do(("reg", st.key), lambda: self._load_registry(st))
        st.fields = payload["fields"]
        st.meta = payload["meta"]
        st.repo = payload["repo"]
        st.fetched_at = payload["fetched_at"]
        st.error = payload["error"]
        st.not_found = payload["not_found"]
        st.cached = payload["cached"]
        self._tick(done_delta=1)
        if payload["error"] and not payload["not_found"]:
            self.warn(f"Registry lookup failed for {st.display} ({st.ecosystem}): {payload['error']}", partial=True)
        elif payload["not_found"]:
            self.warn(f"{st.display} was not found on {'npm' if st.ecosystem == 'npm' else 'PyPI'}.")
        if payload["meta"].get("doc_partial"):
            self.warn(f"Registry document for {st.display} was too large; used the latest manifest only.", partial=True)
        if st.cached is None and st.error is None:
            st.dirty = True

    def _cache_row(self, ecosystem: str, norm: str) -> Optional[Dict[str, Any]]:
        def q(session):
            row = session.scalar(select(Package).where(Package.ecosystem == ecosystem, Package.normalized_name == norm))
            if row is None:
                return None
            return {"id": row.id, "fetched_at": row.fetched_at, "signals": row.signals, "health": row.health,
                    "fetch_error": row.fetch_error, "dvi": row.dvi, "classification": row.classification,
                    "confidence": row.confidence, "deterioration_level": row.deterioration_level}
        return self._db(q)

    async def _load_registry(self, st: PkgState) -> Dict[str, Any]:
        ecosystem, norm, display = st.ecosystem, st.norm, st.display
        from app.core.security import extract_github_repo
        from app.services import extract

        row = self._cache_row(ecosystem, norm)
        # A row scored by another model version is refetched: its signals may lack what this version needs.
        if row and row["signals"] and row["health"] and not row["fetch_error"] and row["fetched_at"] \
                and row["health"].get("model_version") == MODEL_VERSION and self.now - row["fetched_at"] < self._ttl():
            meta = (row["signals"] or {}).get("_registry") or {}
            if not meta.get("partial") and meta.get("versions"):
                repo = None
                url = (row["signals"] or {}).get("repo_url")
                if url:
                    repo = extract_github_repo(url)
                return {"fields": {}, "meta": meta, "repo": repo, "fetched_at": row["fetched_at"], "error": None,
                        "not_found": False, "cached": row}
        try:
            doc = await self._provider(ecosystem).fetch(norm if ecosystem == "pypi" else display)
        except NotFound:
            return self._failed("not found on the registry", True)
        except RateLimited:
            return self._failed("rate limited by the registry", False)
        except ProviderError as exc:
            return self._failed(str(exc) or "registry unavailable", False)
        except Exception as exc:  # noqa: BLE001
            log.warning("registry fetch crashed for %s: %s", display, type(exc).__name__)
            return self._failed("registry unavailable", False)
        try:
            doc_partial = bool(isinstance(doc, dict) and doc.get("_partial"))
            if ecosystem == "npm":
                fields = extract.npm_extract(doc, self.now)
                versions = list(fields.get("versions") or [])
                dist_tags = dict(fields.get("dist_tags") or {})
                latest = fields.get("latest_version")
                deps: Dict[str, Dict[str, str]] = {}
                # Keep the dependencies of the version in use as well, so expanding it needs no second download.
                used = self._pick_version(st, versions, dist_tags, latest)
                for v in {latest, used} - {None}:
                    deps[v] = dict(extract.dependencies_of(doc, v) or {})
                meta = {"versions": versions, "dist_tags": dist_tags, "deps": deps, "doc_partial": doc_partial,
                        "partial": doc_partial}
            else:
                fields = extract.pypi_extract(doc, self.now)
                meta = {"versions": list(fields.get("versions") or []), "dist_tags": {},
                        "requires": list(fields.get("requires") or []), "partial": False}
            repo = fields.get("repo")
            if isinstance(repo, str):
                repo = extract_github_repo(repo)
            repo = tuple(repo) if repo else None
        except LookupError:
            return self._failed("package has been unpublished", True)
        except Exception as exc:  # noqa: BLE001
            log.warning("registry document for %s could not be read: %s", display, type(exc).__name__)
            return self._failed("registry returned an unreadable document", False)
        finally:
            doc = None  # drop the (possibly huge) document immediately
        fields = _coerce({k: v for k, v in fields.items() if k in REG_FIELDS})
        return {"fields": fields, "meta": meta, "repo": repo, "fetched_at": self.now, "error": None,
                "not_found": False, "cached": None}

    def _failed(self, error: str, not_found: bool) -> Dict[str, Any]:
        return {"fields": {}, "meta": {}, "repo": None, "fetched_at": None, "error": error, "not_found": not_found,
                "cached": None}

    async def load_many(self, states: List[PkgState]) -> None:
        todo = [s for s in states if s.fetched_at is None and s.error is None]
        self._tick(total_delta=len(todo))
        await asyncio.gather(*(self.ensure_registry(s) for s in todo))

    @staticmethod
    def _pick_version(st: PkgState, versions: List[str], dist_tags: Optional[dict], latest: Optional[str]) -> Optional[str]:
        """The locked version when there is one, else the newest version the constraint allows."""
        from app.services.versions import resolve_version

        if st.locked:
            return st.locked
        try:
            return resolve_version(st.ecosystem, st.constraint, versions, dist_tags or None, latest)
        except Exception:  # noqa: BLE001 - unparsable constraint => unknown
            return None

    def resolve(self, st: PkgState) -> Optional[str]:
        if not st.usable:
            return None
        return self._pick_version(st, st.versions, st.meta.get("dist_tags"), st.latest)

    # ------------------------------------------------------------------ dependencies of a version
    async def deps_for(self, st: PkgState, version: Optional[str]) -> Dict[str, str]:
        """Production dependencies (name -> constraint) of ``st`` at ``version`` (None when unknown)."""
        if not st.usable:
            return {}
        if st.ecosystem == "pypi":
            return {n: "" for n in st.meta.get("requires") or []}
        version = version or st.latest
        if not version:
            return {}
        deps = st.meta.setdefault("deps", {})
        if version in deps:
            return deps[version]
        # cache hit without this version's deps: refetch once (single flight) and remember
        async def fetch() -> Dict[str, str]:
            from app.services import extract
            try:
                doc = await self._provider("npm").fetch(st.display)
                return dict(extract.dependencies_of(doc, version) or {})
            except Exception:  # noqa: BLE001
                return {}
            finally:
                doc = None
        async with self._sem:
            got = await self.ctx.flights.do(("deps", st.key, version), fetch)
        deps[version] = got
        st.dirty = True
        return got

    # ------------------------------------------------------------------ stage: GitHub
    def _wants_repo(self, st: PkgState) -> bool:
        if st.repo is None or not st.usable:
            return False
        if st.cached is not None and st.meta.get("repo_collected"):
            return False
        return st.direct or self.ctx.providers.github.has_token

    async def collect_repos(self, states: List[PkgState]) -> None:
        wanted = [s for s in states if self._wants_repo(s)]
        if not wanted:
            return
        gh = self.ctx.providers.github
        repos = list(dict.fromkeys(s.repo for s in wanted))  # type: ignore[misc]

        async def chunk_fetch(chunk: List[Tuple[str, str]]) -> Dict[Any, Any]:
            if self._gh_stop is not None:
                return {k: self._gh_stop for k in chunk}
            try:
                got = await gh.fetch_repos(chunk, self.now)
            except (RateLimited, BadCredentials) as exc:
                self._gh_stop = exc
                return {k: exc for k in chunk}
            except ProviderError as exc:
                self._gh_failures += 1
                if self._gh_failures >= GH_GIVE_UP:
                    self._gh_stop = exc
                return {k: exc for k in chunk}
            except Exception as exc:  # noqa: BLE001
                log.warning("github fetch crashed: %s", type(exc).__name__)
                return {k: ProviderError("GitHub unavailable") for k in chunk}
            self._gh_failures = 0
            return dict(got or {})

        async def batch(keys: List[Tuple[str, str]]) -> Dict[Any, Any]:
            chunks = [keys[i:i + GRAPHQL_BATCH] for i in range(0, len(keys), GRAPHQL_BATCH)]
            slots = asyncio.Semaphore(GH_PARALLEL) if gh.has_token else self._sem
            out: Dict[Any, Any] = {}

            async def run(c):
                async with slots:
                    out.update(await chunk_fetch(c))
            await asyncio.gather(*(run(c) for c in chunks))
            return out

        results = await fetch_many(self.ctx.flights, "gh", repos, batch)
        limited = failed = missing = cut = 0
        for st in wanted:
            r = results.get(st.repo)
            if isinstance(r, RateLimited):
                limited += 1
                st.repo_error = "rate limited"
            elif isinstance(r, Exception):
                failed += 1
                st.repo_error = "unavailable"
            elif not r:
                missing += 1
                st.repo_error = "unavailable"
            else:
                st.repo_data = {k: v for k, v in _coerce(r).items() if k in REPO_FIELDS}
                st.dirty = True
                if r.get("missing"):
                    cut += 1
                    st.repo_error = "incomplete"
        if limited:
            self.warn(f"GitHub rate limit reached: repository signals are missing for {limited} package(s)."
                      + ("" if gh.has_token else " Set GITHUB_TOKEN for higher limits."), partial=True, once="gh-rate")
        if failed or missing:
            why = f" {TOKEN_REJECTED}" if isinstance(self._gh_stop, BadCredentials) else ""
            self.warn(f"GitHub data was unavailable for {failed + missing} package(s).{why}", partial=True, once="gh-fail")
        if cut:
            self.warn(f"GitHub answered only in part for {cut} package(s). What is missing was left out of their "
                      "score, not counted against them.", partial=True, once="gh-part")

    # ------------------------------------------------------------------ stage: OSV
    @staticmethod
    def _vuln_versions(st: PkgState) -> List[str]:
        """The version in use, plus the latest one: the package's own page and history describe the latest."""
        return [v for v in dict.fromkeys((st.resolved or st.latest, st.latest)) if v]

    async def collect_vulns(self, states: List[PkgState]) -> None:
        if not self.s.osv_enabled:
            return
        todo: List[Tuple[PkgState, str]] = []
        for st in states:
            known = st.meta.get("vulns") or {}  # remembered versions need no OSV call
            todo += [(st, v) for v in (self._vuln_versions(st) if st.usable else []) if v not in known]
        if not todo:
            return
        keys = list(dict.fromkeys((st.ecosystem, st.norm, v) for st, v in todo))

        async def batch(chunk_keys):
            chunks = [chunk_keys[i:i + OSV_BATCH] for i in range(0, len(chunk_keys), OSV_BATCH)]
            out: Dict[Any, Any] = {}

            async def run(c):
                try:
                    async with self._sem:
                        got = await self.ctx.providers.osv.query(c)
                    out.update(got)
                except Exception as exc:  # noqa: BLE001
                    if not isinstance(exc, ProviderError):
                        log.warning("osv query crashed: %s", type(exc).__name__)
                    err = exc if isinstance(exc, ProviderError) else ProviderError("OSV unavailable")
                    out.update({k: err for k in c})
            await asyncio.gather(*(run(c) for c in chunks))
            return out

        results = await fetch_many(self.ctx.flights, "osv", keys, batch)
        failed = set()
        for st, v in todo:
            r = results.get((st.ecosystem, st.norm, v))
            if isinstance(r, Exception) or r is None:
                st.vulns_error = True
                failed.add(st.key)
                continue
            st.meta.setdefault("vulns", {})[v] = [_vuln_dict(x) for x in r]
            st.dirty = True  # new vulnerability data => (re)score and store
        if failed:
            self.warn(f"Vulnerability data (OSV) was unavailable for {len(failed)} package(s).", partial=True, once="osv-fail")

    # ------------------------------------------------------------------ stage: score + persist
    def build_signals(self, st: PkgState, version: Optional[str]) -> PackageSignals:
        """Signals for ``st`` with the vulnerabilities that affect ``version``."""
        if st.cached is not None:  # re-score a cached package against newly fetched vulnerability data
            sig = signals_from_dict(st.cached["signals"])
            if st.dirty:
                sig.now = self.now  # else keep the stored evaluation time, so the stored score still fits
            if st.repo_data:
                for k, v in st.repo_data.items():
                    setattr(sig, k, v)
        else:
            repo_url = f"https://github.com/{st.repo[0]}/{st.repo[1]}" if st.repo else None
            base: Dict[str, Any] = {k: v for k, v in st.fields.items() if k in SIGNAL_FIELDS and k in REG_FIELDS}
            sig = PackageSignals(ecosystem=st.ecosystem, name=st.display, now=self.now, repo_url=repo_url, **base)
            if st.repo_data:
                for k, v in st.repo_data.items():
                    setattr(sig, k, v)
            sig.sources["registry"] = SourceRef("npm" if st.ecosystem == "npm" else "pypi",
                                                registry_url(st.ecosystem, st.display), st.fetched_at or self.now)
            if repo_url and st.repo_data:
                sig.sources["repository"] = SourceRef("github", repo_url, self.now)
        return at_version(sig, st.meta, version, self.now)

    def score_and_save(self, states: List[PkgState]) -> None:
        from app.services.scoring.dvi import score

        for st in states:
            try:
                self._score_one(st, score)
            except Exception as exc:  # noqa: BLE001
                log.exception("scoring failed for %s", st.key)
                st.error = st.error or "scoring failed"
                self.warn(f"Could not score {st.display}: {type(exc).__name__}", partial=True)
                self._save_error(st)

    def _score_one(self, st: PkgState, score) -> None:
        if st.error is not None:
            self._save_error(st)
            return
        used = st.resolved or st.latest
        if used != st.latest or (st.cached is not None and not st.dirty):
            st.info = _info(self.build_signals(st, used), score)
        if st.cached is not None and not st.dirty:
            st.package_id = st.cached["id"]
            return
        sig = self.build_signals(st, st.latest)
        health = score(sig)
        if used == st.latest:
            st.info = _info(sig, lambda _: health)
        st.meta["partial"] = bool(st.meta.get("doc_partial") or st.repo_error or st.vulns_error)
        st.meta["repo_collected"] = bool(st.repo_data is not None or st.repo is None or st.meta.get("repo_collected"))
        sigd = signals_to_dict(sig)
        hd = health_to_dict(health)
        signals_json = dict(sigd)
        last_rel = max(sig.release_dates).isoformat() if sig.release_dates else None
        st.meta["last_release"] = last_rel  # denormalised for SQL sorting
        signals_json["_registry"] = st.meta
        fetched = st.cached["fetched_at"] if st.cached is not None else (st.fetched_at or self.now)
        now = self.now

        def write(session):
            row = self._get_or_create(session, st)
            row.display_name = st.display
            row.latest_version = sig.latest_version
            row.description = sig.description
            row.repo_url = sig.repo_url
            row.signals = signals_json
            row.health = hd
            row.dvi = health.dvi
            row.classification = health.classification
            row.confidence = health.confidence
            row.deterioration_level = health.deterioration.level
            row.fetched_at = fetched
            row.fetch_error = None
            session.flush()
            last = session.scalar(select(HealthSnapshot).where(HealthSnapshot.package_id == row.id)
                                  .order_by(HealthSnapshot.observed_at.desc(), HealthSnapshot.id.desc()).limit(1))
            same = last is not None and (last.dvi, last.classification, last.confidence, last.deterioration_level) == (
                health.dvi, health.classification, health.confidence, health.deterioration.level)
            if not (same and abs((now - last.observed_at).total_seconds()) < 3600):
                session.add(HealthSnapshot(package_id=row.id, observed_at=now, dvi=health.dvi,
                                           classification=health.classification, confidence=health.confidence,
                                           deterioration_level=health.deterioration.level,
                                           components=hd["components"], model_version=health.model_version or MODEL_VERSION))
            return row.id
        st.package_id = self._write_retry(write)

    def _get_or_create(self, session, st: PkgState) -> Package:
        row = session.scalar(select(Package).where(Package.ecosystem == st.ecosystem, Package.normalized_name == st.norm))
        if row is None:
            row = Package(ecosystem=st.ecosystem, normalized_name=st.norm, display_name=st.display)
            session.add(row)
            session.flush()
        return row

    def _write_retry(self, fn):
        try:
            return self._db(fn)
        except IntegrityError:  # lost a race against another writer: retry once, row now exists
            return self._db(fn)

    def _save_error(self, st: PkgState) -> None:
        err = st.error or "unavailable"
        if st.not_found:
            err = "Package not found on the registry"
        now = self.now

        def write(session):
            row = self._get_or_create(session, st)
            row.fetch_error = err
            if row.fetched_at is None:
                row.fetched_at = now
            return row.id
        st.package_id = self._write_retry(write)

    # ------------------------------------------------------------------ convenience
    async def assess(self, states: List[PkgState]) -> None:
        """collect -> vulnerabilities -> score for already-loaded states."""
        await self.collect_repos(states)
        await self.collect_vulns(states)
        self.score_and_save(states)


def at_version(sig: PackageSignals, meta: Dict[str, Any], version: Optional[str], now: datetime) -> PackageSignals:
    """Point ``sig`` at the vulnerabilities known for ``version`` (in place). Unknown means not checked."""
    known = (meta.get("vulns") or {}).get(version) if version else None
    if known is not None:
        sig.vulnerabilities = [Vulnerability(**d) for d in known]
        sig.vulns_checked = True
        sig.sources["vulnerabilities"] = SourceRef("osv", "https://osv.dev/", now)
    elif version != sig.latest_version:
        sig.vulnerabilities, sig.vulns_checked = [], False
        sig.sources.pop("vulnerabilities", None)
    return sig


def _info(sig: PackageSignals, score) -> Dict[str, Any]:
    """What the project keeps about one dependency: health and vulnerabilities of the version it uses."""
    h = score(sig)
    return {
        "dvi": h.dvi, "classification": h.classification, "confidence": h.confidence,
        "deterioration_level": h.deterioration.level, "deprecated": sig.deprecated,
        "archived": sig.repo_status == "archived", "disabled": sig.repo_status == "disabled",
        "vulns": [_vuln_dict(v) for v in sig.vulnerabilities] if sig.vulns_checked else None,
        "vuln_ids": sorted({v.id for v in sig.vulnerabilities}),
    }


def _vuln_dict(v: Vulnerability) -> Dict[str, Any]:
    return {"id": v.id, "summary": v.summary, "severity": v.severity, "aliases": list(v.aliases),
            "fixed_in": v.fixed_in, "url": v.url}
