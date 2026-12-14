from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Request

from app.db.models import Scan
from app.db.session import session_scope

from .common import factory_of, require_auth, scan_out

router = APIRouter(dependencies=[Depends(require_auth)])


@router.get("/scans/{scan_id}")
async def get_scan(scan_id: int, request: Request) -> Dict[str, Any]:
    with session_scope(factory_of(request)) as s:
        scan = s.get(Scan, scan_id)
        if scan is None:
            raise HTTPException(404, "Scan not found.")
        return scan_out(scan)
