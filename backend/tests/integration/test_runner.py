from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select

from app.db.models import Project, Scan
from app.db.session import session_scope
from app.workers.runner import JobRunner, SingleFlight, fetch_many


def _scan(factory, status="queued") -> int:
    with session_scope(factory) as s:
        p = Project(name="p", source_type="upload", source_ref=f"upload:{id(object())}-{status}-{asyncio.get_event_loop().time()}")
        s.add(p)
        s.flush()
        sc = Scan(project_id=p.id, status=status)
        s.add(sc)
        s.flush()
        return sc.id


class Recorder:
    def __init__(self, hold: asyncio.Event | None = None):
        self.calls = []
        self.running = 0
        self.max_running = 0
        self.hold = hold

    async def __call__(self, scan_id, ctx):
        self.calls.append(scan_id)
        self.running += 1
        self.max_running = max(self.max_running, self.running)
        try:
            if self.hold is not None:
                await self.hold.wait()
            else:
                await asyncio.sleep(0.01)
        finally:
            self.running -= 1


async def test_submit_runs_scan(settings, session_factory, providers):
    rec = Recorder()
    runner = JobRunner(settings, session_factory, providers, run=rec)
    sid = _scan(session_factory)
    assert runner.submit(sid) is True
    await runner.wait_idle(2)
    assert rec.calls == [sid]
    assert runner.active == set()


async def test_submit_is_idempotent_while_active(settings, session_factory, providers):
    gate = asyncio.Event()
    rec = Recorder(gate)
    runner = JobRunner(settings, session_factory, providers, run=rec)
    sid = _scan(session_factory)
    assert runner.submit(sid) is True
    assert runner.submit(sid) is False
    await asyncio.sleep(0.02)
    assert runner.submit(sid) is False  # running now
    gate.set()
    await runner.wait_idle(2)
    assert rec.calls == [sid]
    assert runner.submit(sid) is True  # allowed again after it finished


async def test_concurrency_limit(settings, session_factory, providers):
    settings.scan_concurrency = 2
    gate = asyncio.Event()
    rec = Recorder(gate)
    runner = JobRunner(settings, session_factory, providers, run=rec)
    ids = [_scan(session_factory) for _ in range(5)]
    for i in ids:
        runner.submit(i)
    await asyncio.sleep(0.05)
    assert rec.running == 2 and len(rec.calls) == 2
    gate.set()
    await runner.wait_idle(2)
    assert sorted(rec.calls) == sorted(ids) and rec.max_running == 2


async def test_crashing_job_does_not_kill_runner(settings, session_factory, providers):
    calls = []

    async def run(scan_id, ctx):
        calls.append(scan_id)
        if len(calls) == 1:
            raise RuntimeError("boom")

    runner = JobRunner(settings, session_factory, providers, run=run)
    a, b = _scan(session_factory), _scan(session_factory)
    runner.submit(a)
    runner.submit(b)
    await runner.wait_idle(2)
    assert calls == [a, b] and runner.active == set()


async def test_start_requeues_queued_and_running(settings, session_factory, providers):
    rec = Recorder()
    runner = JobRunner(settings, session_factory, providers, run=rec)
    q, r, done = _scan(session_factory, "queued"), _scan(session_factory, "running"), _scan(session_factory, "completed")
    await runner.start()
    await runner.wait_idle(2)
    assert sorted(rec.calls) == sorted([q, r]) and done not in rec.calls
    with session_scope(session_factory) as s:
        assert s.get(Scan, r).status == "queued"  # running scans were reset before being re-run
    await runner.stop()


async def test_stop_cancels_running_jobs(settings, session_factory, providers):
    gate = asyncio.Event()
    runner = JobRunner(settings, session_factory, providers, run=Recorder(gate))
    sid = _scan(session_factory)
    await runner.start()
    runner.submit(sid)
    await asyncio.sleep(0.02)
    await runner.stop()
    assert runner.active == set()


# ---------------------------------------------------------------- single flight
async def test_single_flight_shares_one_execution():
    sf = SingleFlight()
    n = {"c": 0}

    async def work():
        n["c"] += 1
        await asyncio.sleep(0.02)
        return n["c"]

    res = await asyncio.gather(*(sf.do("k", work) for _ in range(5)))
    assert res == [1] * 5 and n["c"] == 1
    assert await sf.do("k", work) == 2  # finished => new execution


async def test_single_flight_distinct_keys_and_errors():
    sf = SingleFlight()

    async def bad():
        await asyncio.sleep(0.01)
        raise ValueError("x")

    results = await asyncio.gather(*(sf.do("e", bad) for _ in range(3)), return_exceptions=True)
    assert all(isinstance(r, ValueError) for r in results)

    async def ok():
        return 7
    assert await sf.do("e", ok) == 7  # failures are not memoised


async def test_single_flight_caller_cancellation_does_not_cancel_others():
    sf = SingleFlight()

    async def work():
        await asyncio.sleep(0.05)
        return "done"

    t1 = asyncio.ensure_future(sf.do("k", work))
    t2 = asyncio.ensure_future(sf.do("k", work))
    await asyncio.sleep(0.01)
    t1.cancel()
    assert await t2 == "done"


async def test_single_flight_memo_while_held():
    sf = SingleFlight()
    n = {"c": 0}

    async def work():
        n["c"] += 1
        return n["c"]

    sf.hold()
    assert await sf.do("k", work) == 1
    assert await sf.do("k", work) == 1  # retained while a scan is running
    sf.release()
    assert await sf.do("k", work) == 2


async def test_fetch_many_batches_and_shares():
    sf = SingleFlight()
    batches = []

    async def batch(keys):
        batches.append(list(keys))
        await asyncio.sleep(0.02)
        return {k: k.upper() for k in keys if k != "missing"}

    a = asyncio.ensure_future(fetch_many(sf, "ns", ["a", "b", "missing"], batch))
    await asyncio.sleep(0)
    b = asyncio.ensure_future(fetch_many(sf, "ns", ["b", "c"], batch))
    ra, rb = await asyncio.gather(a, b)
    assert ra == {"a": "A", "b": "B", "missing": None}
    assert rb == {"b": "B", "c": "C"}
    assert batches == [["a", "b", "missing"], ["c"]]


async def test_fetch_many_failure_reaches_all_waiters():
    sf = SingleFlight()

    async def batch(keys):
        await asyncio.sleep(0.01)
        raise ValueError("down")

    a = asyncio.ensure_future(fetch_many(sf, "ns", ["a"], batch))
    await asyncio.sleep(0)
    b = asyncio.ensure_future(fetch_many(sf, "ns", ["a"], batch))
    ra, rb = await asyncio.gather(a, b)
    assert isinstance(ra["a"], ValueError) and isinstance(rb["a"], ValueError)


async def test_wait_idle_does_not_spin_on_finished_tasks(settings, session_factory, providers, monkeypatch):
    """A finished task stays in the set until its callback runs. gather() does not yield for finished tasks since
    Python 3.12, so wait_idle() has to, or the callback never gets its turn and the process hangs."""
    runner = JobRunner(settings, session_factory, providers)
    loop = asyncio.get_running_loop()
    finished = loop.create_future()
    finished.set_result(None)
    runner._tasks.add(finished)
    loop.call_soon(runner._tasks.discard, finished)
    calls, gather = [], asyncio.gather

    def counting(*args, **kwargs):
        calls.append(1)
        assert len(calls) < 10, "wait_idle() is spinning"  # fail instead of hanging
        return gather(*args, **kwargs)
    monkeypatch.setattr(asyncio, "gather", counting)
    await runner.wait_idle(5)
    assert not runner._tasks
