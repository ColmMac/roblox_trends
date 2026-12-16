import asyncio
import os
import subprocess
import sys
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest

from backend import db as database
from backend.config import REPO_ROOT, Settings
from backend.main import create_app
from backend.models import GameDetail, PollResult, VoteCount

NOW = int(time.time())
DAY = 86_400
EARLIER = NOW - 3_600
BIG_ID = 9_000_000_001


class FakePoll:
    def __init__(self) -> None:
        self.calls = 0
        self.release = asyncio.Event()
        self.status = "success"
        self.error: str | None = None

    async def __call__(self, settings: Settings, trigger: str, **kwargs: object) -> PollResult:
        self.calls += 1
        await self.release.wait()
        return PollResult(1, self.status, 0, 0, 0, 0, 0, self.error)


def detail(
    universe_id: int,
    title: str,
    ccu: int,
    visits: int = 1_000_000,
    favorites: int = 1_000,
    created: int = NOW - 100 * DAY,
    updated: int = NOW - 100 * DAY,
) -> GameDetail:
    return GameDetail(
        universe_id, universe_id + 10, title, f"about {title}", 7, "Studio", "Group",
        "", "", "", ccu, visits, favorites, created, updated,
    )


# 1: early jump through growth. 2: validated traction. 3: unclassified, no votes.
# BIG_ID: two loops (RNG first, then incremental).
EARLIER_GAMES = [detail(1, "Pizza Tycoon", 50)]
LATEST_GAMES = [
    detail(1, "Pizza Tycoon", 800, visits=40_000, created=NOW - 5 * DAY, updated=NOW - DAY),
    detail(2, "Burger Tycoon", 5_000, visits=10_000_000, favorites=100_000, updated=NOW - 10 * DAY),
    detail(3, "Turbo Soccer", 5),
    detail(BIG_ID, "Sword RNG Simulator", 300, created=NOW - 40 * DAY),
]
VOTES = {1: VoteCount(90, 10), 2: VoteCount(70, 30), BIG_ID: VoteCount(80, 20)}


async def seed(settings: Settings, *, finished_at: int | None = NOW) -> None:
    db = await database.open_db(settings.db_path)
    try:
        for at, games in ((EARLIER, EARLIER_GAMES), (NOW, LATEST_GAMES)):
            run_id = await database.create_poll_run(db, "cli", at)
            await database.write_chunk(db, run_id, at, games, VOTES, {1: "sort:up-and-coming"})
            if finished_at is not None:
                await database.update_poll_run(db, run_id, status="success", finished_at=finished_at)
    finally:
        await db.close()


@asynccontextmanager
async def serve(settings: Settings, poll: FakePoll) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings, poll=poll)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            yield client


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(db_path=tmp_path / "api.db")


@pytest.fixture
def poll() -> FakePoll:
    return FakePoll()


@pytest.fixture
async def client(settings: Settings, poll: FakePoll) -> AsyncIterator[httpx.AsyncClient]:
    await seed(settings)
    async with serve(settings, poll) as http:
        yield http


async def ids(client: httpx.AsyncClient, query: str) -> list[int]:
    response = await client.get(f"/api/games?{query}")
    assert response.status_code == 200, response.text
    return [item["universe_id"] for item in response.json()["items"]]


async def wait_until_idle(client: httpx.AsyncClient) -> dict:
    for _ in range(100):
        status = (await client.get("/api/status")).json()
        if status["state"] == "idle":
            return status
        await asyncio.sleep(0.01)
    raise AssertionError("poll did not finish")


def test_import_touches_neither_database_nor_network(tmp_path: Path) -> None:
    target = tmp_path / "never" / "t.db"
    code = (
        "import os, socket\n"
        "def refuse(*a, **k): raise AssertionError('network used')\n"
        "socket.socket.connect = refuse; socket.getaddrinfo = refuse\n"
        "import backend.main\n"
    )
    subprocess.run(
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        check=True,
        env={**os.environ, "TRACKER_DB_PATH": str(target)},
    )
    assert not target.parent.exists()


