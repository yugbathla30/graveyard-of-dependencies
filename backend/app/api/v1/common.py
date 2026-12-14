"""Shared API helpers: serializers for ScanOut / ProjectOut / DependencyRow / PackageRow, auth, rate limiting."""
from __future__ import annotations

from app.services.scoring.project import overall_dvi

import hmac
from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional

from fastapi import HTTPException, Request
from sqlalchemy import func, select

from app.db.models import Package, Project, ProjectDependency, Scan
from app.domain import CLASSIFICATIONS

STAGES = ["validating", "discovering", "parsing", "resolving", "collecting", "vulnerabilities", "scoring", "reporting"]
DONE_STATUSES = ("completed", "partially_completed")


def iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() if dt else None


# ------------------------------------------------------------------ app state / deps
def settings_of(request: Request):
    return request.app.state.settings


def factory_of(request: Request):
    return request.app.state.session_factory


async def require_auth(request: Request) -> None:
    token = request.app.state.settings.api_token
    if not token:
        return
    header = request.headers.get("authorization", "")
    scheme, _, supplied = header.partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(supplied.strip().encode(), token.encode()):
        raise HTTPException(401, "Missing or invalid API token.", headers={"WWW-Authenticate": "Bearer"})


async def rate_limit(request: Request) -> None:
    limiter = request.app.state.limiter
    key = request.client.host if request.client else "unknown"
    if not limiter.allow(key):
        retry = max(1, int(limiter.retry_after(key)) + 1)
        raise HTTPException(429, "Too many requests. Please slow down.", headers={"Retry-After": str(retry)})


# ------------------------------------------------------------------ serializers
def scan_out(scan: Scan) -> Dict[str, Any]:
    return {
        "id": scan.id, "project_id": scan.project_id, "status": scan.status, "stage": scan.stage, "stages": STAGES,
        "progress": {"done": scan.progress_done or 0, "total": scan.progress_total or 0},
        "created_at": iso(scan.created_at), "started_at": iso(scan.started_at), "finished_at": iso(scan.finished_at),
        "error": scan.error, "warnings": scan.warnings or [], "manifests": scan.manifests or [],
    }


def latest_done_scan(session, project_id: int) -> Optional[Scan]:
    return session.scalar(select(Scan).where(Scan.project_id == project_id, Scan.status.in_(DONE_STATUSES))
                          .order_by(Scan.id.desc()).limit(1))


def sig_vulns(pkg: Package, version: Optional[str]) -> List[dict]:
    sig = pkg.signals or {}
    meta = sig.get("_registry") or {}
    if version and version in (meta.get("vulns") or {}):
        return meta["vulns"][version]
    return sig.get("vulnerabilities") or []


def max_date(values: Optional[Iterable[str]]) -> Optional[str]:
    vals = [v for v in (values or []) if v]
    return max(vals) if vals else None


def dependency_row(dep: ProjectDependency, pkg: Optional[Package]) -> Dict[str, Any]:
    from app.services.versions import is_outdated

    sig = (pkg.signals or {}) if pkg else {}
    latest = pkg.latest_version if pkg else None
    version = dep.resolved_version or latest
    outdated = None
    if dep.resolved_version and latest:
        try:
            outdated = is_outdated(dep.ecosystem, dep.resolved_version, latest)
        except Exception:  # noqa: BLE001
            outdated = None
    return {
        "package_id": dep.package_id, "name": dep.name, "ecosystem": dep.ecosystem, "constraint": dep.constraint or "",
        "resolved_version": dep.resolved_version, "latest_version": latest, "outdated": outdated,
        "dvi": pkg.dvi if pkg else None, "classification": pkg.classification if pkg else None,
        "confidence": pkg.confidence if pkg else None,
        "deterioration_level": pkg.deterioration_level if pkg else None,
        "last_release": max_date(sig.get("release_dates")), "last_commit": sig.get("last_commit"),
        "vuln_count": len(sig_vulns(pkg, version)) if pkg else 0,
        "deprecated": bool(sig.get("deprecated")), "archived": sig.get("repo_status") == "archived",
        "direct": bool(dep.direct), "depth": dep.depth, "blast_radius": dep.blast_radius, "dep_type": dep.dep_type,
        "source_files": dep.source_files or [], "skipped_reason": dep.skipped_reason,
    }


def package_row(pkg: Package) -> Dict[str, Any]:
    sig = pkg.signals or {}
    return {
        "id": pkg.id, "name": pkg.display_name, "ecosystem": pkg.ecosystem, "latest_version": pkg.latest_version,
        "dvi": pkg.dvi, "classification": pkg.classification, "confidence": pkg.confidence,
        "deterioration_level": pkg.deterioration_level, "deprecated": bool(sig.get("deprecated")),
        "archived": sig.get("repo_status") == "archived", "last_release": max_date(sig.get("release_dates")),
        "vuln_count": len(sig.get("vulnerabilities") or []), "fetched_at": iso(pkg.fetched_at),
    }


def deps_with_packages(session, scan_id: int) -> List[tuple]:
    q = (select(ProjectDependency, Package).outerjoin(Package, Package.id == ProjectDependency.package_id)
         .where(ProjectDependency.scan_id == scan_id).order_by(ProjectDependency.id))
    return [(d, p) for d, p in session.execute(q).all()]


def summarize(rows: List[tuple]) -> Dict[str, Any]:
    counts = {c: 0 for c in CLASSIFICATIONS}
    items = []
    for d, p in rows:
        if p is not None and p.classification in counts:
            counts[p.classification] += 1
        if d.direct and p is not None:
            sig = p.signals or {}
            items.append((p.dvi, p.classification, p.confidence,
                          bool(sig.get("deprecated")) or sig.get("repo_status") in ("archived", "disabled")))
    overall = overall_dvi(items)
    return {"overall_dvi": overall, "total": len(rows), "counts": counts}


def project_out(session, project: Project) -> Dict[str, Any]:
    last = session.scalar(select(Scan).where(Scan.project_id == project.id).order_by(Scan.id.desc()).limit(1))
    done = last if (last is not None and last.status in DONE_STATUSES) else latest_done_scan(session, project.id)
    summary = summarize(deps_with_packages(session, done.id)) if done else \
        {"overall_dvi": None, "total": 0, "counts": {c: 0 for c in CLASSIFICATIONS}}
    return {
        "id": project.id, "name": project.name, "source_type": project.source_type, "source_ref": project.source_ref,
        "created_at": iso(project.created_at), "monitor_enabled": bool(project.monitor_enabled),
        "monitor_interval_hours": project.monitor_interval_hours, "next_monitor_at": iso(project.next_monitor_at),
        "last_scan": scan_out(last) if last else None, "summary": summary,
    }


def get_project_or_404(session, project_id: int) -> Project:
    p = session.get(Project, project_id)
    if p is None:
        raise HTTPException(404, "Project not found.")
    return p


def null_last_sort(rows: list, key, reverse: bool) -> list:
    """Sort with None values always last."""
    present = [r for r in rows if key(r) is not None]
    missing = [r for r in rows if key(r) is None]
    present.sort(key=key, reverse=reverse)
    return present + missing
