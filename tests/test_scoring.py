import random

import pytest

from backend.models import Snapshot
from backend.scoring import (
    BASELINE_SLACK,
    WINDOW_24H,
    WINDOW_72H,
    breakout_score,
    ccu_slope_per_hour,
    like_ratio,
    market_ratios,
    per_visit,
    score_games,
    select_baseline,
    window_growth,
)

NOW = 1_800_000_000
HOUR = 3600
DAY_EDGE = WINDOW_24H + BASELINE_SLACK


def snap(
    ccu: int = 100,
    *,
    ago: int = 0,
    uid: int = 1,
    visits: int = 1_000_000,
    favorites: int = 0,
    up: int | None = 0,
    down: int | None = 0,
) -> Snapshot:
    return Snapshot(uid, NOW - ago, ccu, visits, favorites, up, down)


@pytest.mark.parametrize(
    ("values", "adjusted_pct", "expected"),
    [
        ((800, 40000, 1200, 90, 10), None, 89.04),
        ((800, 40000, 1200, 90, 10), 1500.0, 90.01),
        ((5000, 10000000, 100000, 9000, 1000), 0.0, 28.16),
        ((50, 500, 0, 0, 0), None, 45.54),
        ((0, 0, 0, 0, 0), None, 0.0),
    ],
)
def test_breakout_score_table(values: tuple[int, ...], adjusted_pct: float | None, expected: float) -> None:
    ccu, visits, favorites, up, down = values
    latest = snap(ccu, visits=visits, favorites=favorites, up=up, down=down)
    assert breakout_score(latest, adjusted_pct) == pytest.approx(expected, abs=0.01)


def test_ratios_are_none_when_unknown() -> None:
    assert like_ratio(7, 1) == 87.5
    assert like_ratio(0, 0) is None
    assert like_ratio(None, 5) is None
    assert like_ratio(5, None) is None
    assert per_visit(5, 0) is None
    assert per_visit(5, 10) == 0.5


def test_null_votes_score_as_neutral_quality() -> None:
    few = snap(800, visits=40_000, up=19, down=0)
    null = snap(800, visits=40_000, up=None, down=None)
    assert breakout_score(null, None) == breakout_score(few, None)
    assert score_games({1: [null]})[1].like_ratio is None


def test_select_baseline_bounds() -> None:
    history = [snap(ago=age) for age in (0, 1199, 1200, DAY_EDGE, DAY_EDGE + 1, WINDOW_72H + BASELINE_SLACK + 1)]
    assert select_baseline(history, WINDOW_24H).timestamp == NOW - DAY_EDGE
    assert select_baseline(history, WINDOW_72H).timestamp == NOW - DAY_EDGE - 1
    assert select_baseline(history[:2], WINDOW_24H) is None
    assert select_baseline([], WINDOW_24H) is None


def test_single_snapshot_is_cold_start() -> None:
    metrics = score_games({1: [snap()]})[1]
    assert metrics.is_cold_start
    assert metrics.growth_24h is None and metrics.growth_72h is None
    assert metrics.ccu_slope_per_hour is None
    assert metrics.snapshot_count == 1


@pytest.mark.parametrize("age", [300, WINDOW_72H + BASELINE_SLACK + 1])
def test_too_recent_or_too_old_snapshot_is_cold_start(age: int) -> None:
    metrics = score_games({1: [snap(50, ago=age), snap(800)]})[1]
    assert metrics.is_cold_start
    assert metrics.growth_72h is None
    assert metrics.ccu_slope_per_hour is None


def test_empty_history_is_omitted() -> None:
    assert score_games({}) == {}
    assert list(score_games({1: [], 2: [snap(uid=2)]})) == [2]


def test_zero_visits_and_zero_ccu() -> None:
    metrics = score_games({1: [snap(0, visits=0, ago=HOUR), snap(0, visits=0)]})[1]
    assert metrics.ccu_per_visit is None and metrics.favorites_per_visit is None
    assert metrics.breakout_score == 0.0
    assert not metrics.is_early_jump and not metrics.is_validated_traction
    assert metrics.growth_24h.pct == -100.0


def test_zero_baseline_uses_floor_but_real_delta() -> None:
    growth = window_growth(snap(100), snap(0, ago=HOUR), 1.0)
    assert (growth.baseline_ccu, growth.delta, growth.pct) == (0, 100, 900.0)


def test_slope_is_least_squares_per_hour_over_72h() -> None:
    history = [snap(9999, ago=WINDOW_72H + 1), snap(100, ago=2 * HOUR), snap(200, ago=HOUR), snap(300)]
    assert ccu_slope_per_hour(history) == pytest.approx(100.0)
    assert ccu_slope_per_hour([]) is None


def test_one_game_market_growth_jump() -> None:
    metrics = score_games({1: [snap(50, ago=12 * HOUR), snap(800)]})[1]
    assert metrics.growth_24h.pct == 1500
    assert metrics.growth_24h.market_ratio == 1.0
    assert metrics.growth_72h.pct == 1500
    assert not metrics.is_cold_start
    assert metrics.is_early_jump and metrics.early_jump_reason == "growth"


