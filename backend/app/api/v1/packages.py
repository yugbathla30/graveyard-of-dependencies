from __future__ import annotations

import asyncio
import re
from datetime import timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel
from sqlalchemy import func, select

from app.db.models import AlternativeCache, HealthSnapshot, Package, Project, ProjectDependency, Scan
from app.db.session import session_scope
from app.domain import CLASSIFICATIONS, ECOSYSTEMS, health_to_dict, signals_from_dict
from app.workers.assess import Assessor, at_version, registry_url

from .common import factory_of, iso, package_row, rate_limit, require_auth

router = APIRouter(dependencies=[Depends(require_auth)])

CHECK_TIMEOUT = 30.0
ALT_TTL = timedelta(hours=24)
ALT_NOTE = ("Suggestions combine curated replacements, registry search and maintenance health. "
            "API compatibility is not verified; review each candidate before migrating.")
_NPM_NAME = re.compile(r"^(?:@[a-z0-9][a-z0-9._~-]*/)?[a-z0-9][a-z0-9._~-]*$|^[A-Za-z0-9][A-Za-z0-9._~-]*$")
_PYPI_NAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?$")


class CheckIn(BaseModel):
    ecosystem: str
    name: str


def package_detail(pkg: Package, used_by: List[Dict[str, Any]], version: Optional[str] = None) -> Dict[str, Any]:
    """Details at the latest version, or at ``version`` when a scan has already checked that one."""
    from app.services.scoring.dvi import score

    sig = dict(pkg.signals or {})
    meta = sig.pop("_registry", None) or {}
    health = pkg.health
    assessed = pkg.latest_version
    if version and version != pkg.latest_version and version in (meta.get("vulns") or {}):
        s = signals_from_dict(sig)
        at_version(s, meta, version, s.now)
        health = health_to_dict(score(s))
        assessed = version
        sig.update(vulnerabilities=meta["vulns"][version], vulns_checked=True)
    sig.pop("now", None)
    vulns = sig.get("vulnerabilities") or []
    return {
        "id": pkg.id, "ecosystem": pkg.ecosystem, "name": pkg.display_name, "description": pkg.description,
        "latest_version": pkg.latest_version, "assessed_version": assessed, "repo_url": pkg.repo_url,
        "registry_url": registry_url(pkg.ecosystem, pkg.display_name), "license": sig.get("license"),
        "health": health, "signals": sig, "vulnerabilities": vulns, "fetched_at": iso(pkg.fetched_at),
        "fetch_error": pkg.fetch_error, "partial": bool(meta.get("partial")), "used_by": used_by,
    }


def used_by(session, package_id: int) -> List[Dict[str, Any]]:
    latest = select(func.max(Scan.id)).where(Scan.status.in_(("completed", "partially_completed"))).group_by(Scan.project_id)
    q = (select(Project.id, Project.name, ProjectDependency.resolved_version, ProjectDependency.dvi)
         .join(ProjectDependency, ProjectDependency.project_id == Project.id)
         .where(ProjectDependency.package_id == package_id, ProjectDependency.scan_id.in_(latest))
         .distinct().order_by(Project.name))
    return [{"project_id": i, "name": n, "resolved_version": v, "dvi": d} for i, n, v, d in session.execute(q)]


def _valid_name(ecosystem: str, name: str) -> bool:
    if not name or len(name) > 214:
        return False
    return bool((_NPM_NAME if ecosystem == "npm" else _PYPI_NAME).match(name))


