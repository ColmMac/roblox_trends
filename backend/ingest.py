"""One poll: discover games, fetch details and votes, persist a snapshot of each."""

import asyncio
import logging
import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Literal

from backend import db as database
from backend.config import Settings
from backend.models import DiscoveredGame, GameDetail, PollProgress, PollResult, VoteCount
from backend.poll_lock import poll_lock
from backend.roblox.client import PartialDiscoveryError, RobloxAPIError, RobloxClient

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[PollProgress], None]

CHUNK_SIZE = 100
MAX_ERROR_LENGTH = 1_000
SECONDS_PER_DAY = 86_400


def _tier(source: str) -> int:
    kind, _, name = source.partition(":")
    if kind != "sort":
        return 2
    return 0 if name in ("up-and-coming", "top-trending") or name.startswith("trending-in-") else 1


def _rank(game: DiscoveredGame) -> tuple[int, int, int]:
    return (_tier(game.source), -game.player_count, game.universe_id)


def _best_entries(discovered: Sequence[DiscoveredGame], limit: int) -> list[DiscoveredGame]:
    """One entry per game, from its best-tier source, in polling order."""
    best: dict[int, DiscoveredGame] = {}
    for game in discovered:
        current = best.get(game.universe_id)
        if current is None or _rank(game) < _rank(current):
            best[game.universe_id] = game
    return sorted(best.values(), key=_rank)[: max(0, limit)]


def prioritize(discovered: Sequence[DiscoveredGame], limit: int) -> list[int]:
    """Unique universe IDs ordered by source tier, then player count."""
    return [game.universe_id for game in _best_entries(discovered, limit)]


def _read_keywords(path: Path) -> list[str]:
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    keywords = (line.split("#", 1)[0].strip() for line in lines)
    return list(dict.fromkeys(keyword for keyword in keywords if keyword))


async def _discover(settings: Settings, client: RobloxClient, errors: list[str]) -> list[DiscoveredGame]:
    """Query every source; a failing one is recorded in `errors` and skipped."""
    discovered: list[DiscoveredGame] = []

    def record(source: str, exc: Exception) -> None:
        logger.warning("discovery source %s failed: %s", source, exc)
        errors.append(f"{source}: {exc}")

    try:
        discovered.extend(await client.fetch_sort_games())
    except PartialDiscoveryError as exc:
        discovered.extend(exc.games)
        record("sorts", exc)
    except RobloxAPIError as exc:
        record("sorts", exc)

    try:
        keywords = _read_keywords(settings.seed_keywords_path)
    except (OSError, UnicodeError) as exc:
        record("seed keywords", exc)
        keywords = []
    for keyword in keywords:
        try:
            discovered.extend(await client.search_games(keyword))
        except RobloxAPIError as exc:
            record(f"search:{keyword}", exc)
    return discovered


async def _fetch_chunk(
    settings: Settings, client: RobloxClient, chunk: Sequence[int], errors: list[str]
) -> tuple[list[GameDetail], dict[int, VoteCount], dict[int, str]]:
    """Fetch details, votes and icons concurrently; one failed batch does not lose the others."""
    size = settings.games_batch_size
    results = await asyncio.gather(
        client.fetch_icons(chunk),
        client.fetch_votes(chunk),
        *(client.fetch_game_details(chunk[start : start + size]) for start in range(0, len(chunk), size)),
        return_exceptions=True,
    )
    icon_result, *results = results
    if isinstance(icon_result, RobloxAPIError):
        # Cosmetic, so the poll still counts as complete.
        logger.warning("icons batch failed: %s", icon_result)
    elif isinstance(icon_result, BaseException):
        raise icon_result
    for index, result in enumerate(results):
        if isinstance(result, RobloxAPIError):
            label = "votes" if index == 0 else "details"
            logger.warning("%s batch failed: %s", label, result)
            errors.append(f"{label}: {result}")
        elif isinstance(result, BaseException):
            raise result
    vote_result, *detail_results = results
    votes: dict[int, VoteCount] = vote_result if isinstance(vote_result, dict) else {}
    details = [detail for batch in detail_results if isinstance(batch, list) for detail in batch]
    return details, votes, icon_result if isinstance(icon_result, dict) else {}


