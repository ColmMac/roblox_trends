from pathlib import Path

import pytest

from backend import db as database
from backend.config import Settings
from backend.models import PollResult
from backend.poll_lock import PollInProgressError
from backend.update import MIN_AGE_SECONDS, RETRY_DELAY_SECONDS, update

NOW = 1_000_000


class FakePoll:
    def __init__(self, *outcomes: str | Exception) -> None:
        self.outcomes = list(outcomes)
        self.calls = 0

    async def __call__(self, settings: Settings, trigger: str) -> PollResult:
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return PollResult(1, outcome, 0, 0, 0, 0, 0, None)


async def run(tmp_path: Path, poll: FakePoll, *, age: int | None = None, force: bool = False) -> tuple[bool, list]:
    settings = Settings(db_path=tmp_path / "t.db")
    if age is not None:
        db = await database.open_db(settings.db_path)
        run_id = await database.create_poll_run(db, "manual", NOW - age)
        await database.update_poll_run(db, run_id, status="success", finished_at=NOW - age)
        await db.close()
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    return await update(settings, force=force, poll=poll, sleep=sleep, now=lambda: NOW), sleeps


@pytest.mark.parametrize(
    "age,force,calls", [(None, False, 1), (MIN_AGE_SECONDS - 1, False, 0), (MIN_AGE_SECONDS, False, 1), (5, True, 1)]
)
async def test_recent_data_is_skipped_unless_forced(tmp_path: Path, age: int | None, force: bool, calls: int) -> None:
    poll = FakePoll("success")
    assert await run(tmp_path, poll, age=age, force=force) == (True, [])
    assert poll.calls == calls


async def test_failures_are_retried_then_reported(tmp_path: Path) -> None:
    assert await run(tmp_path, FakePoll("failed", "partial")) == (True, [RETRY_DELAY_SECONDS])
    poll = FakePoll("failed", "failed", "failed")
    assert await run(tmp_path, poll) == (False, [RETRY_DELAY_SECONDS] * 2)
    assert poll.calls == 3


async def test_a_running_poll_is_left_alone(tmp_path: Path) -> None:
    assert await run(tmp_path, FakePoll(PollInProgressError("busy"))) == (True, [])
