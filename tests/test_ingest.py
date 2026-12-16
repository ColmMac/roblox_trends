import asyncio
import sqlite3
from pathlib import Path

import httpx
import pytest

from backend import db as database
from backend.config import Settings
from backend.ingest import prioritize, run_poll
from backend.models import DiscoveredGame, PollProgress, PollResult
from backend.poll_lock import PollInProgressError, poll_in_progress, poll_lock
from backend.roblox.client import RobloxClient

TITLE = "🎣 釣り Simulator"


class FakeRoblox:
    """In-memory stand-in for the four endpoints."""

    def __init__(self, sort_ids: list[int], search_ids: list[int] | None = None) -> None:
        self.sort_ids = sort_ids
        self.search_ids = search_ids or []
        self.failing: set[str] = set()
        self.missing_votes: set[int] = set()
        self.missing_details: set[int] = set()
        self.ccu: dict[int, int] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        endpoint = request.url.path.rsplit("/", 1)[-1]
        if endpoint in self.failing:
            return httpx.Response(404)
        if endpoint == "get-sorts":
            games = [{"universeId": i, "playerCount": 100} for i in self.sort_ids]
            return httpx.Response(
                200, json={"sorts": [{"contentType": "Games", "sortId": "top-rated", "games": games}]}
            )
        if endpoint == "omni-search":
            games = [{"universeId": i, "playerCount": 50} for i in self.search_ids]
            return httpx.Response(200, json={"searchResults": [{"contentGroupType": "Game", "contents": games}]})
        ids = [int(part) for part in request.url.params["universeIds"].split(",")]
        if endpoint == "icons":
            data = [{"targetId": i, "state": "Completed", "imageUrl": f"https://cdn.test/{i}"} for i in ids]
        elif endpoint == "votes":
            data = [{"id": i, "upVotes": 9, "downVotes": 1} for i in ids if i not in self.missing_votes]
        else:
            data = [
                {
                    "id": i,
                    "rootPlaceId": i,
                    "name": TITLE,
                    "creator": {"id": 1, "name": "Studio", "type": "User"},
                    "playing": self.ccu.get(i, 100),
                    "visits": 1000,
                    "favoritedCount": 10,
                    "created": "2026-01-01T00:00:00Z",
                    "updated": "2026-01-02T00:00:00.123Z",
                }
                for i in ids
                if i not in self.missing_details
            ]
        return httpx.Response(200, json={"data": data})


async def no_sleep(seconds: float) -> None:
    await asyncio.sleep(0)