async def test_health_and_status_never_poll(settings: Settings, poll: FakePoll) -> None:
    async with serve(settings, poll) as client:
        assert (await client.get("/api/health")).json() == {"status": "ok"}
        status = (await client.get("/api/status")).json()
    assert status == {
        "state": "idle", "phase": None, "trigger": None, "games_planned": 0, "games_done": 0,
        "started_at": None, "last_success_at": None, "next_update_at": None, "is_stale": True, "last_run_status": None,
        "last_error": None,
    }
    assert poll.calls == 0


@pytest.mark.parametrize("path", ["/api/games", "/api/gaps"])
async def test_empty_database_returns_empty_lists_while_polling(
    settings: Settings, poll: FakePoll, path: str
) -> None:
    async with serve(settings, poll) as client:
        response = await client.get(path)
        body = response.json()
        assert response.status_code == 200
        assert body["refresh"]["state"] == "running"
        if path == "/api/games":
            assert (body["total"], body["items"]) == (0, [])
            assert body["view_counts"] == {"early_jumps": 0, "validated_traction": 0, "all": 0}
        else:
            assert (body["themes"], body["cells"], body["median_cell_avg_ccu"]) == ([], [], 0)
            assert len(body["loops"]) == 9


async def test_ten_simultaneous_stale_reads_start_one_poll(settings: Settings, poll: FakePoll) -> None:
    await seed(settings, finished_at=NOW - 2 * DAY)
    async with serve(settings, poll) as client:
        responses = await asyncio.gather(*(client.get("/api/games?view=all") for _ in range(10)))
        assert [r.json()["total"] for r in responses] == [4] * 10
        assert poll.calls == 1
        again = await client.post("/api/refresh")
        assert (again.status_code, again.json()["reason"]) == (200, "already_running")


async def test_failed_poll_keeps_serving_cached_data(settings: Settings, poll: FakePoll) -> None:
    await seed(settings, finished_at=NOW - 2 * DAY)
    poll.status, poll.error = "failed", "Roblox is down"
    poll.release.set()
    async with serve(settings, poll) as client:
        assert len(await ids(client, "view=all")) == 4
        status = await wait_until_idle(client)
        assert (status["last_run_status"], status["last_error"]) == ("failed", "Roblox is down")
        assert len(await ids(client, "view=all")) == 4
        assert poll.calls == 1  # the failure cooldown holds back page polling


async def test_crash_mid_poll_is_cleaned_up_at_startup(settings: Settings, poll: FakePoll) -> None:
    await seed(settings, finished_at=None)
    async with serve(settings, poll) as client:
        status = (await client.get("/api/status")).json()
    assert (status["last_run_status"], status["last_error"]) == ("failed", "interrupted")


async def test_shutdown_during_a_poll_is_prompt(settings: Settings, poll: FakePoll) -> None:
    async def run() -> None:
        async with serve(settings, poll) as client:
            assert (await client.post("/api/refresh")).status_code == 202

    await asyncio.wait_for(run(), 3)


async def test_fresh_and_cooldown_decisions(client: httpx.AsyncClient, poll: FakePoll) -> None:
    response = await client.post("/api/refresh")
    body = response.json()
    assert (response.status_code, body["started"], body["reason"]) == (200, False, "cooldown")
    assert 0 < body["retry_after_seconds"] <= 60
    assert body["status"]["state"] == "idle"


async def test_repeated_filtering_never_polls_while_fresh(client: httpx.AsyncClient, poll: FakePoll) -> None:
    for query in ("view=all", "view=early_jumps", "min_ccu=10&sort=ccu", "loop=tycoon") * 5:
        await ids(client, query)
        await client.get("/api/gaps")
    assert poll.calls == 0


