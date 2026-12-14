from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.db.models import Project, Scan
from app.db.session import session_scope
from app.workers.scheduler import Scheduler

NOW = datetime(2025, 6, 1, 12, tzinfo=timezone.utc)


class FakeRunner:
    def __init__(self):
        self.submitted = []

    def submit(self, sid):
        self.submitted.append(sid)
        return True


def _project(factory, **kw):
    with session_scope(factory) as s:
        p = Project(name="p", source_type=kw.pop("source_type", "github"), source_ref=kw.pop("ref", "https://github.com/o/r"), **kw)
        s.add(p)
        s.flush()
        return p.id


def test_due_projects_get_scans_and_next_run_advances(settings, session_factory):
    due = _project(session_factory, monitor_enabled=True, monitor_interval_hours=6, next_monitor_at=NOW - timedelta(hours=1))
    later = _project(session_factory, ref="https://github.com/o/later", monitor_enabled=True,
                     next_monitor_at=NOW + timedelta(hours=1))
    off = _project(session_factory, ref="https://github.com/o/off", monitor_enabled=False, next_monitor_at=NOW - timedelta(hours=1))
    runner = FakeRunner()
    sch = Scheduler(settings, session_factory, runner, clock=lambda: NOW)
    assert sch.tick() == 1
    with session_scope(session_factory) as s:
        scans = s.scalars(select(Scan)).all()
        assert [x.project_id for x in scans] == [due] and scans[0].status == "queued"
        assert s.get(Project, due).next_monitor_at == NOW + timedelta(hours=5)
        assert s.get(Project, later).next_monitor_at == NOW + timedelta(hours=1)
    assert runner.submitted == [scans[0].id]
    assert sch.tick() == 0  # not due any more
    assert off  # untouched


def test_missed_periods_do_not_burst_and_active_scan_is_not_duplicated(settings, session_factory):
    pid = _project(session_factory, monitor_enabled=True, monitor_interval_hours=1, next_monitor_at=NOW - timedelta(hours=10))
    with session_scope(session_factory) as s:
        s.add(Scan(project_id=pid, status="running"))
    runner = FakeRunner()
    sch = Scheduler(settings, session_factory, runner, clock=lambda: NOW)
    assert sch.tick() == 0
    with session_scope(session_factory) as s:
        assert s.get(Project, pid).next_monitor_at > NOW


def test_upload_projects_reuse_stored_input(settings, session_factory):
    pid = _project(session_factory, source_type="upload", ref="upload:x", monitor_enabled=True,
                   next_monitor_at=NOW - timedelta(minutes=1))
    with session_scope(session_factory) as s:
        s.add(Scan(project_id=pid, status="completed", input={"files": [{"path": "package.json", "content": "{}"}]}))
    runner = FakeRunner()
    Scheduler(settings, session_factory, runner, clock=lambda: NOW).tick()
    with session_scope(session_factory) as s:
        newest = s.scalars(select(Scan).order_by(Scan.id.desc())).first()
        assert newest.status == "queued" and newest.input["files"][0]["path"] == "package.json"


async def test_start_stop_loop(settings, session_factory):
    settings.monitor_poll_seconds = 0.01
    pid = _project(session_factory, monitor_enabled=True, next_monitor_at=datetime.now(timezone.utc) - timedelta(minutes=1))
    runner = FakeRunner()
    sch = Scheduler(settings, session_factory, runner)
    await sch.start()
    import asyncio
    await asyncio.sleep(0.1)
    await sch.stop()
    assert len(runner.submitted) == 1 and pid