class Clock:
    """Advances on every read, so bucket waits resolve immediately."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        self.now += 100.0
        return self.now


def make_settings(tmp_path: Path, **overrides: int) -> Settings:
    seeds = tmp_path / "seeds.txt"
    seeds.write_text("# comment\n\ntycoon\n", encoding="utf-8")
    return Settings(db_path=tmp_path / "nested" / "t.db", seed_keywords_path=seeds, **overrides)


async def poll(settings: Settings, roblox: FakeRoblox, at: int, **kwargs: object) -> PollResult:
    async with RobloxClient(
        settings, transport=httpx.MockTransport(roblox), clock=Clock(), sleep=no_sleep
    ) as client:
        return await run_poll(settings, "cli", client=client, now=lambda: at, **kwargs)


async def query(settings: Settings, sql: str) -> list[tuple]:
    db = await database.open_db(settings.db_path)
    try:
        async with db.execute(sql) as cursor:
            return [tuple(row) for row in await cursor.fetchall()]
    finally:
        await db.close()


def test_prioritize_orders_by_tier_then_players_and_deduplicates() -> None:
    discovered = [
        DiscoveredGame(1, 999, "search:tycoon"),
        DiscoveredGame(2, 500, "sort:top-rated"),
        DiscoveredGame(3, 10, "sort:up-and-coming"),
        DiscoveredGame(4, 20, "sort:trending-in-rpg"),
        DiscoveredGame(5, 30, "sort:top-trending"),
        DiscoveredGame(2, 1, "search:obby"),
        DiscoveredGame(1, 5, "sort:most-popular"),
    ]
    assert prioritize(discovered, 10) == [5, 4, 3, 2, 1]
    assert prioritize(discovered, 2) == [5, 4]
    assert prioritize(list(reversed(discovered)), 10) == [5, 4, 3, 2, 1]


async def test_successful_poll_stores_everything(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    roblox = FakeRoblox(list(range(1, 151)), [200, 1])
    roblox.missing_votes = {2}
    roblox.missing_details = {3}
    progress: list[PollProgress] = []
    result = await poll(settings, roblox, 5000, on_progress=progress.append)

    assert (result.status, result.error) == ("success", None)
    assert (result.games_discovered, result.games_planned, result.snapshots_written) == (151, 151, 150)
    assert result.request_count > 0
    assert [(p.phase, p.games_done) for p in progress] == [
        ("discovering", 0),
        ("fetching", 0),
        ("fetching", 100),
        ("fetching", 151),
    ]
    assert await query(settings, "SELECT DISTINCT timestamp FROM snapshots") == [(5000,)]
    assert await query(settings, "SELECT upvotes, downvotes FROM snapshots WHERE universe_id = 2") == [(None, None)]
    assert await query(settings, "SELECT title, description, discovery_source FROM games WHERE universe_id = 200") == [
        (TITLE, "", "search:tycoon")
    ]
    assert await query(settings, "SELECT status, finished_at, snapshots_written FROM poll_runs") == [
        ("success", 5000, 150)
    ]
    assert await query(settings, "PRAGMA user_version") == [(2,)]
    assert await query(settings, "SELECT icon_url FROM games WHERE universe_id = 1") == [("https://cdn.test/1",)]


async def test_failed_votes_batch_is_partial_with_null_votes(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    roblox = FakeRoblox([1, 2])
    roblox.failing = {"votes"}
    result = await poll(settings, roblox, 100)
    assert (result.status, result.snapshots_written) == ("partial", 2)
    assert "votes" in result.error
    assert await query(settings, "SELECT DISTINCT upvotes FROM snapshots") == [(None,)]


async def test_failed_discovery_source_is_partial(tmp_path: Path) -> None:
    roblox = FakeRoblox([1], [2])
    roblox.failing = {"get-sorts"}
    result = await poll(make_settings(tmp_path), roblox, 100)
    assert (result.status, result.snapshots_written) == ("partial", 1)


@pytest.mark.parametrize("failing", [{"get-sorts", "omni-search"}, {"games"}])
async def test_no_snapshots_is_failed(tmp_path: Path, failing: set[str]) -> None:
    settings = make_settings(tmp_path)
    roblox = FakeRoblox([1])
    roblox.failing = failing
    result = await poll(settings, roblox, 100)
    assert (result.status, result.snapshots_written) == ("failed", 0)
    assert result.error
    assert await query(settings, "SELECT status FROM poll_runs") == [("failed",)]


async def test_upsert_keeps_first_seen_and_source(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    await poll(settings, FakeRoblox([], [1]), 100)
    roblox = FakeRoblox([1])
    roblox.ccu = {1: 777}
    await poll(settings, roblox, 2000)
    assert await query(
        settings, "SELECT discovery_source, first_seen_at, last_seen_at, last_ccu FROM games"
    ) == [("search:tycoon", 100, 2000, 777)]


async def test_carryover_survives_total_discovery_failure(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    first = FakeRoblox([1, 2])
    first.ccu = {2: 3}  # below carryover_min_ccu
    await poll(settings, first, 1000)

    second = FakeRoblox([])
    second.failing = {"get-sorts", "omni-search"}
    result = await poll(settings, second, 2000)
    assert (result.status, result.games_discovered, result.snapshots_written) == ("partial", 0, 1)
    assert await query(settings, "SELECT universe_id FROM snapshots WHERE timestamp = 2000") == [(1,)]

    expired = await poll(settings, second, 2000 + 15 * 86_400)
    assert expired.games_planned == 0


async def test_max_games_is_applied_after_carryover(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    await poll(settings, FakeRoblox([1, 2]), 1000)
    result = await poll(settings, FakeRoblox([3, 4]), 2000, max_games=3)
    assert (result.games_discovered, result.games_planned) == (2, 3)


async def test_snapshot_loaders(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, carryover_limit=0)
    await poll(settings, FakeRoblox([1, 2]), 1000)
    await poll(settings, FakeRoblox([1]), 5000)
    await poll(settings, FakeRoblox([1]), 9000)
    db = await database.open_db(settings.db_path)
    try:
        recent = await database.load_recent_snapshots(db, 5000)
        history = await database.load_game_history(db, 1)
        games = await database.load_games(db)
        assert await database.latest_good_run_finished_at(db) == 9000
        assert await database.latest_finished_run(db) == ("success", None, 9000)
        with pytest.raises(ValueError):
            await database.update_poll_run(db, 1, nonsense=1)
        await database.create_poll_run(db, "auto", 9500)
        assert await database.fail_interrupted_runs(db, 9600) == 1
        assert await database.latest_finished_run(db) == ("failed", "interrupted", 9600)
    finally:
        await db.close()
    assert {key: [s.timestamp for s in value] for key, value in recent.items()} == {1: [5000, 9000], 2: [1000]}
    assert [s.timestamp for s in history] == [1000, 5000, 9000]
    assert [game.universe_id for game in games] == [1, 2]


async def test_cancellation_marks_the_run_failed(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    reached = asyncio.Event()

    async def hang(request: httpx.Request) -> httpx.Response:
        reached.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    async with RobloxClient(settings, transport=httpx.MockTransport(hang)) as client:
        task = asyncio.create_task(run_poll(settings, "manual", client=client, now=lambda: 100))
        await reached.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert await query(settings, "SELECT status, error, finished_at FROM poll_runs") == [("failed", "cancelled", 100)]


async def test_failed_icons_keep_the_old_ones_and_the_poll_succeeds(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    roblox = FakeRoblox([1])
    await poll(settings, roblox, 1000)
    roblox.failing = {"icons"}
    result = await poll(settings, roblox, 5000)
    assert (result.status, result.error) == ("success", None)
    assert await query(settings, "SELECT icon_url, last_seen_at FROM games") == [("https://cdn.test/1", 5000)]


async def test_version_1_database_is_migrated_with_its_data(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    await poll(settings, FakeRoblox([1]), 1000)
    await query(settings, "SELECT 1")
    with sqlite3.connect(settings.db_path) as old:
        old.execute("ALTER TABLE games DROP COLUMN icon_url")
        old.execute("PRAGMA user_version = 1")
    old.close()
    assert await query(settings, "SELECT universe_id, icon_url FROM games") == [(1, "")]
    assert await query(settings, "PRAGMA user_version") == [(2,)]


async def test_only_one_poll_per_database(tmp_path: Path) -> None:
    settings = make_settings(tmp_path)
    with poll_lock(settings.db_path):
        assert poll_in_progress(settings.db_path)
        with pytest.raises(PollInProgressError):
            await poll(settings, FakeRoblox([1]), 1000)
    assert not poll_in_progress(settings.db_path)
    assert (await poll(settings, FakeRoblox([1]), 1000)).status == "success"
