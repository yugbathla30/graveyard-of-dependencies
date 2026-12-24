from __future__ import annotations

import re
import uuid
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from starlette.datastructures import UploadFile

from app.core.security import parse_github_repo_url
from app.db.models import DependencyEdge, Package, Project, ProjectDependency, Scan
from app.db.session import session_scope
from app.domain import CLASSIFICATIONS, ECOSYSTEMS, DEP_TYPES, InvalidRepoURL, ManifestError
from app.services.parsers.locks import MAX_LOCK_BYTES, is_lock_file, parse_lock
from app.workers.scheduler import create_scan_for_project

from .common import (DONE_STATUSES, dep_health, dependency_row, deps_with_packages, factory_of, get_project_or_404, iso,
                     latest_done_scan, null_last_sort, project_out, rate_limit, require_auth, scan_out, summarize)
from .report import build_report, to_markdown

router = APIRouter(dependencies=[Depends(require_auth)])

SORTS = {"name", "-name", "dvi", "-dvi", "blast_radius", "-blast_radius", "last_release", "-last_release",
         "confidence", "-confidence"}


def _accepted(scan: Scan) -> Dict[str, Any]:
    return {"scan_id": scan.id, "project_id": scan.project_id, "status": scan.status}


def _queue(request: Request, session, project: Project) -> Scan:
    """Create (or reuse an already queued/running) scan and submit it."""
    active = session.scalar(select(Scan).where(Scan.project_id == project.id, Scan.status.in_(("queued", "running")))
                            .order_by(Scan.id.desc()).limit(1))
    return active or create_scan_for_project(session, project, request.app.state.runner.ctx.clock())


async def _read_upload(request: Request) -> Dict[str, Any]:
    st = request.app.state.settings
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > st.max_upload_bytes * st.max_files + MAX_LOCK_BYTES + 65536:
        raise HTTPException(413, "Upload too large.")
    try:
        form = await request.form(max_files=1000, max_fields=50)
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001 - malformed multipart body
        raise HTTPException(400, "Malformed multipart request.")
    uploads = [v for v in form.getlist("files") + form.getlist("files[]") if isinstance(v, UploadFile)]
    if not uploads:
        raise HTTPException(422, "Provide 'repo_url' (a GitHub repository URL) or upload manifest files.")
    if len(uploads) > st.max_files:
        raise HTTPException(413, f"Too many files (maximum {st.max_files}).")
    from app.services.parsers import is_supported_manifest, parse_manifest

    files: List[Dict[str, str]] = []
    locks: List[Dict[str, Any]] = []
    for up in uploads:
        fname = (up.filename or "").replace("\\", "/")
        path = fname.rsplit("/", 1)[-1] if "/" in fname else fname
        lock = is_lock_file(path)
        if not path or not (lock or is_supported_manifest(path)):
            raise HTTPException(415, f"Unsupported file '{path[:80]}'. Upload package.json, requirements*.txt or "
                                     "pyproject.toml, with their lock file if you have one.")
        limit = max(st.max_upload_bytes, MAX_LOCK_BYTES) if lock else st.max_upload_bytes
        data = await up.read(limit + 1)
        if len(data) > limit:
            raise HTTPException(413, f"'{path[:80]}' is larger than {limit} bytes.")
        try:
            content = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise HTTPException(400, f"'{path[:80]}' is not valid UTF-8 text.")
        if lock:
            try:  # only names and versions are kept
                locks.append(parse_lock(path, content).to_dict())
            except ManifestError as exc:
                raise HTTPException(400, f"{path[:80]}: {exc}"[:300])
        else:
            files.append({"path": path, "content": content})
    if not files:
        raise HTTPException(400, "A lock file lists every installed package but not which ones you chose. "
                                 "Upload it together with package.json or pyproject.toml.")
    errors = []
    for f in files:
        try:
            parse_manifest(f["path"], f["content"])
        except ManifestError as exc:
            errors.append(f"{f['path']}: {exc}")
    if len(errors) == len(files):
        raise HTTPException(400, "No supported manifest could be read: " + "; ".join(errors)[:300])
    name = form.get("name")
    name = name.strip() if isinstance(name, str) else ""
    return {"files": files, "locks": locks, "name": name or files[0]["path"]}


