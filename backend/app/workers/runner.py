"""In-process job runner and single-flight helper."""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Awaitable, Callable, Dict, Hashable, Optional, Set

from sqlalchemy import select, update

from app.db.models import Scan

log = logging.getLogger("graveyard.runner")


class SingleFlight:
    """Share one execution among concurrent callers with the same key.

    ``hold()``/``release()`` bracket a period (e.g. while any scan runs) during which *completed* successful
    results stay available, so overlapping scans never refetch what a sibling scan just fetched. Failures are
    never memoised. Entries also expire after ``max_age`` seconds.
    """

    def __init__(self, max_age: float = 300.0, clock: Callable[[], float] = time.monotonic):
        self._flights: Dict[Hashable, "asyncio.Future[Any]"] = {}
        self._born: Dict[Hashable, float] = {}
        self._holds = 0
        self._max_age = max_age
        self._clock = clock

    # ---- retention window
    def hold(self) -> None:
        self._holds += 1

    def release(self) -> None:
        self._holds = max(0, self._holds - 1)
        if self._holds == 0:
            for k in [k for k, f in self._flights.items() if f.done()]:
                self._drop(k)

    def _drop(self, key: Hashable) -> None:
        self._flights.pop(key, None)
        self._born.pop(key, None)

    # ---- primitives (also used for batched fetches)
    def peek(self, key: Hashable) -> Optional["asyncio.Future[Any]"]:
        f = self._flights.get(key)
        if f is None:
            return None
        if f.done():
            stale = self._clock() - self._born.get(key, 0) > self._max_age
            if f.cancelled() or f.exception() is not None or self._holds == 0 or stale:
                self._drop(key)
                return None
        return f

    def claim(self, key: Hashable) -> "asyncio.Future[Any]":
        f = asyncio.get_running_loop().create_future()
        self._flights[key] = f
        self._born[key] = self._clock()
        f.add_done_callback(lambda fut, k=key: self._on_done(k, fut))
        return f

    def _on_done(self, key: Hashable, fut: "asyncio.Future[Any]") -> None:
        failed = fut.cancelled() or fut.exception() is not None  # also marks the exception retrieved
        if (failed or self._holds == 0) and self._flights.get(key) is fut:
            self._drop(key)

    def resolve(self, key: Hashable, value: Any) -> None:
        f = self._flights.get(key)
        if f is not None and not f.done():
            f.set_result(value)

    def fail(self, key: Hashable, exc: BaseException) -> None:
        f = self._flights.get(key)
        if f is not None and not f.done():
            f.set_exception(exc)

    # ---- simple API
    async def do(self, key: Hashable, coro_factory: Callable[[], Awaitable[Any]]) -> Any:
        f = self.peek(key)
        if f is None:
            f = asyncio.ensure_future(coro_factory())
            self._flights[key] = f
            self._born[key] = self._clock()
            f.add_done_callback(lambda fut, k=key: self._on_done(k, fut))
        return await asyncio.shield(f)


async def fetch_many(sf: SingleFlight, namespace: str, keys, batch_fn) -> Dict[Any, Any]:
    """Batched single-flight. ``batch_fn(list_of_keys) -> dict`` is called once for the keys nobody else is already
    fetching. Returns ``{key: value | Exception}``; keys missing from the batch result map to ``None``."""
    waiting: Dict[Any, "asyncio.Future[Any]"] = {}
    mine = []
    for k in dict.fromkeys(keys):
        f = sf.peek((namespace, k))
        if f is None:
            f = sf.claim((namespace, k))
            mine.append(k)
        waiting[k] = f
    if mine:
        try:
            res = await batch_fn(mine)
        except asyncio.CancelledError:
            for k in mine:
                sf.fail((namespace, k), asyncio.CancelledError())
            raise
        except Exception as exc:  # noqa: BLE001 - surfaced to every waiter
            for k in mine:
                sf.fail((namespace, k), exc)
        else:
            for k in mine:
                sf.resolve((namespace, k), res.get(k))
    out: Dict[Any, Any] = {}
    for k, f in waiting.items():
        try:
            out[k] = await asyncio.shield(f)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            out[k] = exc
    return out


class JobRunner:
    def __init__(self, settings, session_factory, providers, *, run: Optional[Callable[..., Awaitable[None]]] = None,
                 ctx: Any = None):
        from .pipeline import PipelineContext, run_scan

        self.settings = settings
        self.session_factory = session_factory
        self.providers = providers
        self.ctx = ctx or PipelineContext(settings=settings, session_factory=session_factory, providers=providers)
        self._run = run or run_scan
        self._sem = asyncio.Semaphore(max(1, int(settings.scan_concurrency)))
        self._active: Set[int] = set()
        self._tasks: Set["asyncio.Task[None]"] = set()
        self._started = False

    @property
    def active(self) -> Set[int]:
        return set(self._active)

    async def start(self) -> None:
        if self._started:
            return
        self._started = True
        with self.session_factory() as s:
            s.execute(update(Scan).where(Scan.status == "running").values(status="queued", stage=None))
            s.commit()
            ids = list(s.scalars(select(Scan.id).where(Scan.status == "queued").order_by(Scan.id)))
        for sid in ids:
            self.submit(sid)

    async def stop(self) -> None:
        self._started = False
        tasks = list(self._tasks)
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._active.clear()

    def submit(self, scan_id: int) -> bool:
        """Queue a scan. Returns False (and does nothing) when it is already queued or running."""
        if scan_id in self._active:
            return False
        self._active.add(scan_id)
        task = asyncio.get_running_loop().create_task(self._job(scan_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return True

    async def _job(self, scan_id: int) -> None:
        try:
            async with self._sem:
                await self._run(scan_id, self.ctx)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - run_scan never raises; this is a last resort
            log.exception("scan %s crashed", scan_id)
        finally:
            self._active.discard(scan_id)

    async def wait_idle(self, timeout: Optional[float] = None) -> None:
        """Wait until nothing is queued or running (used by tests and the CLI)."""
        async def _wait() -> None:
            while self._tasks:
                await asyncio.gather(*list(self._tasks), return_exceptions=True)
                # When every task has already finished, gather() returns without yielding (Python 3.12+). Yield here,
                # so the callbacks that empty the set can run; otherwise this loop would block the process for good.
                await asyncio.sleep(0)
        await asyncio.wait_for(_wait(), timeout)
