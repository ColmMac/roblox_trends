"""Run one real poll against live Roblox and check the stored data."""

import argparse
import asyncio
import logging
import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config import Settings  # noqa: E402
from backend.db import open_db  # noqa: E402
from backend.ingest import run_poll  # noqa: E402
from backend.models import PollProgress, PollResult  # noqa: E402

MIN_DISCOVERED = 200
MIN_COVERAGE = 0.9


def print_progress(progress: PollProgress) -> None:
    if progress.phase == "discovering":
        print("discovering games...", flush=True)
    else:
        print(f"fetched {progress.games_done} / {progress.games_planned}", flush=True)


async def report_and_check(settings: Settings, result: PollResult) -> str | None:
    """Print the poll summary; return why the smoke test failed, or None."""
    db = await open_db(settings.db_path)
    try:
        print(f"status: {result.status}")
        if result.error:
            print(f"error: {result.error}")
        print(f"requests: {result.request_count}  429s: {result.rate_limited_count}")
        print(
            f"discovered: {result.games_discovered}  planned: {result.games_planned}  "
            f"snapshots written: {result.snapshots_written}"
        )
        for table in ("poll_runs", "games", "snapshots"):
            async with db.execute(f"SELECT COUNT(*) FROM {table}") as cursor:
                row = await cursor.fetchone()
            print(f"rows in {table}: {row[0]}")

        print("top 10 games by CCU:")
        async with db.execute(
            "SELECT g.title, g.creator_name, s.ccu, s.visits FROM snapshots AS s "
            "JOIN games AS g USING (universe_id) WHERE s.poll_run_id = ? "
            "ORDER BY s.ccu DESC, g.universe_id LIMIT 10",
            (result.run_id,),
        ) as cursor:
            top = await cursor.fetchall()
        for rank, row in enumerate(top, start=1):
            print(
                f"{rank:>2}. {row['ccu']:>9,} CCU  {row['visits']:>15,} visits  "
                f"{row['title']} ({row['creator_name']})"
            )

        async with db.execute(
            "SELECT COUNT(*) FROM snapshots AS s JOIN games AS g USING (universe_id) "
            "WHERE s.poll_run_id = ? AND s.visits > 0 AND s.upvotes IS NOT NULL "
            "AND s.downvotes IS NOT NULL AND g.creator_name != ''",
            (result.run_id,),
        ) as cursor:
            complete = (await cursor.fetchone())[0]
    finally:
        await db.close()

    if result.status not in ("success", "partial"):
        return f"poll status is {result.status}"
    if result.games_discovered < MIN_DISCOVERED:
        return f"only {result.games_discovered} games discovered, expected at least {MIN_DISCOVERED}"
    if result.snapshots_written < MIN_COVERAGE * result.games_planned:
        return f"only {result.snapshots_written} of {result.games_planned} planned games have a snapshot"
    if complete == 0:
        return "no stored game has visits, votes and a creator"
    return None


async def smoke(settings: Settings, max_games: int | None) -> str | None:
    result = await run_poll(settings, "cli", max_games=max_games, on_progress=print_progress)
    return await report_and_check(settings, result)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=100, help="maximum games to fetch (default: 100)")
    parser.add_argument("--full", action="store_true", help="fetch every planned game; ignores --limit")
    parser.add_argument("--db", type=Path, default=Path("data/smoke.db"), help="database path")
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be at least 1")

    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    try:
        settings = replace(Settings.from_env(), db_path=args.db)
        failure = asyncio.run(smoke(settings, None if args.full else args.limit))
    except Exception as exc:
        logging.exception("smoke test crashed")
        failure = f"{type(exc).__name__}: {exc}"

    if failure is None:
        print("SMOKE TEST PASSED")
        return 0
    print(f"SMOKE TEST FAILED: {failure}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
