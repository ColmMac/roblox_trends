import asyncio
from collections.abc import Callable

import httpx
import pytest

from backend.config import Settings
from backend.roblox.client import PartialDiscoveryError, RobloxAPIError, RobloxClient

Handler = Callable[[httpx.Request], httpx.Response]


class FakeTime:
    def __init__(self) -> None:
        self.now = 0.0

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds
        await asyncio.sleep(0)


def make_client(handler: Handler, fake: FakeTime | None = None) -> RobloxClient:
    fake = fake or FakeTime()
    return RobloxClient(Settings(), transport=httpx.MockTransport(handler), clock=fake.clock, sleep=fake.sleep)


def ids_of(request: httpx.Request) -> list[int]:
    return [int(part) for part in request.url.params["universeIds"].split(",")]


def detail(universe_id: int, **overrides: object) -> dict[str, object]:
    return {
        "id": universe_id,
        "rootPlaceId": universe_id + 1,
        "name": f"Game {universe_id}",
        "description": "d",
        "creator": {"id": 7, "name": "Studio", "type": "Group"},
        "playing": 10,
        "visits": 100,
        "favoritedCount": 5,
        "created": "2019-01-16T03:29:19Z",
        "updated": "2026-12-09T05:39:32.4Z",
        "genre": "Adventure",
        "genre_l1": "RPG",
        "genre_l2": "Action RPG",
        **overrides,
    }


def scripted(statuses: list[int], times: list[float], fake: FakeTime) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        times.append(fake.now)
        return httpx.Response(statuses.pop(0), json={"data": [detail(1)]})

    return handler


async def test_rate_limit_retries_with_growing_delays() -> None:
    fake, times = FakeTime(), []
    async with make_client(scripted([429, 429, 200], times, fake), fake) as client:
        games = await client.fetch_game_details([1])
    assert [game.universe_id for game in games] == [1]
    assert times[1] - times[0] >= 5
    assert times[2] - times[1] >= 10
    assert (client.stats.request_count, client.stats.rate_limited_count) == (3, 2)


async def test_retry_after_header_is_honoured() -> None:
    fake, times = FakeTime(), []

    def handler(request: httpx.Request) -> httpx.Response:
        times.append(fake.now)
        if len(times) == 1:
            return httpx.Response(429, headers={"Retry-After": "45"})
        return httpx.Response(200, json={"data": []})

    async with make_client(handler, fake) as client:
        await client.fetch_votes([1])
    assert times[1] - times[0] >= 45


async def test_six_rate_limits_raise() -> None:
    fake, times = FakeTime(), []
    async with make_client(scripted([429] * 6, times, fake), fake) as client:
        with pytest.raises(RobloxAPIError) as caught:
            await client.fetch_game_details([1])
    assert caught.value.status == 429
    assert (client.stats.request_count, client.stats.rate_limited_count) == (6, 6)


@pytest.mark.parametrize("status", [500, 502, 503, 504])
async def test_server_errors_get_four_attempts(status: int) -> None:
    fake, times = FakeTime(), []
    async with make_client(scripted([status] * 4, times, fake), fake) as client:
        with pytest.raises(RobloxAPIError) as caught:
            await client.fetch_votes([1])
    assert caught.value.status == status
    assert client.stats.request_count == 4


async def test_transport_error_is_retried() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.ConnectTimeout("timed out", request=request)
        return httpx.Response(200, json={"data": []})

    async with make_client(handler) as client:
        assert await client.fetch_votes([1]) == {}
    assert calls == 2


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(404, text="nope"),
        httpx.Response(400, text="Invalid input."),
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json=[1, 2]),
    ],
)
async def test_unretryable_responses_raise_at_once(response: httpx.Response) -> None:
    async with make_client(lambda request: response) as client:
        with pytest.raises(RobloxAPIError):
            await client.fetch_votes([1])
    assert client.stats.request_count == 1


async def test_batch_sizes() -> None:
    batches: dict[str, list[int]] = {"/v1/games": [], "/v1/games/votes": []}

    def handler(request: httpx.Request) -> httpx.Response:
        batches[request.url.path].append(len(ids_of(request)))
        return httpx.Response(200, json={"data": []})

    async with make_client(handler) as client:
        await client.fetch_game_details(range(1, 121))
        await client.fetch_votes(range(1, 121))
    assert batches == {"/v1/games": [50, 50, 20], "/v1/games/votes": [100, 20]}


def test_batch_settings_are_clamped() -> None:
    settings = Settings(games_batch_size=500, votes_batch_size=500)
    assert (settings.games_batch_size, settings.votes_batch_size) == (50, 100)


