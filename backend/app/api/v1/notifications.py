from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select, update

from app.db.models import Notification
from app.db.session import session_scope

from .common import factory_of, iso, require_auth

router = APIRouter(dependencies=[Depends(require_auth)])


def _out(n: Notification) -> Dict[str, Any]:
    return {"id": n.id, "project_id": n.project_id, "package_id": n.package_id, "kind": n.kind, "message": n.message,
            "created_at": iso(n.created_at), "read": bool(n.read)}


@router.get("/notifications")
async def list_notifications(request: Request, unread: Optional[bool] = Query(None)) -> Dict[str, Any]:
    q = select(Notification).order_by(Notification.created_at.desc(), Notification.id.desc()).limit(100)
    if unread is True:
        q = q.where(Notification.read.is_(False))
    elif unread is False:
        q = q.where(Notification.read.is_(True))
    with session_scope(factory_of(request)) as s:
        return {"items": [_out(n) for n in s.scalars(q)]}


@router.post("/notifications/read-all", status_code=204)
async def read_all(request: Request) -> Response:
    with session_scope(factory_of(request)) as s:
        s.execute(update(Notification).where(Notification.read.is_(False)).values(read=True))
    return Response(status_code=204)


@router.post("/notifications/{notification_id}/read", status_code=204)
async def read_one(notification_id: int, request: Request) -> Response:
    with session_scope(factory_of(request)) as s:
        n = s.get(Notification, notification_id)
        if n is None:
            raise HTTPException(404, "Notification not found.")
        n.read = True
    return Response(status_code=204)