@pytest.mark.parametrize(
    "query,expected",
    [
        ("view=all", {1, 2, 3, BIG_ID}),
        ("", {1}),
        ("view=validated_traction", {2}),
        ("view=all&min_like_ratio=75", {1, BIG_ID}),
        ("view=all&min_like_ratio=80", {1, BIG_ID}),
        ("view=all&min_like_ratio=0", {1, 2, 3, BIG_ID}),
        ("view=all&min_like_ratio=1", {1, 2, BIG_ID}),
        ("view=all&created_within_days=14", {1}),
        ("view=all&created_within_days=90", {1, BIG_ID}),
        ("view=all&updated_within_days=7", {1}),
        ("view=all&updated_within_days=14", {1, 2}),
        ("view=all&loop=tycoon", {1, 2}),
        ("view=all&loop=unclassified", {3}),
        ("view=all&loop=unclassified&loop_match=primary", {3}),
        ("view=all&loop=tycoon&loop=unclassified", {1, 2, 3}),
        ("view=all&loop=incremental_simulator", {BIG_ID}),
        ("view=all&loop=incremental_simulator&loop_match=primary", set()),
        ("view=all&loop=rng_gacha&loop_match=primary", {BIG_ID}),
        ("view=all&theme=food_cooking", {1, 2}),
        ("view=all&theme=nothing", set()),
        ("view=all&q=TYCOON+pizza", {1}),
        ("view=all&q=studio+sword", {BIG_ID}),
        ("view=all&q=nothing", set()),
        ("view=all&min_ccu=300", {1, 2, BIG_ID}),
        ("view=all&max_ccu=300", {3, BIG_ID}),
        ("view=all&min_ccu=300&max_ccu=800", {1, BIG_ID}),
        ("view=all&loop=tycoon&theme=food_cooking&min_like_ratio=75&min_ccu=10&updated_within_days=30", {1}),
        ("view=validated_traction&theme=food_cooking&max_ccu=100", set()),
    ],
)
async def test_filters(client: httpx.AsyncClient, query: str, expected: set[int]) -> None:
    assert set(await ids(client, query)) == expected


async def test_view_counts_ignore_only_the_view(client: httpx.AsyncClient) -> None:
    body = (await client.get("/api/games?view=validated_traction&loop=tycoon&max_ccu=1000")).json()
    assert body["view_counts"] == {"early_jumps": 1, "validated_traction": 0, "all": 1}
    assert body["total"] == 0


@pytest.mark.parametrize(
    "sort,descending,ascending",
    [
        ("ccu", [2, 1, BIG_ID, 3], [3, BIG_ID, 1, 2]),
        ("like_ratio", [1, BIG_ID, 2, 3], [2, BIG_ID, 1, 3]),
        ("growth", [1, 2, 3, BIG_ID], [1, 2, 3, BIG_ID]),
        ("growth_24h", [1, 2, 3, BIG_ID], [1, 2, 3, BIG_ID]),
        ("growth_72h", [1, 2, 3, BIG_ID], [1, 2, 3, BIG_ID]),
        ("visits", [2, 3, BIG_ID, 1], [1, 3, BIG_ID, 2]),
        ("title", [3, BIG_ID, 1, 2], [2, 1, BIG_ID, 3]),
        ("created_at", [1, BIG_ID, 2, 3], [2, 3, BIG_ID, 1]),
    ],
)
async def test_sorting_keeps_nulls_last_and_breaks_ties_by_id(
    client: httpx.AsyncClient, sort: str, descending: list[int], ascending: list[int]
) -> None:
    assert await ids(client, f"view=all&sort={sort}") == descending
    assert await ids(client, f"view=all&sort={sort}&order=asc") == ascending


@pytest.mark.parametrize(
    "sort", ["breakout_score", "ccu_per_visit", "favorites_per_visit", "favorites", "updated_at"]
)
async def test_remaining_sort_keys(client: httpx.AsyncClient, sort: str) -> None:
    items = (await client.get(f"/api/games?view=all&sort={sort}")).json()["items"]
    values = [item[sort] for item in items]
    assert values == sorted(values, reverse=True)


