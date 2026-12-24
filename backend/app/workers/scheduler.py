"""Monitoring loop: periodically re-scans projects that have monitoring enabled."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Callable, Optional

from sqlalchemy import null, select

from app.db.models import Project, Scan
from app.db.session import session_scope

log = logging.getLogger("graveyard.scheduler")


def create_scan_for_project(session, project: Project, now: datetime) -> Scan:
    """New queued scan for ``project``; uploads reuse the most recent stored input.

    The input moves to the new scan instead of being copied. Only the newest scan needs it, and with daily
    monitoring every copy of the manifests and lock files would stay in the database for good."""
    scan_input = None
    if project.source_type == "upload":
        prev = session.scalar(select(Scan).where(Scan.project_id == project.id, Scan.input.is_not(None))
                              .order_by(Scan.id.desc()).limit(1))
        if prev is not None:
            scan_input = prev.input
            if prev.status in ("completed", "partially_completed", "failed"):
                prev.input = null()  # SQL NULL: a plain None would be stored as the JSON value null
    scan = Scan(project_id=project.id, status="queued", created_at=now, input=scan_input)
    session.add(scan)
    session.flush()
    return scan


class Scheduler:
    def __init__(self, settings, session_factory, runner, clock: Optional[Callable[[], datetime]] = None):
        self.settings = settings
        self.session_factory = session_factory
        self.runner = runner
        self.clock = clock or (lambda: datetime.now(timezone.utc))
        self._task: Optional["asyncio.Task[None]"] = None

    def tick(self) -> int:
        """Queue scans for due projects. Returns the number of scans created."""
        now = self.clock()
        ids = []
        with session_scope(self.session_factory) as s:
            due = s.scalars(select(Project).where(
                Project.monitor_enabled.is_(True), Project.next_monitor_at.is_not(None), Project.next_monitor_at <= now))
            for p in due:
                active = s.scalar(select(Scan.id).where(Scan.project_id == p.id, Scan.status.in_(("queued", "running"))).limit(1))
                interval = timedelta(hours=max(1, int(p.monitor_interval_hours or 24)))
                nxt = p.next_monitor_at
                while nxt <= now:  # skip missed periods instead of queueing a burst
                    nxt += interval
                p.next_monitor_at = nxt
                if active is None:
                    ids.append(create_scan_for_project(s, p, now).id)
        for sid in ids:
            self.runner.submit(sid)
        return len(ids)

    async def _loop(self) -> None:
        while True:
            try:
                self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("monitor tick failed")
            await asyncio.sleep(float(self.settings.monitor_poll_seconds))

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.get_running_loop().create_task(self._loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
