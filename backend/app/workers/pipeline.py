"""The scan pipeline: ``await run_scan(scan_id, ctx)``. Never raises; failures are recorded on the Scan row."""
from __future__ import annotations

from app.services.scoring.project import overall_dvi

import asyncio
import logging
import posixpath
from dataclasses import replace
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import delete, select

from app.db.models import DependencyEdge, Notification, Package, Project, ProjectDependency, Scan
from app.db.session import session_scope
from app.domain import MODEL_VERSION, InvalidRepoURL, ManifestError, ParsedDependency, ParseResult, SnapshotSummary
from app.services.parsers.locks import (MAX_LOCK_BYTES, LockFile, catalog_entry, lock_paths_for, locked_version,
                                        parse_lock)
from app.services.providers.base import BadCredentials, NotFound, ProviderError, RateLimited
from app.services.versions import allows
from app.workers.assess import (TOKEN_REJECTED, Assessor, PipelineContext, PkgState, pkg_key,  # noqa: F401 (re-export)
                                utcnow)

log = logging.getLogger("graveyard.pipeline")

STAGES = ["validating", "discovering", "parsing", "resolving", "collecting", "vulnerabilities", "scoring", "reporting"]
SKIP_DIRS = ("node_modules", "vendor", ".venv", "venv", "site-packages", "dist", "build", "__pycache__",
             "fixtures", "__fixtures__", "testdata")  # test data, not dependencies of the project
MAX_MANIFESTS = 25
MAX_MANIFEST_DEPTH = 6
MAX_LOCK_FILES = 10
MAX_INCLUDE_DEPTH = 4
DEP_PRIORITY = {"prod": 0, "optional": 1, "peer": 2, "dev": 3}


class ScanFailed(Exception):
    """Raised internally; message is shown to the user."""


def _path_allowed(path: str) -> bool:
    parts = path.split("/")
    if len(parts) - 1 > MAX_MANIFEST_DEPTH or "{{" in path or "{%" in path:  # the latter are project templates
        return False
    return not any(p in SKIP_DIRS for p in parts[:-1])


def beside(path: str, target: str) -> Optional[str]:
    """``target`` as written in the file ``path`` -> path from the project's root, None when it leaves the project."""
    full = posixpath.normpath(posixpath.join(posixpath.dirname(path), target.replace("\\", "/")))
    return None if full.startswith(("../", "/")) or full in ("..", ".") else full


def included_paths(files: List[Tuple[str, str]], have: set) -> List[str]:
    """Requirement files named with ``-r`` or ``-c`` in ``files`` that are not in ``have``."""
    from app.services.parsers import included_requirements

    out = [beside(path, target) for path, content in files if not path.lower().endswith((".json", ".toml"))
           for target in included_requirements(content)]
    return [p for p in dict.fromkeys(out) if p and p not in have]