@router.post("/projects/scan", status_code=202, dependencies=[Depends(rate_limit)])
async def scan_project(request: Request) -> Dict[str, Any]:
    ctype = request.headers.get("content-type", "").lower()
    runner = request.app.state.runner
    now = runner.ctx.clock()
    if ctype.startswith("multipart/form-data"):
        up = await _read_upload(request)
        with session_scope(factory_of(request)) as s:
            project = Project(name=up["name"][:200], source_type="upload", source_ref="upload:" + uuid.uuid4().hex,
                              created_at=now)
            s.add(project)
            s.flush()
            scan = Scan(project_id=project.id, status="queued", created_at=now, input={"files": up["files"], "locks": up["locks"]})
            s.add(scan)
            s.flush()
            out = _accepted(scan)
    elif ctype.startswith("application/json"):
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(422, "Request body must be valid JSON.")
        if not isinstance(body, dict) or not isinstance(body.get("repo_url"), str) or not body["repo_url"].strip():
            raise HTTPException(422, "Provide 'repo_url' (a GitHub repository URL) or upload manifest files.")
        name = body.get("name")
        if name is not None and not isinstance(name, str):
            raise HTTPException(422, "'name' must be a string.")
        try:
            owner, repo = parse_github_repo_url(body["repo_url"].strip())
        except InvalidRepoURL as exc:
            raise HTTPException(400, f"Invalid GitHub repository URL: {exc}"[:300])
        ref = f"https://github.com/{owner}/{repo}".lower()
        with session_scope(factory_of(request)) as s:
            project = s.scalar(select(Project).where(Project.source_type == "github", Project.source_ref == ref))
            if project is None:
                project = Project(name=((name or "").strip() or f"{owner}/{repo}")[:200], source_type="github",
                                  source_ref=ref, created_at=now)
                s.add(project)
                s.flush()
            elif name and name.strip():
                project.name = name.strip()[:200]
            scan = _queue(request, s, project)
            out = _accepted(scan)
    else:
        raise HTTPException(422, "Provide 'repo_url' (a GitHub repository URL) or upload manifest files.")
    runner.submit(out["scan_id"])
    return out


@router.post("/projects/{project_id}/rescan", status_code=202, dependencies=[Depends(rate_limit)])
async def rescan(project_id: int, request: Request) -> Dict[str, Any]:
    with session_scope(factory_of(request)) as s:
        project = get_project_or_404(s, project_id)
        scan = _queue(request, s, project)
        out = _accepted(scan)
    request.app.state.runner.submit(out["scan_id"])
    return out


@router.get("/projects")
async def list_projects(request: Request) -> Dict[str, Any]:
    with session_scope(factory_of(request)) as s:
        projects = s.scalars(select(Project).order_by(Project.created_at.desc(), Project.id.desc())).all()
        return {"items": [project_out(s, p) for p in projects]}


@router.get("/projects/{project_id}")
async def get_project(project_id: int, request: Request) -> Dict[str, Any]:
    with session_scope(factory_of(request)) as s:
        p = get_project_or_404(s, project_id)
        out = project_out(s, p)
        out["scans"] = [scan_out(x) for x in s.scalars(select(Scan).where(Scan.project_id == p.id)
                                                       .order_by(Scan.id.desc()).limit(20))]
        return out


@router.delete("/projects/{project_id}", status_code=204)
async def delete_project(project_id: int, request: Request) -> Response:
    with session_scope(factory_of(request)) as s:
        s.delete(get_project_or_404(s, project_id))
    return Response(status_code=204)


