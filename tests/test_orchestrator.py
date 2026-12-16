import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import aiosqlite
import httpx
import pytest

from backend import db as database
from backend import orchestrator as orchestrator_module
from backend.analysis import AnalysisCache
from backend.config import Settings
from backend.ingest import run_poll
from backend.models import GameDetail, PollProgress, PollResult
from backend.orchestrator import RefreshDecision, RefreshOrchestrator
from backend.poll_lock import PollInProgressError, poll_lock
from backend.roblox.client import RobloxClient

DAY = 86_400


class Clock:
    def __init__(self, start: float = 1_000_000) -> None:
        self.time = start

    def __call__(self) -> float:
        return self.time


class FakePoll:
    """A poll that runs until the test releases it."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.release = asyncio.Event()
        self.status = "success"
        self.error: str | None = None
        self.raises: Exception | None = None
        self.progress: PollProgress | None = None
        self.cancelled = False

    async def __call__(self, settings: Settings, trigger: str, **kwargs: object) -> PollResult:
        self.calls.append(trigger)
        if self.progress is not None:
            kwargs["on_progress"](self.progress)
        try:
            await self.release.wait()
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        if self.raises is not None:
            raise self.raises
        return PollResult(1, self.status, 0, 0, 0, 0, 0, self.error)


def detail(universe_id: int, ccu: int = 100, title: str = "Pizza Tycoon") -> GameDetail:
    return GameDetail(
        universe_id, universe_id, title, "", None, "", "", "", "", "", ccu, 10_000, 100, 500, 500
    )


async def seed(db: aiosqlite.Connection, at: int, details: list[GameDetail], status: str = "success") -> None:
    run_id = await database.create_poll_run(db, "cli", at)
    await database.write_chunk(db, run_id, at, details, {}, {})
    await database.update_poll_run(db, run_id, status=status, finished_at=at)


@pytest.fixture
async def db(tmp_path: Path) -> AsyncIterator[aiosqlite.Connection]:
    connection = await database.open_db(tmp_path / "t.db")
    yield connection
    await connection.close()


async def make(
    db: aiosqlite.Connection, clock: Clock, poll: FakePoll
) -> tuple[RefreshOrchestrator, AnalysisCache]:
    cache = AnalysisCache(db, now=clock)
    orchestrator = RefreshOrchestrator(Settings(), db, cache, poll=poll, now=clock)
    await orchestrator.startup()
    return orchestrator, cache


async def finish(orchestrator: RefreshOrchestrator, poll: FakePoll) -> None:
    poll.release.set()
    while orchestrator.status().state == "running":
        await asyncio.sleep(0)
    poll.release.clear()


async def test_ten_simultaneous_stale_requests_start_one_poll(db: aiosqlite.Connection) -> None:
    poll = FakePoll()
    orchestrator, _ = await make(db, Clock(), poll)
    decisions = await asyncio.gather(*(orchestrator.request_auto() for _ in range(10)))
    await asyncio.sleep(0)
    assert [d.reason for d in decisions].count("started") == 1
    assert [d.reason for d in decisions].count("already_running") == 9
    assert poll.calls == ["auto"]
    assert (await orchestrator.request_manual()).reason == "already_running"
    await finish(orchestrator, poll)


async def test_manual_cooldown_and_auto_freshness(db: aiosqlite.Connection) -> None:
    clock, poll = Clock(), FakePoll()
    orchestrator, _ = await make(db, clock, poll)
    assert await orchestrator.request_manual() == RefreshDecision(True, "started", None)
    running = orchestrator.status()
    assert (running.state, running.phase, running.trigger) == ("running", "discovering", "manual")
    assert running.started_at == "1970-01-12T13:46:40Z"
    await finish(orchestrator, poll)

    idle = orchestrator.status()
    assert (idle.state, idle.phase, idle.trigger, idle.started_at) == ("idle", None, None, None)
    assert (idle.last_run_status, idle.is_stale, idle.last_success_at) == ("success", False, running.started_at)
    clock.time += 18
    assert await orchestrator.request_manual() == RefreshDecision(False, "cooldown", 42)
    assert (await orchestrator.request_auto()).reason == "fresh"
    clock.time += 42
    assert (await orchestrator.request_manual()).started
    await finish(orchestrator, poll)

    clock.time += 6 * 3600
    assert (await orchestrator.request_auto()).reason == "fresh"
    clock.time += 1
    assert orchestrator.status().is_stale
    assert (await orchestrator.request_auto()).started
    await finish(orchestrator, poll)


async def test_auto_backs_off_after_a_failed_run(db: aiosqlite.Connection) -> None:
    clock, poll = Clock(), FakePoll()
    poll.status, poll.error = "failed", "boom"
    orchestrator, _ = await make(db, clock, poll)
    await orchestrator.request_auto()
    await finish(orchestrator, poll)
    status = orchestrator.status()
    assert (status.last_run_status, status.last_error, status.last_success_at) == ("failed", "boom", None)

    clock.time += 100
    assert await orchestrator.request_auto() == RefreshDecision(False, "cooldown", 200)
    assert (await orchestrator.request_manual()).started  # manual only waits 60s
    await finish(orchestrator, poll)
    clock.time += 300
    assert (await orchestrator.request_auto()).started
    await finish(orchestrator, poll)


async def test_unexpected_exception_is_recorded(db: aiosqlite.Connection) -> None:
    clock, poll = Clock(), FakePoll()
    poll.raises = RuntimeError("kaboom")
    orchestrator, _ = await make(db, clock, poll)
    await orchestrator.request_manual()
    await finish(orchestrator, poll)
    status = orchestrator.status()
    assert (status.state, status.last_run_status, status.last_error) == ("idle", "failed", "RuntimeError: kaboom")


async def test_progress_updates_status_and_invalidates_cache(db: aiosqlite.Connection) -> None:
    poll = FakePoll()
    poll.progress = PollProgress(1, "fetching", 1500, 400)
    orchestrator, cache = await make(db, Clock(), poll)
    before = await cache.get()
    await seed(db, 500, [detail(1)])
    assert await cache.get() is before

    await orchestrator.request_manual()
    await asyncio.sleep(0)
    status = orchestrator.status()
    assert (status.phase, status.games_planned, status.games_done) == ("fetching", 1500, 400)
    assert list((await cache.get()).games) == [1]
    await finish(orchestrator, poll)


async def test_startup_fails_interrupted_runs_and_restores_state(db: aiosqlite.Connection) -> None:
    clock = Clock()
    await seed(db, int(clock.time) - 100, [detail(1)])
    await database.create_poll_run(db, "auto", int(clock.time) - 50)

    orchestrator, _ = await make(db, clock, FakePoll())
    status = orchestrator.status()
    assert (status.last_run_status, status.last_error, status.is_stale) == ("failed", "interrupted", False)
    async with db.execute("SELECT status, error FROM poll_runs ORDER BY id") as cursor:
        assert [tuple(row) for row in await cursor.fetchall()] == [("success", None), ("failed", "interrupted")]


async def test_shutdown_cancels_the_running_poll(db: aiosqlite.Connection) -> None:
    poll = FakePoll()
    orchestrator, _ = await make(db, Clock(), poll)
    await orchestrator.request_manual()
    await asyncio.sleep(0)
    await asyncio.wait_for(orchestrator.shutdown(), 1)
    assert poll.cancelled
    assert orchestrator.status().state == "idle"
    assert not (await orchestrator.request_manual()).started


async def test_shutdown_before_the_task_first_runs(db: aiosqlite.Connection) -> None:
    poll = FakePoll()
    orchestrator, _ = await make(db, Clock(), poll)
    await orchestrator.request_manual()
    await asyncio.wait_for(orchestrator.shutdown(), 1)
    assert poll.calls == []
    assert orchestrator.status().state == "idle"


async def test_shutdown_during_a_real_poll_marks_the_run(tmp_path: Path) -> None:
    settings = Settings(db_path=tmp_path / "real.db")
    reached = asyncio.Event()

    async def hang(request: httpx.Request) -> httpx.Response:
        reached.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    async def poll(config: Settings, trigger: str, **kwargs: object) -> PollResult:
        async with RobloxClient(config, transport=httpx.MockTransport(hang)) as client:
            return await run_poll(config, trigger, client=client, **kwargs)

    db = await database.open_db(settings.db_path)
    try:
        orchestrator = RefreshOrchestrator(settings, db, AnalysisCache(db), poll=poll)
        await orchestrator.startup()
        await orchestrator.request_manual()
        await reached.wait()
        await asyncio.wait_for(orchestrator.shutdown(), 2)
        async with db.execute("SELECT status, error FROM poll_runs") as cursor:
            assert [tuple(row) for row in await cursor.fetchall()] == [("failed", "cancelled")]
    finally:
        await db.close()


async def test_concurrent_gets_share_one_rebuild(db: aiosqlite.Connection, monkeypatch: pytest.MonkeyPatch) -> None:
    await seed(db, 500, [detail(1)])
    loads = 0
    load_games = database.load_games

    async def counting(connection: aiosqlite.Connection) -> list:
        nonlocal loads
        loads += 1
        return await load_games(connection)

    monkeypatch.setattr(database, "load_games", counting)
    cache = AnalysisCache(db)
    results = await asyncio.gather(*(cache.get() for _ in range(5)))
    assert loads == 1
    assert all(result is results[0] for result in results)


async def test_invalidation_during_a_rebuild_triggers_another(
    db: aiosqlite.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    await seed(db, 500, [detail(1)])
    cache = AnalysisCache(db)
    load = database.load_recent_snapshots

    async def invalidating(connection: aiosqlite.Connection, since: int) -> dict:
        cache.invalidate()
        monkeypatch.setattr(database, "load_recent_snapshots", load)
        return await load(connection, since)

    monkeypatch.setattr(database, "load_recent_snapshots", invalidating)
    first = await cache.get()
    second = await cache.get()
    assert second is not first
    assert await cache.get() is second


async def test_old_games_are_listed_but_left_out_of_themes_and_gaps(db: aiosqlite.Connection) -> None:
    await seed(db, DAY, [detail(1, 5000)])
    await seed(db, 10 * DAY, [detail(2), detail(3)])
    analysis = await AnalysisCache(db).get()
    assert sorted(analysis.games) == [1, 2, 3]
    assert analysis.games[1].themes == ()
    assert analysis.games[2].themes == ("food_cooking",)
    assert [(cell.loop, cell.theme, cell.game_count) for cell in analysis.gaps.cells] == [
        ("tycoon", "food_cooking", 2)
    ]


async def test_loops_are_reclassified_only_when_the_text_changes(
    db: aiosqlite.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend import analysis as module

    calls: list[str] = []
    classify = module.classify_loops

    def counting(title: str, *rest: str) -> object:
        calls.append(title)
        return classify(title, *rest)

    monkeypatch.setattr(module, "classify_loops", counting)
    cache = AnalysisCache(db)
    await seed(db, 500, [detail(1)])
    await cache.get()
    await seed(db, 600, [detail(1, 200)])
    cache.invalidate()
    await cache.get()
    assert calls == ["Pizza Tycoon"]
    await seed(db, 700, [detail(1, title="Pizza Obby")])
    cache.invalidate()
    assert (await cache.get()).games[1].loops.primary == "obby_parkour"
    assert calls == ["Pizza Tycoon", "Pizza Obby"]


async def test_poll_by_another_process_is_followed(tmp_path: Path) -> None:
    clock, poll = Clock(), FakePoll()
    settings = Settings(db_path=tmp_path / "shared.db")
    db, other = await database.open_db(settings.db_path), await database.open_db(settings.db_path)
    try:
        cache = AnalysisCache(db, now=clock)
        orchestrator = RefreshOrchestrator(settings, db, cache, poll=poll, now=clock)
        await orchestrator.startup()
        assert (await cache.get()).games == {}
        with poll_lock(settings.db_path):
            run_id = await database.create_poll_run(other, "auto", int(clock.time))
            await database.update_poll_run(other, run_id, games_planned=10, snapshots_written=4)
            assert (await orchestrator.request_auto()).reason == "already_running"
            assert (await orchestrator.request_manual()).reason == "already_running"
            status = orchestrator.status()
            assert (status.state, status.phase, status.games_done) == ("running", "fetching", 4)
            await database.write_chunk(other, run_id, int(clock.time), [detail(1)], {}, {})
            await database.update_poll_run(other, run_id, status="success", finished_at=int(clock.time))
        assert (await orchestrator.request_auto()).reason == "fresh"
        assert orchestrator.status().state == "idle"
        assert list((await cache.get()).games) == [1]

        # One that dies leaves its row behind but not its lock.
        await database.create_poll_run(other, "auto", int(clock.time))
        assert (await orchestrator.request_auto()).reason == "fresh"
        assert orchestrator.status().last_error == "interrupted"
        assert poll.calls == []
    finally:
        await other.close()
        await db.close()


async def test_losing_the_race_for_the_lock_is_not_a_failure(db: aiosqlite.Connection) -> None:
    poll = FakePoll()
    poll.raises = PollInProgressError("busy")
    orchestrator, _ = await make(db, Clock(), poll)
    await orchestrator.request_auto()
    await finish(orchestrator, poll)
    assert orchestrator.status().last_run_status is None


async def test_monitor_polls_when_stale_without_any_request(
    db: aiosqlite.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orchestrator_module, "MONITOR_INTERVAL_SECONDS", 0)
    clock, poll = Clock(), FakePoll()
    await seed(db, int(clock.time), [detail(1)])
    orchestrator, _ = await make(db, clock, poll)
    orchestrator.start_monitor()
    await asyncio.sleep(0.1)
    assert poll.calls == []
    clock.time += 6 * 3600 + 1
    async with asyncio.timeout(2):
        while not poll.calls:
            await asyncio.sleep(0.01)
    await asyncio.wait_for(orchestrator.shutdown(), 1)
    assert poll.calls == ["auto"]
    assert poll.cancelled
