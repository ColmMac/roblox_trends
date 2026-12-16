import asyncio

import pytest

from backend.roblox.rate_limiter import TokenBucket


class FakeTime:
    def __init__(self) -> None:
        self.now = 1000.0

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds
        await asyncio.sleep(0)


async def acquire_times(bucket: TokenBucket, fake: FakeTime, count: int) -> list[float]:
    times = []
    for _ in range(count):
        await bucket.acquire()
        times.append(fake.now - 1000.0)
    return times


async def test_burst_then_spacing_at_rate() -> None:
    fake = FakeTime()
    bucket = TokenBucket(0.5, 3, clock=fake.clock, sleep=fake.sleep)
    assert await acquire_times(bucket, fake, 6) == pytest.approx([0, 0, 0, 2, 4, 6])


async def test_games_rate_never_bursts() -> None:
    fake = FakeTime()
    bucket = TokenBucket(0.1667, 1, clock=fake.clock, sleep=fake.sleep)
    fake.now += 3600
    times = await acquire_times(bucket, fake, 3)
    assert times[1] - times[0] == pytest.approx(1 / 0.1667)
    assert times[2] - times[1] == pytest.approx(1 / 0.1667)


async def test_penalize_delays_a_waiting_caller() -> None:
    fake = FakeTime()
    penalized = False

    async def sleep(seconds: float) -> None:
        nonlocal penalized
        if not penalized:
            penalized = True
            bucket.penalize(30)  # arrives while the caller is already waiting
        await fake.sleep(seconds)

    bucket = TokenBucket(1.0, 1, clock=fake.clock, sleep=sleep)
    await bucket.acquire()
    await bucket.acquire()
    assert fake.now - 1000.0 >= 30


async def test_overlapping_penalties_keep_the_later_deadline() -> None:
    fake = FakeTime()
    bucket = TokenBucket(1.0, 2, clock=fake.clock, sleep=fake.sleep)
    bucket.penalize(20)
    bucket.penalize(5)
    await bucket.acquire()
    assert fake.now - 1000.0 >= 20


async def test_callers_are_served_in_arrival_order() -> None:
    fake = FakeTime()
    bucket = TokenBucket(1.0, 1, clock=fake.clock, sleep=fake.sleep)
    served: list[int] = []

    async def caller(number: int) -> None:
        await bucket.acquire()
        served.append(number)

    await asyncio.gather(*(caller(number) for number in range(5)))
    assert served == [0, 1, 2, 3, 4]


@pytest.mark.parametrize(("rate", "capacity"), [(0, 1), (1, 0)])
def test_rejects_settings_that_would_never_grant_a_token(rate: float, capacity: float) -> None:
    with pytest.raises(ValueError):
        TokenBucket(rate, capacity)
