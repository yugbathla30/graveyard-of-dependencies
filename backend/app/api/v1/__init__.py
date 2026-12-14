from __future__ import annotations

from fastapi import APIRouter

from . import notifications, packages, projects, scans, system

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(system.public)
api_router.include_router(system.router)
api_router.include_router(projects.router)
api_router.include_router(scans.router)
api_router.include_router(packages.router)
api_router.include_router(notifications.router)

__all__ = ["api_router"]