def test_settings_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TRACKER_DB_PATH", "other/db.sqlite")
    monkeypatch.setenv("TRACKER_GAMES_RATE", "0.1")
    monkeypatch.setenv("TRACKER_DISCOVERY_LIMIT", "12")
    settings = Settings.from_env()
    assert settings.db_path.is_absolute() and settings.db_path.parts[-2:] == ("other", "db.sqlite")
    assert (settings.games_rate, settings.discovery_limit) == (0.1, 12)


async def test_400_splits_the_batch_and_drops_the_bad_id() -> None:
    sizes: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        ids = ids_of(request)
        sizes.append(len(ids))
        if 3 in ids:
            return httpx.Response(400, json={"errors": [{"code": 9}]})
        return httpx.Response(200, json={"data": [detail(i) for i in ids]})

    async with make_client(handler) as client:
        games = await client.fetch_game_details([1, 2, 3, 4])
    assert [game.universe_id for game in games] == [1, 2, 4]
    assert sizes == [4, 2, 2, 1, 1]


async def test_null_fields_and_unicode() -> None:
    title = "[🎄] 庭 Tower Défense"
    payload = [
        detail(2**40, name=title, description=None, creator=None, genre_l1=None, genre_l2=None),
        detail(2, playing=None),  # unknown CCU must not be stored as 0
    ]
    async with make_client(lambda request: httpx.Response(200, json={"data": payload})) as client:
        games = await client.fetch_game_details([2**40, 2, 3])
    assert len(games) == 1
    game = games[0]
    assert game.title == title
    assert (game.description, game.genre_l1, game.genre_l2) == ("", "", "")
    assert (game.creator_id, game.creator_name, game.creator_type) == (None, "", "")


def sort_page(token: str | None, *universe_ids: int) -> dict[str, object]:
    games = [{"universeId": i, "playerCount": i, "isSponsored": False} for i in universe_ids]
    return {
        "sorts": [
            {"contentType": "Filters", "sortId": "filters", "games": [{"universeId": 900}]},
            {
                "contentType": "Games",
                "sortId": "up-and-coming",
                "games": games + [{"universeId": 901, "playerCount": 1, "isSponsored": True}],
            },
        ],
        "nextSortsPageToken": token,
    }


@pytest.mark.parametrize("last_token", ["", None, "a"])
async def test_sort_pagination_stops(last_token: str | None) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        page = sort_page("a", 1) if len(requests) == 1 else sort_page(last_token, 2)
        return httpx.Response(200, json=page)

    async with make_client(handler) as client:
        games = await client.fetch_sort_games()
    assert [(game.universe_id, game.source) for game in games] == [
        (1, "sort:up-and-coming"),
        (2, "sort:up-and-coming"),
    ]
    assert len(requests) == 2
    assert requests[1].url.params["sortsPageToken"] == "a"
    assert requests[0].url.params["sessionId"] == requests[1].url.params["sessionId"]


async def test_sort_pagination_has_a_page_limit() -> None:
    pages = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal pages
        pages += 1
        return httpx.Response(200, json=sort_page(f"token-{pages}", pages))

    async with make_client(handler) as client:
        await client.fetch_sort_games()
    assert pages == Settings().max_sort_pages


async def test_later_page_failure_keeps_earlier_games() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "sortsPageToken" in request.url.params:
            return httpx.Response(404)
        return httpx.Response(200, json=sort_page("a", 1))

    async with make_client(handler) as client:
        with pytest.raises(PartialDiscoveryError) as caught:
            await client.fetch_sort_games()
    assert [game.universe_id for game in caught.value.games] == [1]


async def test_search_filters_groups_and_sponsored_and_sends_no_cookies() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        body = {
            "searchResults": [
                {"contentGroupType": "User", "contents": [{"universeId": 1}]},
                {
                    "contentGroupType": "Game",
                    "contents": [{"universeId": 2, "playerCount": 9}, {"universeId": 3, "isSponsored": True}],
                },
            ]
        }
        return httpx.Response(200, json=body, headers={"Set-Cookie": "tracking=1; Domain=roblox.com; Path=/"})

    async with make_client(handler) as client:
        games = await client.search_games("grow a garden")
        await client.search_games("obby")
    assert [(game.universe_id, game.player_count, game.source) for game in games] == [
        (2, 9, "search:grow a garden")
    ]
    assert "cookie" not in requests[1].headers
    assert requests[0].headers["user-agent"] == "roblox-trend-tracker/1.0"