def _market(count: int) -> dict[int, list[Snapshot]]:
    return {uid: [snap(100, ago=HOUR, uid=uid), snap(150, uid=uid)] for uid in range(1, count + 1)}


def test_market_adjustment_isolates_the_outlier() -> None:
    histories = _market(40)
    histories[99] = [snap(100, ago=HOUR, uid=99), snap(450, uid=99)]
    result = score_games(histories)
    assert result[99].growth_24h.market_ratio == 1.5
    assert result[99].growth_24h.adjusted_pct == 200
    assert result[99].early_jump_reason == "growth"
    assert all(result[uid].early_jump_reason != "growth" for uid in range(1, 41))


def test_market_needs_thirty_distinct_games() -> None:
    pairs = [(history[0], history[1]) for history in _market(29).values()]
    assert market_ratios(pairs * 2) == {(NOW - HOUR, NOW): 1.0}
    pairs = [(history[0], history[1]) for history in _market(30).values()]
    assert market_ratios(pairs) == {(NOW - HOUR, NOW): 1.5}


def test_market_ignores_small_games_and_zero_median() -> None:
    small = [(snap(99, ago=HOUR, uid=uid), snap(999, uid=uid)) for uid in range(30)]
    dead = [(snap(100, ago=HOUR, uid=uid), snap(0, uid=uid)) for uid in range(30)]
    assert market_ratios(small) == {(NOW - HOUR, NOW): 1.0}
    assert market_ratios(dead) == {(NOW - HOUR, NOW): 1.0}


def test_market_includes_games_with_an_older_baseline() -> None:
    histories = {
        uid: [snap(100, ago=2 * HOUR, uid=uid), *history] for uid, history in _market(40).items()
    }
    histories[99] = [snap(100, ago=HOUR, uid=99), snap(450, uid=99)]  # first seen one poll ago
    assert score_games(histories)[99].growth_24h.market_ratio == 1.5


def test_declining_high_ratio_game_is_not_early_jump() -> None:
    declining = score_games({1: [snap(1000, ago=HOUR, visits=10_000), snap(600, visits=10_000)]})[1]
    assert declining.growth_72h.adjusted_pct == -40
    assert not declining.is_early_jump
    boundary = score_games({1: [snap(100, ago=HOUR, visits=10_000), snap(80, visits=10_000)]})[1]
    assert not boundary.is_early_jump
    mild = score_games({1: [snap(100, ago=HOUR, visits=10_000), snap(81, visits=10_000)]})[1]
    assert mild.early_jump_reason == "ccu_per_visit"


def test_early_jump_thresholds() -> None:
    def reason(ccu: int, visits: int) -> str | None:
        return score_games({1: [snap(ccu, visits=visits)]})[1].early_jump_reason

    assert reason(50, 1000) == "ccu_per_visit"
    assert reason(49, 1000) is None
    assert reason(50, 999) is None
    assert reason(100, 100_001) is None


@pytest.mark.parametrize(("ccu", "expected"), [(1999, False), (2000, True), (25_000, True), (25_001, False)])
def test_traction_ccu_bounds(ccu: int, expected: bool) -> None:
    metrics = score_games({1: [snap(ccu, favorites=5000)]})[1]
    assert metrics.is_validated_traction is expected
    assert metrics.traction_provisional is expected


@pytest.mark.parametrize(("previous", "expected"), [(2900, True), (3000, False), (3100, False)])
def test_traction_with_history_requires_growth(previous: int, expected: bool) -> None:
    history = [snap(previous, ago=HOUR, favorites=5000), snap(3000, favorites=5000)]
    metrics = score_games({1: history})[1]
    assert metrics.is_validated_traction is expected
    assert not metrics.traction_provisional


def test_game_can_be_in_both_categories() -> None:
    metrics = score_games({1: [snap(3000, visits=100_000, favorites=500)]})[1]
    assert metrics.is_early_jump and metrics.is_validated_traction


def test_input_order_does_not_matter() -> None:
    rng = random.Random(1)
    histories = {
        uid: [snap(rng.randint(0, 5000), ago=age, uid=uid) for age in (80 * HOUR, 30 * HOUR, 5 * HOUR, 0)]
        for uid in range(1, 41)
    }
    shuffled = {
        uid: rng.sample(history, len(history)) for uid, history in rng.sample(list(histories.items()), 40)
    }
    assert score_games(shuffled) == score_games(histories)


@pytest.mark.parametrize("jitter", [-90, 0, 90])
def test_six_hourly_polls_always_compare_with_a_day_ago(jitter: int) -> None:
    history = [snap(ago=hours * HOUR + (jitter if hours else 0)) for hours in range(0, 97, 6)]
    assert select_baseline(history, WINDOW_24H).timestamp == NOW - WINDOW_24H - jitter
    assert select_baseline(history, WINDOW_72H).timestamp == NOW - WINDOW_72H - jitter
