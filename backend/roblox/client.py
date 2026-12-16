"""Client for the Roblox discovery, game-detail and vote endpoints."""

import asyncio
import logging
import math
import random
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from http.cookiejar import CookieJar, DefaultCookiePolicy
from typing import Any

import httpx

from backend.config import Settings
from backend.models import DiscoveredGame, GameDetail, VoteCount
from backend.roblox.rate_limiter import TokenBucket

logger = logging.getLogger(__name__)

USER_AGENT = "roblox-trend-tracker/1.0"
SORTS_URL = "https://apis.roblox.com/explore-api/v1/get-sorts"
SEARCH_URL = "https://apis.roblox.com/search-api/omni-search"
GAMES_URL = "https://games.roblox.com/v1/games"
VOTES_URL = "https://games.roblox.com/v1/games/votes"
ICONS_URL = "https://thumbnails.roblox.com/v1/games/icons"
ICONS_BATCH_SIZE = 100  # the endpoint rejects more

RATE_LIMIT_ATTEMPTS = 6
SERVER_ERROR_ATTEMPTS = 4
RETRYABLE_STATUSES = frozenset({500, 502, 503, 504})


class RobloxAPIError(Exception):
    def __init__(self, message: str, *, status: int | None = None, url: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.url = url


class PartialDiscoveryError(RobloxAPIError):
    """A later sort page failed; `games` holds what the earlier pages returned."""

    def __init__(self, cause: RobloxAPIError, games: list[DiscoveredGame]) -> None:
        super().__init__(str(cause), status=cause.status, url=cause.url)
        self.games = games


@dataclass(slots=True)
class ClientStats:
    request_count: int = 0  # every HTTP attempt, retries included
    rate_limited_count: int = 0  # every 429 received


class RobloxClient:
    stats: ClientStats

    def __init__(
        self,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._settings = settings
        self._sleep = sleep
        self._session_id = str(uuid.uuid4())
        self.stats = ClientStats()
        self._http = httpx.AsyncClient(
            transport=transport,
            timeout=settings.request_timeout_seconds,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            # A policy that allows no domain: response cookies are never stored or sent back.
            cookies=CookieJar(DefaultCookiePolicy(allowed_domains=[])),
        )

        def bucket(rate: float, burst: int) -> TokenBucket:
            return TokenBucket(rate, burst, clock=clock, sleep=sleep)

        self._explore_bucket = bucket(settings.explore_rate, settings.explore_burst)
        self._search_bucket = bucket(settings.search_rate, settings.search_burst)
        self._games_bucket = bucket(settings.games_rate, settings.games_burst)
        self._votes_bucket = bucket(settings.votes_rate, settings.votes_burst)
        self._icons_bucket = bucket(settings.votes_rate, settings.votes_burst)

    async def __aenter__(self) -> "RobloxClient":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._http.aclose()

    async def fetch_sort_games(self) -> list[DiscoveredGame]:
        games: list[DiscoveredGame] = []
        seen_tokens: set[str] = set()
        params = {"sessionId": self._session_id, "device": "computer", "country": "all"}
        for _ in range(self._settings.max_sort_pages):
            try:
                payload = await self._get_json(SORTS_URL, params, self._explore_bucket)
                sorts = _list_field(payload, "sorts", SORTS_URL)
            except RobloxAPIError as exc:
                if games:
                    raise PartialDiscoveryError(exc, games) from exc
                raise
            for sort in sorts:
                if not isinstance(sort, Mapping) or sort.get("contentType") != "Games":
                    continue
                games.extend(_parse_discovered(sort.get("games"), f"sort:{_text(sort.get('sortId'))}"))
            token = payload.get("nextSortsPageToken")
            if not isinstance(token, str) or not token or token in seen_tokens:
                break
            seen_tokens.add(token)
            params = {**params, "sortsPageToken": token}
        return games

    async def search_games(self, keyword: str) -> list[DiscoveredGame]:
        """Return the first result page for `keyword`."""
        params = {"searchQuery": keyword, "sessionId": self._session_id, "pageType": "all"}
        payload = await self._get_json(SEARCH_URL, params, self._search_bucket)
        games: list[DiscoveredGame] = []
        for group in _list_field(payload, "searchResults", SEARCH_URL):
            if isinstance(group, Mapping) and group.get("contentGroupType") == "Game":
                games.extend(_parse_discovered(group.get("contents"), f"search:{keyword}"))
        return games

    async def fetch_game_details(self, universe_ids: Sequence[int]) -> list[GameDetail]:
        details: list[GameDetail] = []
        for batch in _batches(universe_ids, self._settings.games_batch_size):
            details.extend(await self._fetch_detail_batch(batch))
        return details

    async def fetch_votes(self, universe_ids: Sequence[int]) -> dict[int, VoteCount]:
        votes: dict[int, VoteCount] = {}
        for batch in _batches(universe_ids, self._settings.votes_batch_size):
            payload = await self._get_json(VOTES_URL, _ids_param(batch), self._votes_bucket)
            for item in _list_field(payload, "data", VOTES_URL):
                try:
                    votes[int(item["id"])] = VoteCount(int(item["upVotes"]), int(item["downVotes"]))
                except (KeyError, TypeError, ValueError):
                    logger.warning("skipping malformed vote entry: %r", item)
        return votes

    async def fetch_icons(self, universe_ids: Sequence[int]) -> dict[int, str]:
        """Icon image URLs; games whose icon is missing or not ready are left out."""
        icons: dict[int, str] = {}
        for batch in _batches(universe_ids, ICONS_BATCH_SIZE):
            params = {**_ids_param(batch), "size": "128x128", "format": "Webp", "isCircular": "false"}
            payload = await self._get_json(ICONS_URL, params, self._icons_bucket)
            for item in _list_field(payload, "data", ICONS_URL):
                try:
                    url = _text(item.get("imageUrl"))
                    if item.get("state") == "Completed" and url.startswith("https://"):
                        icons[int(item["targetId"])] = url
                except (AttributeError, KeyError, TypeError, ValueError):
                    logger.warning("skipping malformed icon entry: %r", item)
        return icons

    async def _fetch_detail_batch(self, batch: list[int]) -> list[GameDetail]:
        try:
            payload = await self._get_json(GAMES_URL, _ids_param(batch), self._games_bucket)
        except RobloxAPIError as exc:
            if exc.status != 400:
                raise
            if len(batch) == 1:
                logger.warning("dropping universe %d: %s", batch[0], exc)
                return []
            middle = len(batch) // 2
            first = await self._fetch_detail_batch(batch[:middle])
            return first + await self._fetch_detail_batch(batch[middle:])
        details: list[GameDetail] = []
        for item in _list_field(payload, "data", GAMES_URL):
            detail = _parse_detail(item)
            if detail is not None:
                details.append(detail)
        return details

    async def _get_json(self, url: str, params: Mapping[str, str], bucket: TokenBucket) -> Any:
        attempts = rate_limits = server_errors = 0
        while True:
            await bucket.acquire()
            attempts += 1
            self.stats.request_count += 1
            status: int | None = None
            try:
                response = await self._http.get(url, params=params)
            except httpx.TransportError as exc:
                failure = f"{type(exc).__name__}: {exc}"
            except httpx.HTTPError as exc:
                raise RobloxAPIError(f"request to {url} failed: {exc}", url=url) from exc
            else:
                status = response.status_code
                if response.is_success:
                    try:
                        return response.json()
                    except ValueError as exc:
                        raise RobloxAPIError(f"invalid JSON from {url}", status=status, url=url) from exc
                failure = f"HTTP {status}"

            if status == 429:
                self.stats.rate_limited_count += 1
                delay = max(_retry_after(response), min(60, 5 * 2**rate_limits)) + random.uniform(0, 1)
                rate_limits += 1
                # Penalise even when giving up, so other callers of this endpoint back off too.
                bucket.penalize(delay)
                if attempts >= RATE_LIMIT_ATTEMPTS:
                    raise RobloxAPIError(f"rate limited by {url} after {attempts} attempts", status=status, url=url)
            elif status is None or status in RETRYABLE_STATUSES:
                delay = min(30, 2**server_errors) + random.uniform(0, 1)
                server_errors += 1
                if server_errors >= SERVER_ERROR_ATTEMPTS or attempts >= RATE_LIMIT_ATTEMPTS:
                    raise RobloxAPIError(f"{failure} from {url} after {attempts} attempts", status=status, url=url)
                await self._sleep(delay)
            else:
                raise RobloxAPIError(f"{failure} from {url}: {response.text[:200]}", status=status, url=url)


def _retry_after(response: httpx.Response) -> float:
    try:
        seconds = float(response.headers.get("retry-after", ""))
    except ValueError:
        return 0.0
    return seconds if math.isfinite(seconds) and seconds > 0 else 0.0


def _batches(universe_ids: Sequence[int], size: int) -> list[list[int]]:
    unique = list(dict.fromkeys(universe_ids))
    return [unique[start : start + size] for start in range(0, len(unique), size)]


def _ids_param(batch: Sequence[int]) -> dict[str, str]:
    return {"universeIds": ",".join(str(universe_id) for universe_id in batch)}


def _list_field(payload: Any, key: str, url: str) -> list[Any]:
    value = payload.get(key) if isinstance(payload, Mapping) else None
    if not isinstance(value, list):
        raise RobloxAPIError(f"unexpected response from {url}: no '{key}' list", url=url)
    return value


def _text(value: Any) -> str:
    """Coerce to a string SQLite can store; lone surrogates are replaced."""
    if value is None:
        return ""
    return str(value).encode("utf-8", "replace").decode("utf-8")


def _timestamp(value: str) -> int:
    return int(datetime.fromisoformat(value).timestamp())


def _parse_discovered(entries: Any, source: str) -> list[DiscoveredGame]:
    games: list[DiscoveredGame] = []
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, Mapping) or entry.get("isSponsored") is True:
            continue
        try:
            games.append(DiscoveredGame(int(entry["universeId"]), int(entry.get("playerCount") or 0), source))
        except (KeyError, TypeError, ValueError):
            logger.warning("skipping malformed discovery entry from %s: %r", source, entry)
    return games


def _parse_detail(item: Any) -> GameDetail | None:
    """Parse one `v1/games` entry; None if a required value is missing (never invented as 0)."""
    try:
        creator = item.get("creator") or {}
        creator_id = creator.get("id")
        return GameDetail(
            universe_id=int(item["id"]),
            root_place_id=int(item["rootPlaceId"]),
            title=_text(item.get("name")),
            description=_text(item.get("description")),
            creator_id=None if creator_id is None else int(creator_id),
            creator_name=_text(creator.get("name")),
            creator_type=_text(creator.get("type")),
            genre=_text(item.get("genre")),
            genre_l1=_text(item.get("genre_l1")),
            genre_l2=_text(item.get("genre_l2")),
            ccu=int(item["playing"]),
            visits=int(item["visits"]),
            favorites=int(item["favoritedCount"]),
            created_at=_timestamp(item["created"]),
            updated_at=_timestamp(item["updated"]),
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        logger.warning("skipping malformed game entry: %.300r", item)
        return None