@router.post("/packages/check", dependencies=[Depends(rate_limit)])
async def check_package(body: CheckIn, request: Request) -> Dict[str, Any]:
    from app.services.normalize import normalize_name

    eco = body.ecosystem.strip().lower()
    if eco not in ECOSYSTEMS:
        raise HTTPException(400, "ecosystem must be 'npm' or 'pypi'.")
    name = body.name.strip()
    if not _valid_name(eco, name):
        raise HTTPException(400, "Invalid package name.")
    ctx = request.app.state.runner.ctx
    a = Assessor(ctx)
    st = a.state(eco, normalize_name(eco, name), name)
    st.direct = True

    async def work() -> None:
        await a.load_many([st])
        if st.usable:
            st.resolved = a.resolve(st)
        await a.assess([st])

    ctx.flights.hold()
    try:
        await asyncio.wait_for(work(), CHECK_TIMEOUT)
    except asyncio.TimeoutError:
        raise HTTPException(504, "The package check took too long. Please try again.")
    finally:
        ctx.flights.release()
    if st.not_found:
        raise HTTPException(404, f"Package '{name}' was not found on {'npm' if eco == 'npm' else 'PyPI'}.")
    if st.error:
        raise HTTPException(502, "The package registry is unavailable right now. Please try again later.")
    with session_scope(factory_of(request)) as s:
        pkg = s.get(Package, st.package_id)
        out = package_detail(pkg, used_by(s, pkg.id))
    out["warnings"] = a.warnings
    return out