# ------------------------------------------------------------------ health
def compute_health(session, project: Project) -> Dict[str, Any]:
    from app.services.scoring.dvi import classify

    scan = latest_done_scan(session, project.id)
    if scan is None:
        raise HTTPException(409, "No completed scan yet for this project.")
    rows = deps_with_packages(session, scan.id)
    summ = summarize(rows)
    packages = [(d, p) for d, p in rows if p is not None]
    direct = [d for d, _ in rows if d.direct]
    confs = [c for c in (dep_health(d, p)[2] for d, p in packages if d.direct) if c is not None]
    pkg_rows = [dependency_row(d, p) for d, p in rows]
    n = len(packages)

    registry = sum(1 for _, p in packages if p.signals and not p.fetch_error and p.health)
    repository = sum(1 for _, p in packages if (p.signals or {}).get("repo_status") is not None)
    vchecked = sum(1 for d, p in packages
                   if (d.vulns is not None if d.dvi is not None else (p.signals or {}).get("vulns_checked")))
    direct_scored = [r for r in pkg_rows if r["direct"] and r["dvi"] is not None]
    top = sorted(direct_scored, key=lambda r: (r["dvi"], r["name"]))[:5]
    history = []
    for sc in session.scalars(select(Scan).where(Scan.project_id == project.id, Scan.status.in_(DONE_STATUSES))
                              .order_by(Scan.id.desc()).limit(30)):
        history.append({"scan_id": sc.id, "finished_at": iso(sc.finished_at),
                        "overall_dvi": (sc.summary or {}).get("overall_dvi"),
                        # Scans made before this was recorded all used the first model.
                        "model_version": (sc.summary or {}).get("model_version") or "dvi-1.0"})
    history.reverse()
    return {
        "project_id": project.id, "scan_id": scan.id, "overall_dvi": summ["overall_dvi"],
        "classification": classify(summ["overall_dvi"]) if summ["overall_dvi"] is not None else None,
        "counts": summ["counts"], "total": len(rows), "direct": len(direct), "transitive": len(rows) - len(direct),
        "vulnerable": sum(1 for r in pkg_rows if r["vuln_count"] > 0),
        "deprecated": sum(1 for r in pkg_rows if r["deprecated"]),
        "archived": sum(1 for r in pkg_rows if r["archived"]),
        "confidence_avg": round(sum(confs) / len(confs)) if confs else None,
        "coverage": {"registry": registry, "repository": repository, "vulnerabilities_checked": vchecked},
        "top_risks": top, "history": history,
    }


@router.get("/projects/{project_id}/health")
async def project_health(project_id: int, request: Request) -> Dict[str, Any]:
    with session_scope(factory_of(request)) as s:
        return compute_health(s, get_project_or_404(s, project_id))


# ------------------------------------------------------------------ dependencies
@router.get("/projects/{project_id}/dependencies")
async def project_dependencies(
    project_id: int, request: Request,
    q: Optional[str] = Query(None, max_length=200),
    ecosystem: Optional[str] = Query(None, pattern="^(npm|pypi)$"),
    classification: Optional[str] = Query(None, pattern="^(" + "|".join(CLASSIFICATIONS) + ")$"),
    direct: Optional[bool] = None,
    dep_type: Optional[str] = Query(None, pattern="^(" + "|".join(DEP_TYPES) + ")$"),
    sort: str = "dvi",
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
) -> Dict[str, Any]:
    if sort not in SORTS:
        raise HTTPException(422, f"Invalid sort '{sort[:30]}'. Allowed: {', '.join(sorted(SORTS))}.")
    with session_scope(factory_of(request)) as s:
        get_project_or_404(s, project_id)
        scan = latest_done_scan(s, project_id)
        rows = [dependency_row(d, p) for d, p in deps_with_packages(s, scan.id)] if scan else []
    if q:
        ql = q.lower()
        rows = [r for r in rows if ql in r["name"].lower()]
    if ecosystem:
        rows = [r for r in rows if r["ecosystem"] == ecosystem]
    if classification:
        rows = [r for r in rows if r["classification"] == classification]
    if direct is not None:
        rows = [r for r in rows if r["direct"] is direct]
    if dep_type:
        rows = [r for r in rows if r["dep_type"] == dep_type]
    rev = sort.startswith("-")
    field = sort.lstrip("-")
    if field == "name":
        rows.sort(key=lambda r: r["name"].lower(), reverse=rev)
    else:
        rows = null_last_sort(sorted(rows, key=lambda r: r["name"].lower()), lambda r: r[field], rev)
    total = len(rows)
    start = (page - 1) * page_size
    return {"items": rows[start:start + page_size], "total": total, "page": page, "page_size": page_size}


