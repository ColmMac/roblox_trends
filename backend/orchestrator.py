"""Runs at most one background poll at a time, on demand and on a schedule, and tracks its state.

The scheduled updater (backend.update) polls from another process; its runs are followed through
the database.
"""

import asyncio
import logging
import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal

import aiosqlite

from backend import db as database
from backend.analysis import AnalysisCache
from backend.config import Settings
from backend.ingest import run_poll
from backend.models import PollProgress, PollResult, PollRun
from backend.poll_lock import PollInProgressError, poll_in_progress
from backend.schemas import RefreshStatus, iso_utc

logger = logging.getLogger(__name__)

PollFn = Callable[..., Awaitable[PollResult]]  # same signature as ingest.run_poll

MANUAL_COOLDOWN_SECONDS = 60
FAILED_AUTO_COOLDOWN_SECONDS = 300
MONITOR_INTERVAL_SECONDS = 5

_Trigger = Literal["manual", "auto"]
_RunStatus = Literal["success", "partial", "failed"]


@dataclass(frozen=True, slots=True)
class RefreshDecision:
    started: bool
    reason: Literal["started", "already_running", "fresh", "cooldown"]
    retry_after_seconds: int | None


_STARTED = RefreshDecision(True, "started", None)
_ALREADY_RUNNING = RefreshDecision(False, "already_running", None)
_FRESH = RefreshDecision(False, "fresh", None)