@router.get("/packages")
async def leaderboard(
    request: Request,
    q: Optional[str] = Query(None, max_length=200),
    ecosystem: Optional[str] = Query(None, pattern="^(npm|pypi)$"),
    classification: Optional[str] = Query(None, pattern="^(" + "|".join(CLASSIFICATIONS) + ")$"),
    deprecated: Optional[bool] = None,
    sort: str = Query("-dvi", pattern="^-?(dvi|name|last_release)$"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
) -> Dict[str, Any]:
    cond = [Package.dvi.is_not(None)]
    if q:
        cond.append(func.lower(Package.display_name).contains(q.lower(), autoescape=True))
    if ecosystem:
        cond.append(Package.ecosystem == ecosystem)
    if classification:
        cond.append(Package.classification == classification)
    if deprecated is not None:
        flag = Package.signals["deprecated"].as_boolean()
        cond.append(flag.is_(True) if deprecated else (flag.is_(False) | flag.is_(None)))
    last_rel = Package.signals["_registry"]["last_release"].as_string()
    order = {"dvi": [Package.dvi.asc()], "-dvi": [Package.dvi.desc()], "name": [func.lower(Package.display_name).asc()],
             "-name": [func.lower(Package.display_name).desc()], "last_release": [last_rel.desc().nulls_last()],
             "-last_release": [last_rel.desc().nulls_last()]}[sort]
    with session_scope(factory_of(request)) as s:
        total = s.scalar(select(func.count()).select_from(Package).where(*cond)) or 0
        pkgs = s.scalars(select(Package).where(*cond).order_by(*order, Package.id)
                         .offset((page - 1) * page_size).limit(page_size)).all()
        items = [package_row(p) for p in pkgs]
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/packages/{package_id}")
async def get_package(package_id: int, request: Request,
                      version: Optional[str] = Query(None, max_length=100)) -> Dict[str, Any]:
    with session_scope(factory_of(request)) as s:
        pkg = s.get(Package, package_id)
        if pkg is None:
            raise HTTPException(404, "Package not found.")
        return package_detail(pkg, used_by(s, pkg.id), version)


@router.get("/packages/{package_id}/history")
async def package_history(package_id: int, request: Request) -> Dict[str, Any]:
    with session_scope(factory_of(request)) as s:
        if s.get(Package, package_id) is None:
            raise HTTPException(404, "Package not found.")
        snaps = s.scalars(select(HealthSnapshot).where(HealthSnapshot.package_id == package_id)
                          .order_by(HealthSnapshot.observed_at, HealthSnapshot.id)).all()
        return {"items": [{"observed_at": iso(x.observed_at), "dvi": x.dvi, "classification": x.classification,
                           "confidence": x.confidence, "deterioration_level": x.deterioration_level,
                           "model_version": x.model_version} for x in snaps]}


@router.get("/packages/{package_id}/alternatives")
async def package_alternatives(package_id: int, request: Request) -> Dict[str, Any]:
    ctx = request.app.state.runner.ctx
    now = ctx.clock()
    with session_scope(factory_of(request)) as s:
        pkg = s.get(Package, package_id)
        if pkg is None:
            raise HTTPException(404, "Package not found.")
        cache = s.scalar(select(AlternativeCache).where(AlternativeCache.package_id == package_id))
        if cache is not None and cache.computed_at and now - cache.computed_at < ALT_TTL:
            return {"items": cache.items or [], "computed_at": iso(cache.computed_at), "note": ALT_NOTE}
        target = {"eco": pkg.ecosystem, "norm": pkg.normalized_name, "name": pkg.display_name, "dvi": pkg.dvi,
                  "deprecated": bool((pkg.signals or {}).get("deprecated")),
                  "keywords": list((pkg.signals or {}).get("keywords") or []),
                  "description": pkg.description or ""}
    try:
        items = await asyncio.wait_for(_compute_alternatives(request, target), CHECK_TIMEOUT)
    except asyncio.TimeoutError:
        raise HTTPException(504, "Computing alternatives took too long. Please try again.")
    with session_scope(factory_of(request)) as s:
        row = s.scalar(select(AlternativeCache).where(AlternativeCache.package_id == package_id))
        if row is None:
            row = AlternativeCache(package_id=package_id)
            s.add(row)
        row.items = items
        row.computed_at = now
    return {"items": items, "computed_at": iso(now), "note": ALT_NOTE}


async def _compute_alternatives(request: Request, target: Dict[str, Any]) -> List[Dict[str, Any]]:
    from dataclasses import asdict

    from app.domain import CandidateInfo
    from app.services.alternatives.ranker import curated_for, rank_candidates
    from app.services.normalize import normalize_name

    ctx = request.app.state.runner.ctx
    eco = target["eco"]
    curated = {}
    for c in curated_for(eco, target["norm"]):
        if not c.get("name"):
            continue
        curated[normalize_name(eco, c["name"])] = (c["name"], c.get("note"))
    names: Dict[str, str] = {k: v[0] for k, v in curated.items()}
    if eco == "npm":
        for kw in target["keywords"][:3]:
            try:
                found = await ctx.providers.npm.search(kw, size=10)
            except Exception:  # noqa: BLE001 - search is best-effort
                continue
            for pk in found:
                n = pk.get("name")
                if n and len(names) < 14 and n != target["name"]:
                    try:
                        names.setdefault(normalize_name(eco, n), n)
                    except ValueError:
                        pass
    names.pop(target["norm"], None)
    if not names:
        return []
    a = Assessor(ctx)
    states = []
    for norm, display in names.items():
        st = a.state(eco, norm, display)
        st.direct = True
        states.append(st)
    ctx.flights.hold()
    try:
        await a.load_many(states)
        for st in states:
            if st.usable:
                st.resolved = a.resolve(st)
        await a.assess([st for st in states if st.usable])
    finally:
        ctx.flights.release()
    cands: List[CandidateInfo] = []
    ids: Dict[str, Any] = {}
    with session_scope(factory_of(request)) as s:
        for st in states:
            if st.package_id is None or not st.usable:
                continue
            pkg = s.get(Package, st.package_id)
            sig = pkg.signals or {}
            note = curated.get(st.norm, (None, None))[1]
            cands.append(CandidateInfo(name=pkg.display_name, ecosystem=eco, description=pkg.description or "",
                                       keywords=list(sig.get("keywords") or []), dvi=pkg.dvi,
                                       deprecated=bool(sig.get("deprecated")), curated=st.norm in curated,
                                       curated_note=note, confidence=pkg.confidence))
            ids[pkg.display_name] = (pkg.id, pkg.latest_version, pkg.classification)
    tgt = CandidateInfo(name=target["name"], ecosystem=eco, description=target["description"],
                        keywords=target["keywords"], dvi=target["dvi"], deprecated=target["deprecated"])
    out = []
    for r in rank_candidates(tgt, cands, limit=5):
        d = asdict(r)
        pid, latest, cls = ids.get(r.name, (None, None, None))
        d.update(package_id=pid, latest_version=latest, classification=cls)
        out.append(d)
    return out