async def run_poll(
    settings: Settings,
    trigger: Literal["manual", "auto", "cli"],
    *,
    client: RobloxClient | None = None,
    max_games: int | None = None,
    on_progress: ProgressCallback | None = None,
    now: Callable[[], float] = time.time,
) -> PollResult:
    """Run one poll. Failures are reported in the result; cancellation is re-raised.

    Raises PollInProgressError if another poll on the same database is running.
    """
    with poll_lock(settings.db_path):
        return await _run_locked_poll(settings, trigger, client, max_games, on_progress, now)


async def _run_locked_poll(
    settings: Settings,
    trigger: Literal["manual", "auto", "cli"],
    client: RobloxClient | None,
    max_games: int | None,
    on_progress: ProgressCallback | None,
    now: Callable[[], float],
) -> PollResult:
    db = await database.open_db(settings.db_path)
    active: RobloxClient | None = client
    try:
        started_at = int(now())
        # This process holds the lock, so a run still marked as running is dead.
        await database.fail_interrupted_runs(db, started_at)
        run_id = await database.create_poll_run(db, trigger, started_at)

        errors: list[str] = []
        discovered_count = planned = done = written = 0
        # A caller's client may already have made requests; count only this run's.
        requests_before = 0 if client is None else client.stats.request_count
        limited_before = 0 if client is None else client.stats.rate_limited_count

        def counters() -> dict[str, int]:
            return {
                "games_discovered": discovered_count,
                "games_planned": planned,
                "snapshots_written": written,
                "request_count": 0 if active is None else active.stats.request_count - requests_before,
                "rate_limited_count": 0 if active is None else active.stats.rate_limited_count - limited_before,
            }

        def report(phase: Literal["discovering", "fetching"]) -> None:
            if on_progress is not None:
                on_progress(PollProgress(run_id, phase, planned, done))

        try:
            if active is None:
                active = RobloxClient(settings)
            report("discovering")
            entries = _best_entries(await _discover(settings, active, errors), settings.discovery_limit)
            sources = {game.universe_id: game.source for game in entries}
            discovered_count = len(entries)

            ids = [game.universe_id for game in entries]
            ids += await database.carryover_ids(
                db,
                seen_since=started_at - settings.carryover_max_age_days * SECONDS_PER_DAY,
                min_ccu=settings.carryover_min_ccu,
                exclude=set(sources),
                limit=settings.carryover_limit,
            )
            if max_games is not None:
                ids = ids[: max(0, max_games)]
            planned = len(ids)
            await database.update_poll_run(db, run_id, **counters())
            report("fetching")

            for start in range(0, len(ids), CHUNK_SIZE):
                chunk = ids[start : start + CHUNK_SIZE]
                details, votes, icons = await _fetch_chunk(settings, active, chunk, errors)
                written += await database.write_chunk(db, run_id, started_at, details, votes, sources, icons)
                done += len(chunk)
                await database.update_poll_run(db, run_id, **counters())
                report("fetching")
        except asyncio.CancelledError:
            await database.update_poll_run(
                db, run_id, status="failed", error="cancelled", finished_at=int(now()), **counters()
            )
            raise
        except Exception as exc:
            logger.exception("poll %d failed unexpectedly", run_id)
            errors.insert(0, f"{type(exc).__name__}: {exc}")

        status: Literal["success", "partial", "failed"]
        if written == 0:
            status = "failed"
            if not errors:
                errors.append("no snapshots were written")
        else:
            status = "partial" if errors else "success"
        error = "; ".join(errors)[:MAX_ERROR_LENGTH] or None
        final = counters()
        await database.update_poll_run(db, run_id, status=status, error=error, finished_at=int(now()), **final)
        return PollResult(run_id=run_id, status=status, error=error, **final)
    finally:
        try:
            if client is None and active is not None:
                await active.__aexit__(None, None, None)
        finally:
            await db.close()