async def test_pagination(client: httpx.AsyncClient) -> None:
    body = (await client.get("/api/games?view=all&sort=ccu&limit=2&offset=1")).json()
    assert (body["total"], body["limit"], body["offset"]) == (4, 2, 1)
    assert [item["universe_id"] for item in body["items"]] == [1, BIG_ID]
    assert await ids(client, "view=all&offset=10") == []


@pytest.mark.parametrize(
    "query",
    [
        "view=nope", "min_like_ratio=-1", "min_like_ratio=101", "min_like_ratio=nan",
        "created_within_days=0", "updated_within_days=x", "loop=nope", "loop_match=all",
        "min_ccu=-1", "max_ccu=-1", "min_ccu=10&max_ccu=9", "sort=nope", "order=up",
        "limit=0", "limit=501", "offset=-1",
    ],
)
async def test_invalid_parameters_are_422(client: httpx.AsyncClient, query: str) -> None:
    assert (await client.get(f"/api/games?{query}")).status_code == 422


async def test_game_row_detail_and_history(client: httpx.AsyncClient) -> None:
    row = (await client.get("/api/games/1")).json()
    assert row["description"] == "about Pizza Tycoon"
    assert row["roblox_url"] == "https://www.roblox.com/games/11"
    assert row["captured_at"].endswith("Z") and row["created_at"].endswith("Z")
    assert row["growth_24h"]["baseline_ccu"] == 50 and row["growth_24h"]["delta"] == 750
    assert row["early_jump_reason"] == "growth" and row["snapshot_count"] == 2
    assert (row["like_ratio"], row["primary_loop"], row["discovery_source"]) == (
        90, "tycoon", "sort:up-and-coming",
    )

    history = (await client.get("/api/games/1/history")).json()
    assert history["universe_id"] == 1
    assert [point["ccu"] for point in history["points"]] == [50, 800]
    assert history["points"][0]["timestamp"] < history["points"][1]["timestamp"]


async def test_large_and_unknown_ids(client: httpx.AsyncClient) -> None:
    assert (await client.get(f"/api/games/{BIG_ID}")).json()["universe_id"] == BIG_ID
    assert len((await client.get(f"/api/games/{BIG_ID}/history")).json()["points"]) == 1
    for unknown in (424242, 2**80):
        assert (await client.get(f"/api/games/{unknown}")).status_code == 404
        assert (await client.get(f"/api/games/{unknown}/history")).status_code == 404


async def test_gaps(client: httpx.AsyncClient) -> None:
    body = (await client.get("/api/gaps")).json()
    assert [loop["id"] for loop in body["loops"]][:2] == ["tower_defense", "asymmetrical_horror"]
    assert len(body["loops"]) == 9
    cell = next(c for c in body["cells"] if (c["loop"], c["theme"]) == ("tycoon", "food_cooking"))
    assert (cell["game_count"], cell["total_ccu"]) == (2, 5800)
    assert cell["top_games"][0] == {"universe_id": 2, "title": "Burger Tycoon", "ccu": 5000}
    assert "food_cooking" in [theme["id"] for theme in body["themes"]]
    assert body["unclassified_game_count"] == 0  # "Turbo Soccer" is below the 10 CCU floor
    assert len(await ids(client, "view=all&loop=tycoon&loop_match=primary&theme=food_cooking&min_ccu=10")) == 2


async def test_games_missing_from_recent_polls_leave_the_highlight_views(settings: Settings, poll: FakePoll) -> None:
    db = await database.open_db(settings.db_path)
    for at, games in ((NOW - 10 * DAY, LATEST_GAMES), (NOW, [detail(50, "Other", 100)])):
        run_id = await database.create_poll_run(db, "cli", at)
        await database.write_chunk(db, run_id, at, games, VOTES, {})
        await database.update_poll_run(db, run_id, status="success", finished_at=at)
    await db.close()
    async with serve(settings, poll) as client:
        body = (await client.get("/api/games?view=all")).json()
        assert body["view_counts"] == {"early_jumps": 0, "validated_traction": 0, "all": 5}
        assert {item["universe_id"] for item in body["items"] if item["is_current"]} == {50}
