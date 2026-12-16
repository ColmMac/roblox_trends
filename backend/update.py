"""One unattended update, for a system scheduler: `python -m backend.update`.

Writes to update.log next to the database, because a scheduled run has no console.
"""

import argparse
import asyncio
import logging
import sys
import time
from collections.abc import Awaitable, Callable
from logging.handlers import RotatingFileHandler

from backend import db as database
from backend.config import Settings
from backend.ingest import run_poll
from backend.models import PollResult
from backend.poll_lock import PollInProgressError

logger = logging.getLogger("backend.update")

# Skip a scheduled run right after a manual one: two snapshots that close add nothing.
MIN_AGE_SECONDS = 3_600
# A computer that has just woken up may not have a network connection yet.
ATTEMPTS = 3
RETRY_DELAY_SECONDS = 300


async def update(
    settings: Settings,
    *,
    force: bool = False,
    poll: Callable[..., Awaitable[PollResult]] = run_poll,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    now: Callable[[], float] = time.time,
) -> bool:
    """Poll unless the data is already recent. Returns False if every attempt failed."""
    db = await database.open_db(settings.db_path)
    try:
        last_success = await database.latest_good_run_finished_at(db)
    finally:
        await db.close()
    if not force and last_success is not None and now() - last_success < MIN_AGE_SECONDS:
        logger.info("skipped: the data is only %d minutes old", (now() - last_success) // 60)
        return True

    for attempt in range(1, ATTEMPTS + 1):
        try:
            result = await poll(settings, "auto")
        except PollInProgressError:
            logger.info("skipped: another poll is already running")
            return True
        if result.status != "failed":
            logger.info("%s: %d games updated", result.status, result.snapshots_written)
            if result.error:
                logger.warning("incomplete: %s", result.error)
            return True
        logger.error("attempt %d of %d failed: %s", attempt, ATTEMPTS, result.error)
        if attempt < ATTEMPTS:
            await sleep(RETRY_DELAY_SECONDS)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Update the tracker's data once.")
    parser.add_argument("--force", action="store_true", help="poll even if the data is recent")
    args = parser.parse_args()

    settings = Settings.from_env()
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        RotatingFileHandler(
            settings.db_path.with_name("update.log"), maxBytes=500_000, backupCount=1, encoding="utf-8"
        )
    ]
    if sys.stderr is not None:  # None under pythonw.exe
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)
    logging.getLogger("httpx").setLevel(logging.WARNING)

    try:
        return 0 if asyncio.run(update(settings, force=args.force)) else 1
    except Exception:
        logger.exception("update crashed")
        return 1


if __name__ == "__main__":
    sys.exit(main())