class ScanRun:
    def __init__(self, scan_id: int, ctx: PipelineContext):
        self.scan_id = scan_id
        self.ctx = ctx
        self.s = ctx.settings
        self.now = ctx.clock()
        self.a = Assessor(ctx, now=self.now, progress=self._progress)
        self.warnings: List[str] = []
        self.manifests: List[Dict[str, Any]] = []
        self.locks: List[LockFile] = []
        self.included: Dict[str, str] = {}  # requirement files that are only reached through "-r" or "-c"
        self.partial = False
        self.project_id = 0
        self._last_progress = (-1, -1)

    # ------------------------------------------------------------------ db helpers
    def _db(self, fn):
        with session_scope(self.ctx.session_factory) as session:
            return fn(session)

    def _set(self, **kw) -> None:
        def w(session):
            scan = session.get(Scan, self.scan_id)
            if scan is None:  # project (and its scans) deleted while running
                return
            for k, v in kw.items():
                setattr(scan, k, v)
        self._db(w)

    def _stage(self, name: str) -> None:
        self._set(stage=name)

    def _progress(self, done: int, total: int) -> None:
        if (done, total) != self._last_progress:
            self._last_progress = (done, total)
            self._set(progress_done=done, progress_total=total)

    def _warn(self, msg: str) -> None:
        self.warnings.append(msg)

    # ------------------------------------------------------------------ entry
    async def run(self) -> None:
        self.ctx.flights.hold()
        try:
            def start(session):
                scan = session.get(Scan, self.scan_id)
                if scan is None:
                    return None
                if scan.status in ("completed", "partially_completed", "failed"):
                    return None
                scan.status = "running"
                scan.started_at = scan.started_at or self.now
                scan.error = None
                proj = session.get(Project, scan.project_id)
                return {"project_id": scan.project_id, "source_type": proj.source_type, "source_ref": proj.source_ref,
                        "input": scan.input or {}}
            info = self._db(start)
            if info is None:
                return
            self.project_id = info["project_id"]
            try:
                await self._pipeline(info)
            except ScanFailed as exc:
                self._finish("failed", error=str(exc))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - never leak details to clients
                log.exception("scan %s failed unexpectedly (%s)", self.scan_id, type(exc).__name__)
                self._finish("failed", error="The scan failed due to an internal error.")
        finally:
            self.ctx.flights.release()

    def _finish(self, status: str, error: Optional[str] = None, summary: Optional[dict] = None) -> None:
        warnings = self.warnings + self.a.warnings
        self._set(status=status, error=error, finished_at=self.ctx.clock(), warnings=warnings,
                  manifests=self.manifests, **({"summary": summary} if summary is not None else {}))

    # ------------------------------------------------------------------ pipeline
    async def _pipeline(self, info: Dict[str, Any]) -> None:
        self._stage("validating")
        files = await self._discover(info)
        self._stage("parsing")
        deps = self._parse(files)
        self._stage("resolving")
        a = self.a
        directs: List[PkgState] = []
        direct_rows: List[Dict[str, Any]] = []
        for d in deps:
            if d["skipped_reason"]:
                direct_rows.append({**d, "state": None})
                continue
            st = a.state(d["ecosystem"], d["norm"], d["name"])
            st.direct = True
            st.depth = 1
            st.constraint = d["constraint"]
            st.locked = d["locked"]
            st.dep_type = d["dep_type"]
            directs.append(st)
            direct_rows.append({**d, "state": st})
        await a.load_many(directs)
        for st in directs:
            self._resolve_direct(st)
        edges, order = await self._expand(directs)
        self._stage("collecting")
        all_states = list(a.states.values())
        await a.collect_repos(all_states)
        self._stage("vulnerabilities")
        await a.collect_vulns(all_states)
        self._stage("scoring")
        a.score_and_save(all_states)
        self._stage("reporting")
        status, summary = self._report(direct_rows, edges, directs)
        self._finish(status, summary=summary)

    # ------------------------------------------------------------------ discovering
    async def _discover(self, info: Dict[str, Any]) -> List[Tuple[str, str]]:
        from app.core.security import parse_github_repo_url
        from app.services.parsers import is_supported_manifest

        gh = self.ctx.providers.github
        if info["source_type"] == "github":
            try:
                owner, repo = parse_github_repo_url(info["source_ref"])
            except InvalidRepoURL:
                raise ScanFailed("The repository URL is not a valid GitHub repository URL.")
            self._stage("discovering")
            try:
                ref, paths = await gh.get_default_tree(owner, repo)
            except NotFound:
                raise ScanFailed("Repository not found, or it is private. Only public GitHub repositories can be scanned.")
            except RateLimited:
                raise ScanFailed("GitHub rate limit reached while reading the repository. Try again later.")
            except BadCredentials:
                raise ScanFailed(TOKEN_REJECTED)
            except ProviderError:
                raise ScanFailed("Could not read the repository from GitHub. Try again later.")
            cands = sorted((p for p in paths if is_supported_manifest(p) and _path_allowed(p)),
                           key=lambda p: (p.count("/"), p))
            if len(cands) > MAX_MANIFESTS:
                self._warn(f"Found {len(cands)} manifests; only the first {MAX_MANIFESTS} were scanned.")
                cands = cands[:MAX_MANIFESTS]
            if not cands:
                raise ScanFailed("No supported manifests found (package.json, requirements*.txt, pyproject.toml).")
            sem = asyncio.Semaphore(max(1, int(self.s.fetch_concurrency)))
            max_bytes = 1_000_000

            async def fetch(path: str):
                async with sem:
                    try:
                        return path, await gh.get_raw(owner, repo, ref, path, max_bytes=max_bytes)
                    except RateLimited:
                        self.partial = True
                        self._warn(f"GitHub rate limit reached while reading {path}.")
                    except ProviderError:
                        self.partial = True
                        self._warn(f"Could not read {path}.")
                    return path, None
            got = await asyncio.gather(*(fetch(p) for p in cands))
            files = [(p, c) for p, c in got if c is not None]
            for p, c in got:
                if c is None:
                    self.manifests.append({"path": p, "ecosystem": _eco_of(p), "dependencies": 0, "error": "could not be read"})
            if not files:
                raise ScanFailed("None of the manifests could be read from the repository.")
            await self._fetch_included(files, set(paths), fetch)

            async def fetch_lock(path: str) -> Optional[LockFile]:
                # Versions fall back to the manifest's constraints, so an unusable lock file is never fatal.
                async with sem:
                    try:
                        return parse_lock(path, await gh.get_raw(owner, repo, ref, path, max_bytes=MAX_LOCK_BYTES))
                    except (ProviderError, ManifestError) as exc:
                        self._warn(f"{path} was not used: {exc}. Versions are resolved from the manifests instead.")
                        return None
            wanted = lock_paths_for([p for p, _ in files], (p for p in paths if _path_allowed(p)))
            locks = await asyncio.gather(*(fetch_lock(p) for p in wanted[:MAX_LOCK_FILES]))
            self.locks = [lock for lock in locks if lock is not None]
            return files
        # upload
        self._stage("discovering")
        out: List[Tuple[str, str]] = []
        for f in (info["input"] or {}).get("files") or []:
            path, content = f.get("path") or "", f.get("content") or ""
            if is_supported_manifest(path):
                out.append((path, content))
            else:
                self._warn(f"{path}: unsupported file ignored.")
        if not out:
            raise ScanFailed("No supported manifests found (package.json, requirements*.txt, pyproject.toml).")
        self.locks = [LockFile.from_dict(d) for d in (info["input"] or {}).get("locks") or []]
        self.included = {f["path"]: f["content"] for f in (info["input"] or {}).get("included") or []}
        return out

    async def _fetch_included(self, files: List[Tuple[str, str]], known: set, fetch) -> None:
        """Read files that a scanned requirements file names with ``-r`` or ``-c`` but that are not manifests by name."""
        todo = files
        for _ in range(MAX_INCLUDE_DEPTH):
            wanted = included_paths(todo, {p for p, _ in files} | set(self.included))
            wanted = [p for p in wanted if p in known][:max(0, MAX_MANIFESTS - len(self.included))]
            if not wanted:
                return
            todo = [(p, c) for p, c in await asyncio.gather(*(fetch(p) for p in wanted)) if c is not None]
            self.included.update(todo)

    def _include(self, path: str, scanned: set, depth: int = 0):
        """What ``-r <target>`` in ``path`` stands for. A file that is scanned by itself adds nothing here."""
        from app.services.parsers import parse_requirements_txt

        def include(target: str) -> Optional[ParseResult]:
            full = beside(path, target)
            if full in scanned:
                return ParseResult()
            if full is None or full not in self.included or depth >= MAX_INCLUDE_DEPTH:
                return None
            return parse_requirements_txt(self.included[full], full, self._include(full, scanned | {full}, depth + 1))
        return include

    # ------------------------------------------------------------------ parsing
    def _parse(self, files: List[Tuple[str, str]]) -> List[Dict[str, Any]]:
        from app.services.parsers import parse_manifest

        merged: Dict[Tuple[str, str], Dict[str, Any]] = {}
        parsed: List[Tuple[str, ParseResult]] = []
        scanned = {p for p, _ in files}
        for path, content in files:
            try:
                parsed.append((path, parse_manifest(path, content, self._include(path, scanned))))
            except ManifestError as exc:
                self.partial = True
                self._warn(f"{path}: {exc}")
                self.manifests.append({"path": path, "ecosystem": _eco_of(path), "dependencies": 0, "error": str(exc)})
        own: Dict[Tuple[str, str], List[Optional[str]]] = {}
        for path, res in parsed:
            if res.project:
                own.setdefault((_eco_of(path), res.project), []).append(res.project_version)
        for path, res in parsed:
            for w in res.warnings:
                self._warn(f"{path}: {w}")
            eco = res.dependencies[0].ecosystem if res.dependencies else _eco_of(path)
            entry = {"path": path, "ecosystem": eco, "dependencies": len(res.dependencies), "error": None}
            self.manifests.append(entry)
            stale: List[str] = []
            for d in res.dependencies:
                version = lock = None
                if self.locks and not d.skipped_reason:
                    if d.constraint.startswith("catalog:"):
                        real, version = catalog_entry(self.locks, path, d.normalized, d.constraint)
                        d = replace(d, name=real, normalized=real)
                    found, lock, outdated = locked_version(self.locks, path, d.ecosystem, d.normalized, d.constraint)
                    version = version or found
                    if version and lock:
                        entry["lock"] = lock.path
                    elif outdated:
                        stale.append(d.name)
                if version is None and not d.skipped_reason and self._is_own(own, d):
                    d = replace(d, skipped_reason="workspace")
                self._merge(merged, d, version)
            if stale:
                names = ", ".join(stale[:5]) + (f" and {len(stale) - 5} more" if len(stale) > 5 else "")
                self._warn(f"{path}: the lock file is out of date for {names}; the manifest's constraints were used.")
        if not parsed:
            raise ScanFailed("None of the manifests could be parsed.")
        deps = sorted(merged.values(), key=lambda d: DEP_PRIORITY.get(d["dep_type"], 9))
        cap = int(self.s.max_dependencies)
        if len(deps) > cap:
            self._warn(f"{len(deps)} direct dependencies found; only the first {cap} were assessed.")
            deps = deps[:cap]
        if not deps:
            raise ScanFailed("The manifests contain no dependencies to assess.")
        return deps

    def _is_own(self, own: Dict[Tuple[str, str], List[Optional[str]]], d: ParsedDependency) -> bool:
        """Is this a folder of the scanned project? The registry may have an unrelated package of the same name."""
        if any(lock.ecosystem == d.ecosystem and d.normalized in lock.local for lock in self.locks):
            return True
        return any(v is None or allows(d.ecosystem, d.constraint, v) is not False
                   for v in own.get((d.ecosystem, d.normalized), []))

    @staticmethod
    def _merge(merged: Dict[Tuple[str, str], Dict[str, Any]], d: ParsedDependency, locked: Optional[str] = None) -> None:
        k = (d.ecosystem, d.normalized)
        cur = merged.get(k)
        if cur is None:
            merged[k] = {"ecosystem": d.ecosystem, "norm": d.normalized, "name": d.name, "constraint": d.constraint,
                         "locked": locked, "dep_type": d.dep_type, "source_files": [d.source_file],
                         "skipped_reason": d.skipped_reason}
            return
        if d.source_file not in cur["source_files"]:
            cur["source_files"].append(d.source_file)
        better_type = DEP_PRIORITY.get(d.dep_type, 9) < DEP_PRIORITY.get(cur["dep_type"], 9)
        # a usable (non-skipped) entry always beats a skipped one
        if (cur["skipped_reason"] and not d.skipped_reason) or (bool(cur["skipped_reason"]) == bool(d.skipped_reason) and better_type):
            cur.update(name=d.name, constraint=d.constraint, locked=locked, skipped_reason=d.skipped_reason)
        if better_type:
            cur["dep_type"] = d.dep_type

    # ------------------------------------------------------------------ resolving
    def _resolve_direct(self, st: PkgState) -> None:
        if not st.usable:
            return
        st.resolved = self.a.resolve(st)
        if st.resolved is None and st.constraint not in ("", "*", "latest"):
            self._warn(f"No published version of {st.display} matches '{st.constraint}'; assessing the latest release.")

    async def _expand(self, directs: List[PkgState]) -> Tuple[List[Tuple[Optional[str], str]], List[str]]:
        """Transitive expansion (prod deps only) up to ``transitive_depth`` and ``max_graph_nodes``."""
        from app.services.normalize import normalize_name
        from app.services.parsers import npm_spec

        a = self.a
        edges: List[Tuple[Optional[str], str]] = []
        seen_edges = set()

        def add_edge(p: Optional[str], c: str) -> None:
            if (p, c) not in seen_edges and p != c:
                seen_edges.add((p, c))
                edges.append((p, c))
        for st in directs:
            add_edge(None, st.key)
        max_depth = int(self.s.transitive_depth)
        budget = max(0, int(self.s.max_graph_nodes) - len(a.states))
        frontier = [s for s in directs if s.dep_type == "prod" and s.usable]
        truncated = False
        depth = 1
        while frontier and depth <= max_depth:
            next_level: Dict[str, PkgState] = {}
            parents_of: List[Tuple[PkgState, str, str]] = []
            for parent in frontier:
                deps = await a.deps_for(parent, parent.resolved)
                for name, constraint in sorted(deps.items()):
                    if parent.ecosystem == "npm":  # "string-width-cjs": "npm:string-width@^4" means string-width
                        alias, constraint, skipped = npm_spec(constraint)
                        if skipped:
                            continue
                        name = alias or name
                    try:
                        norm = normalize_name(parent.ecosystem, name)
                    except ValueError:
                        continue
                    key = pkg_key(parent.ecosystem, norm)
                    child = a.states.get(key) or next_level.get(key)
                    if child is None:
                        if budget <= 0:
                            truncated = True
                            continue
                        budget -= 1
                        child = a.state(parent.ecosystem, norm, name)
                        child.depth = depth + 1
                        child.constraint = constraint
                        child.locked = next((v for lock in self.locks if lock.ecosystem == parent.ecosystem
                                             and (v := lock.any_version(norm, constraint))), None)
                        next_level[key] = child
                    add_edge(parent.key, child.key)
            await a.load_many(list(next_level.values()))
            for child in next_level.values():
                self._resolve_direct(child)
            depth += 1
            frontier = [c for c in next_level.values() if c.usable and depth <= max_depth]
        if truncated:
            self._warn(f"Dependency graph truncated at {self.s.max_graph_nodes} packages.")
        return edges, list(a.states)

    # ------------------------------------------------------------------ reporting
    def _report(self, direct_rows: List[Dict[str, Any]], edges, directs: List[PkgState]) -> Tuple[str, dict]:
        from app.services.graph.blast_radius import ROOT, compute_blast_radius, compute_depths
        from app.services.monitoring.alerts import diff_snapshots

        a = self.a
        node_ids = list(a.states)
        pairs = [(p or ROOT, c) for p, c in edges]
        depths = compute_depths(pairs)
        blast = compute_blast_radius(node_ids, pairs)
        direct_keys = {s.key for s in directs}

        curr: Dict[str, SnapshotSummary] = {}
        summary_pkgs: Dict[str, dict] = {}
        for key, st in a.states.items():
            if st.info:
                i = st.info
                curr[key] = SnapshotSummary(classification=i["classification"], dvi=i["dvi"], deprecated=i["deprecated"],
                                            archived=i["archived"], vuln_ids=list(i["vuln_ids"]),
                                            deterioration_level=i["deterioration_level"])
                summary_pkgs[key] = dict(curr[key].__dict__)
        overall = overall_dvi((st.info["dvi"], st.info["classification"], st.info["confidence"],
                               st.info["deprecated"] or st.info["archived"] or st.info["disabled"])
                              for st in directs if st.info)
        summary = {"overall_dvi": overall, "packages": summary_pkgs, "model_version": MODEL_VERSION}
        now = self.now

        def write(session):
            session.execute(delete(ProjectDependency).where(ProjectDependency.scan_id == self.scan_id))
            session.execute(delete(DependencyEdge).where(DependencyEdge.scan_id == self.scan_id))
            for d in direct_rows:
                st = d["state"]
                if st is None:
                    session.add(ProjectDependency(
                        scan_id=self.scan_id, project_id=self.project_id, package_id=None, name=d["name"],
                        ecosystem=d["ecosystem"], constraint=d["constraint"], resolved_version=None,
                        dep_type=d["dep_type"], source_files=d["source_files"], direct=True, depth=1,
                        blast_radius=None, skipped_reason=d["skipped_reason"]))
                    continue
                session.add(ProjectDependency(
                    scan_id=self.scan_id, project_id=self.project_id, package_id=st.package_id, name=st.display,
                    ecosystem=st.ecosystem, constraint=d["constraint"], resolved_version=st.resolved,
                    dep_type=d["dep_type"], source_files=d["source_files"], direct=True, depth=1,
                    blast_radius=blast.get(st.key), skipped_reason=None, **_dep_health(st)))
            for key, st in a.states.items():
                if key in direct_keys:
                    continue
                session.add(ProjectDependency(
                    scan_id=self.scan_id, project_id=self.project_id, package_id=st.package_id, name=st.display,
                    ecosystem=st.ecosystem, constraint=st.constraint, resolved_version=st.resolved, dep_type="prod",
                    source_files=[], direct=False, depth=depths.get(key, st.depth), blast_radius=blast.get(key),
                    skipped_reason=None, **_dep_health(st)))
            for parent, child in edges:
                cp = a.states[child].package_id
                pp = a.states[parent].package_id if parent else None
                if cp is None or (parent and pp is None):
                    continue
                session.add(DependencyEdge(scan_id=self.scan_id, parent_package_id=pp, child_package_id=cp))
            prev = session.scalar(
                select(Scan).where(Scan.project_id == self.project_id, Scan.id < self.scan_id,
                                   Scan.status.in_(("completed", "partially_completed")), Scan.summary.is_not(None))
                .order_by(Scan.id.desc()).limit(1))
            alerts = []
            if prev is not None:
                prev_map = {k: SnapshotSummary(**v) for k, v in ((prev.summary or {}).get("packages") or {}).items()}
                same_model = (prev.summary or {}).get("model_version") == MODEL_VERSION
                alerts = diff_snapshots(prev_map, curr, same_model=same_model)
            for al in alerts:
                st = a.states.get(al.package)
                session.add(Notification(project_id=self.project_id, package_id=st.package_id if st else None,
                                         kind=al.kind, message=al.message, created_at=now, read=False))
        self._db(write)
        status = "partially_completed" if (a.partial or self.partial) else "completed"
        return status, summary


def _dep_health(st: PkgState) -> Dict[str, Any]:
    i = st.info or {}
    out = {k: i.get(k) for k in ("dvi", "classification", "confidence", "deterioration_level", "vulns")}
    return {**out, "locked": bool(st.locked)}


def _eco_of(path: str) -> str:
    return "npm" if path.rsplit("/", 1)[-1] == "package.json" else "pypi"


async def run_scan(scan_id: int, ctx: PipelineContext) -> None:
    await ScanRun(scan_id, ctx).run()