# ------------------------------------------------------------------ graph
@router.get("/projects/{project_id}/graph")
async def project_graph(project_id: int, request: Request, max_nodes: Optional[int] = Query(None, ge=1, le=1000),
                        classification: Optional[str] = Query(None, pattern="^(" + "|".join(CLASSIFICATIONS) + ")$")
                        ) -> Dict[str, Any]:
    from app.services.graph.blast_radius import ROOT, truncate_graph

    st = request.app.state.settings
    limit = max_nodes or st.max_graph_nodes
    with session_scope(factory_of(request)) as s:
        get_project_or_404(s, project_id)
        scan = latest_done_scan(s, project_id)
        if scan is None:
            return {"nodes": [{"id": "root", "package_id": None, "label": "root", "ecosystem": None, "classification": None, "dvi": None,
                               "direct": False, "depth": 0, "blast_radius": None}], "edges": [], "truncated": False,
                    "depth_limit": st.transitive_depth + 1}
        info = {}
        for d, p in deps_with_packages(s, scan.id):
            if d.package_id is None:
                continue
            dvi, node_class, _, _ = dep_health(d, p)
            info[d.package_id] = {"id": str(d.package_id), "package_id": d.package_id, "label": d.name, "ecosystem": d.ecosystem,
                                  "classification": node_class, "dvi": dvi, "resolved_version": d.resolved_version,
                                  "direct": bool(d.direct), "depth": d.depth, "blast_radius": d.blast_radius}
        edges = [(str(e.parent_package_id) if e.parent_package_id is not None else ROOT, str(e.child_package_id))
                 for e in s.scalars(select(DependencyEdge).where(DependencyEdge.scan_id == scan.id))
                 if e.child_package_id in info]
    nodes = {n["id"]: n for n in info.values()}
    edges = [(a, b) for a, b in edges if (a == ROOT or a in nodes) and b in nodes]
    if classification:
        keep = {i for i, n in nodes.items() if n["classification"] == classification}
        parents: Dict[str, set] = {}
        for a, b in edges:
            parents.setdefault(b, set()).add(a)
        stack = list(keep)
        while stack:  # keep ancestors of matching nodes
            cur = stack.pop()
            for par in parents.get(cur, ()):
                if par != ROOT and par not in keep:
                    keep.add(par)
                    stack.append(par)
        nodes = {i: n for i, n in nodes.items() if i in keep}
        edges = [(a, b) for a, b in edges if (a == ROOT or a in keep) and b in keep]
    kept, kept_edges, truncated = truncate_graph(list(nodes), edges, limit)
    out_nodes = [{"id": "root", "package_id": None, "label": "root", "ecosystem": None, "classification": None, "dvi": None,
                  "direct": False, "depth": 0, "blast_radius": None}] + [nodes[i] for i in kept]
    return {"nodes": out_nodes,
            "edges": [{"source": "root" if a == ROOT else a, "target": b} for a, b in kept_edges],
            "truncated": bool(truncated), "depth_limit": st.transitive_depth + 1}


# ------------------------------------------------------------------ report
@router.get("/projects/{project_id}/report")
async def project_report(project_id: int, request: Request, format: str = Query("md", pattern="^(md|json)$")):
    now = request.app.state.runner.ctx.clock()
    with session_scope(factory_of(request)) as s:
        project = get_project_or_404(s, project_id)
        health = compute_health(s, project)
        scan = s.get(Scan, health["scan_id"])
        rows = [dependency_row(d, p) for d, p in deps_with_packages(s, scan.id)]
        rows.sort(key=lambda r: (not r["direct"], r["dvi"] is None, r["dvi"] if r["dvi"] is not None else 0, r["name"].lower()))
        report = build_report({"id": project.id, "name": project.name, "source_type": project.source_type,
                               "source_ref": project.source_ref}, scan_out(scan), health, rows, now)
        slug = re.sub(r"[^a-z0-9]+", "-", project.name.lower()).strip("-")[:60] or "project"
    fname = f"graveyard-{slug}-{now.strftime('%Y%m%d')}.{format}"
    headers = {"Content-Disposition": f'attachment; filename="{fname}"'}
    if format == "json":
        return JSONResponse(report, headers=headers)
    return Response(to_markdown(report), media_type="text/markdown; charset=utf-8", headers=headers)


# ------------------------------------------------------------------ monitoring
class MonitorIn(BaseModel):
    interval_hours: int = Field(24, ge=1, le=168)


@router.post("/projects/{project_id}/monitor")
async def enable_monitor(project_id: int, request: Request, body: Optional[MonitorIn] = None) -> Dict[str, Any]:
    from datetime import timedelta

    hours = body.interval_hours if body else 24
    now = request.app.state.runner.ctx.clock()
    with session_scope(factory_of(request)) as s:
        p = get_project_or_404(s, project_id)
        p.monitor_enabled = True
        p.monitor_interval_hours = hours
        p.next_monitor_at = now + timedelta(hours=hours)
        return {"monitor_enabled": True, "interval_hours": hours, "next_run_at": iso(p.next_monitor_at)}


@router.delete("/projects/{project_id}/monitor")
async def disable_monitor(project_id: int, request: Request) -> Dict[str, Any]:
    with session_scope(factory_of(request)) as s:
        p = get_project_or_404(s, project_id)
        p.monitor_enabled = False
        p.next_monitor_at = None
    return {"monitor_enabled": False}