class RefreshOrchestrator:
    def __init__(
        self,
        settings: Settings,
        db: aiosqlite.Connection,
        cache: AnalysisCache,
        *,
        poll: PollFn = run_poll,
        now: Callable[[], float] = time.time,
    ) -> None:
        self._settings = settings
        self._db = db
        self._cache = cache
        self._poll = poll
        self._now = now
        self._lock = asyncio.Lock()
        self._task: asyncio.Task[None] | None = None
        self._closed = False
        self._monitor: asyncio.Task[None] | None = None
        self._external: PollRun | None = None  # a poll running in another process
        self._data_version = -1

        self._last_success_at: int | None = None
        self._last_finished_at: float | None = None
        self._last_status: _RunStatus | None = None
        self._last_error: str | None = None
        self._reset_progress()

    def _reset_progress(self) -> None:
        self._trigger: _Trigger | None = None
        self._phase: Literal["discovering", "fetching"] | None = None
        self._started_at: int | None = None
        self._games_planned = 0
        self._games_done = 0

    @property
    def _running(self) -> bool:
        return self._trigger is not None

    def _is_stale(self) -> bool:
        return (
            self._last_success_at is None
            or self._now() - self._last_success_at > self._settings.stale_after_seconds
        )

    async def startup(self) -> None:
        """Close runs a previous process left open and restore the last known state."""
        await self._load_state()
        if self._last_status == "failed":
            # A restart may retry at once.
            self._last_finished_at = None

    async def _load_state(self) -> None:
        """Read the state other processes and earlier runs left in the database."""
        self._data_version = await database.data_version(self._db)
        self._external = await database.running_run(self._db)
        if self._external is not None and not poll_in_progress(self._settings.db_path):
            interrupted = await database.fail_interrupted_runs(self._db, int(self._now()))
            logger.warning("marked %d interrupted poll run(s) as failed", interrupted)
            self._external = None
        self._last_success_at = await database.latest_good_run_finished_at(self._db)
        latest = await database.latest_finished_run(self._db)
        if latest is not None:
            status, self._last_error, self._last_finished_at = latest
            self._last_status = status  # type: ignore[assignment]

    async def _sync(self) -> None:
        """Notice polls made by another process. Call with the lock held."""
        if self._running:
            return
        changed = await database.data_version(self._db) != self._data_version
        # An external poll that died changes nothing in the database, so keep checking on it.
        if changed or self._external is not None:
            await self._load_state()
        if changed:
            self._cache.invalidate()

    def start_monitor(self) -> None:
        """Keep the data current for as long as the server runs, even with no dashboard open."""
        self._monitor = asyncio.create_task(self._watch(), name="poll-monitor")

    async def _watch(self) -> None:
        while True:
            await asyncio.sleep(MONITOR_INTERVAL_SECONDS)
            try:
                await self.request_auto()
            except Exception:
                logger.exception("the update check failed")

    async def request_manual(self) -> RefreshDecision:
        async with self._lock:
            await self._sync()
            if self._running or self._external is not None:
                return _ALREADY_RUNNING
            cooldown = self._cooldown(MANUAL_COOLDOWN_SECONDS)
            if cooldown is not None:
                return cooldown
            return self._start("manual")

    async def request_auto(self) -> RefreshDecision:
        """Start a poll only if the cached data is stale."""
        async with self._lock:
            await self._sync()
            if self._running or self._external is not None:
                return _ALREADY_RUNNING
            if not self._is_stale():
                return _FRESH
            if self._last_status == "failed":
                cooldown = self._cooldown(FAILED_AUTO_COOLDOWN_SECONDS)
                if cooldown is not None:
                    return cooldown
            return self._start("auto")

    def _cooldown(self, seconds: int) -> RefreshDecision | None:
        if self._last_finished_at is None:
            return None
        remaining = self._last_finished_at + seconds - self._now()
        if remaining <= 0:
            return None
        return RefreshDecision(False, "cooldown", math.ceil(remaining))

    def _start(self, trigger: _Trigger) -> RefreshDecision:
        if self._closed:
            # Only reachable while the server is stopping.
            return _FRESH
        self._trigger = trigger
        self._phase = "discovering"
        self._started_at = int(self._now())
        self._task = asyncio.create_task(self._run(trigger), name=f"poll-{trigger}")
        return _STARTED

    async def _run(self, trigger: _Trigger) -> None:
        try:
            result = await self._poll(self._settings, trigger, on_progress=self._on_progress, now=self._now)
            self._finish(result.status, result.error)
        except PollInProgressError:
            # Another process got there first. The next sync picks up its progress.
            self._reset_progress()
        except asyncio.CancelledError:
            self._finish("failed", "cancelled")
            raise
        except Exception as exc:
            logger.exception("%s poll raised", trigger)
            self._finish("failed", f"{type(exc).__name__}: {exc}")

    def _on_progress(self, progress: PollProgress) -> None:
        self._phase = progress.phase
        self._games_planned = progress.games_planned
        self._games_done = progress.games_done
        self._cache.invalidate()

    def _finish(self, status: _RunStatus, error: str | None) -> None:
        finished_at = self._now()
        self._last_finished_at = finished_at
        self._last_status = status
        self._last_error = error
        if status != "failed":
            self._last_success_at = int(finished_at)
        self._reset_progress()
        self._cache.invalidate()

    def status(self) -> RefreshStatus:
        running, phase, trigger = self._running, self._phase, self._trigger
        planned, done, started_at = self._games_planned, self._games_done, self._started_at
        if not running and self._external is not None:
            external = self._external
            running, trigger = True, "manual" if external.trigger == "manual" else "auto"
            phase = "fetching" if external.games_planned > 0 else "discovering"
            planned, done, started_at = external.games_planned, external.snapshots_written, external.started_at
        last_success = self._last_success_at
        next_update = None if last_success is None else last_success + self._settings.stale_after_seconds
        return RefreshStatus(
            state="running" if running else "idle",
            phase=phase,
            trigger=trigger,
            games_planned=planned,
            games_done=done,
            started_at=None if started_at is None else iso_utc(started_at),
            last_success_at=None if last_success is None else iso_utc(last_success),
            next_update_at=None if next_update is None else iso_utc(next_update),
            is_stale=self._is_stale(),
            last_run_status=self._last_status,
            last_error=self._last_error,
        )

    async def shutdown(self) -> None:
        """Cancel the monitor and the running poll, if any, and wait for them to clean up."""
        if self._monitor is not None:
            self._monitor.cancel()
            await asyncio.wait([self._monitor])
        async with self._lock:
            self._closed = True
            task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        # wait() rather than await: the task's cancellation is expected, ours must still propagate.
        await asyncio.wait([task])
        # A task cancelled before its first step never reaches _finish.
        self._reset_progress()
