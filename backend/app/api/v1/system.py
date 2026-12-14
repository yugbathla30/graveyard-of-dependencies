from __future__ import annotations

from datetime import timedelta
from typing import Any, Dict

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select, text

from app.core.config import VERSION
from app.db.models import HealthSnapshot, Notification, Package, Project, Scan
from app.db.session import session_scope
from app.domain import CLASSIFICATIONS

from .common import factory_of, iso, require_auth, scan_out

public = APIRouter()
router = APIRouter(dependencies=[Depends(require_auth)])


@public.get("/health")
async def health(request: Request) -> Dict[str, Any]:
    db = "ok"
    try:
        with session_scope(factory_of(request)) as s:
            s.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001
        db = "error"
    st = request.app.state
    gh = getattr(st.providers, "github", None)
    return {"status": "ok", "version": VERSION, "db": db, "github_token": bool(getattr(gh, "has_token", False)),
            "osv_enabled": bool(st.settings.osv_enabled)}


@router.get("/overview")
async def overview(request: Request) -> Dict[str, Any]:
    now = request.app.state.runner.ctx.clock()
    with session_scope(factory_of(request)) as s:
        projects = s.scalar(select(func.count()).select_from(Project)) or 0
        packages = s.scalar(select(func.count()).select_from(Package)) or 0
        counts = {c: 0 for c in CLASSIFICATIONS}
        for cls, n in s.execute(select(Package.classification, func.count()).where(Package.classification.is_not(None))
                                .group_by(Package.classification)):
            if cls in counts:
                counts[cls] = n
        avg = s.scalar(select(func.avg(Package.dvi)).where(Package.dvi.is_not(None),
                                                           Package.classification != "insufficient_data"))
        recent = [scan_out(x) for x in s.scalars(select(Scan).order_by(Scan.id.desc()).limit(5))]
        alerts = [{"id": n.id, "project_id": n.project_id, "package_id": n.package_id, "kind": n.kind,
                   "message": n.message, "created_at": iso(n.created_at), "read": n.read}
                  for n in s.scalars(select(Notification).where(Notification.read.is_(False))
                                     .order_by(Notification.created_at.desc(), Notification.id.desc()).limit(5))]
        since = now - timedelta(days=90)
        day = func.date(HealthSnapshot.observed_at)
        trend = [{"date": str(d), "avg_dvi": round(float(a), 1)} for d, a in s.execute(
            select(day, func.avg(HealthSnapshot.dvi)).where(HealthSnapshot.observed_at >= since)
            .group_by(day).order_by(day))]
    return {"projects": projects, "packages": packages, "counts": counts,
            "avg_dvi": round(float(avg), 1) if avg is not None else None,
            "recent_scans": recent, "alerts": alerts, "trend": trend}
