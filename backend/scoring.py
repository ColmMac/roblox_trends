"""Velocity, retention and breakout scoring. Pure functions: no I/O, no clock."""

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from statistics import median
from typing import Literal

from backend.models import Snapshot

MIN_BASELINE_AGE = 1200  # seconds; ignore snapshots closer than 20 minutes
WINDOW_24H, WINDOW_72H = 86_400, 259_200
BASELINE_CCU_FLOOR = 10
MARKET_MIN_BASELINE_CCU = 100
MARKET_MIN_GAMES = 30
VISITS_FLOOR = 1_000
# Polls six hours apart start a few seconds early or late. Without this allowance the one from a
# day ago would randomly fall outside the 24h window, leaving an 18h baseline.
BASELINE_SLACK = 1_800
HISTORY_WINDOW = WINDOW_72H + BASELINE_SLACK

EARLY_MIN_CCU = 50
EARLY_MIN_DELTA = 50
EARLY_MIN_ADJUSTED_PCT = 50.0
EARLY_MIN_CCU_PER_VISIT = 0.001
EARLY_MAX_DECLINE_PCT = -20.0

TRACTION_MIN_CCU, TRACTION_MAX_CCU = 2_000, 25_000
TRACTION_MIN_FAV_PER_VISIT = 0.005

_MIN_QUALITY_VOTES = 20
# Keeps float noise (80/100 -> -19.999999999999996%) from crossing an exact threshold.
_PCT_PRECISION = 9


@dataclass(frozen=True, slots=True)
class WindowGrowth:
    baseline_at: int
    baseline_ccu: int
    delta: int  # current - baseline
    pct: float  # raw growth
    market_ratio: float  # 1.0 when unknown
    adjusted_pct: float  # growth relative to the market


@dataclass(frozen=True, slots=True)
class GameMetrics:
    universe_id: int
    captured_at: int
    ccu: int
    visits: int
    favorites: int
    upvotes: int | None
    downvotes: int | None
    like_ratio: float | None
    ccu_per_visit: float | None
    favorites_per_visit: float | None
    growth_24h: WindowGrowth | None
    growth_72h: WindowGrowth | None
    ccu_slope_per_hour: float | None
    snapshot_count: int
    is_cold_start: bool
    breakout_score: float
    is_early_jump: bool
    early_jump_reason: Literal["growth", "ccu_per_visit"] | None
    is_validated_traction: bool
    traction_provisional: bool

    @property
    def best_adjusted_pct(self) -> float | None:
        """The higher market-adjusted growth of the two windows."""
        windows = (self.growth_24h, self.growth_72h)
        return max((growth.adjusted_pct for growth in windows if growth is not None), default=None)


def _clamp(value: float) -> float:
    return min(1.0, max(0.0, value))


def like_ratio(upvotes: int | None, downvotes: int | None) -> float | None:
    if upvotes is None or downvotes is None or upvotes + downvotes == 0:
        return None
    return 100 * upvotes / (upvotes + downvotes)


def per_visit(value: int, visits: int) -> float | None:
    return value / visits if visits > 0 else None


def select_baseline(history: Sequence[Snapshot], window: int) -> Snapshot | None:
    """Oldest snapshot within `window` (plus slack) of the latest, at least MIN_BASELINE_AGE older."""
    if not history:
        return None
    latest_at = max(snapshot.timestamp for snapshot in history)
    eligible = (
        snapshot
        for snapshot in history
        if latest_at - window - BASELINE_SLACK <= snapshot.timestamp <= latest_at - MIN_BASELINE_AGE
    )
    return min(eligible, key=lambda snapshot: snapshot.timestamp, default=None)


def market_ratios(pairs: Iterable[tuple[Snapshot, Snapshot]]) -> dict[tuple[int, int], float]:
    """Median CCU ratio of the market for each (baseline time, latest time) in `pairs`.

    Each pair is (baseline, latest). A game counts once per key, however often it appears.
    """
    ratios: dict[tuple[int, int], dict[int, float]] = {}
    for baseline, latest in pairs:
        games = ratios.setdefault((baseline.timestamp, latest.timestamp), {})
        if baseline.ccu >= MARKET_MIN_BASELINE_CCU:
            games[latest.universe_id] = latest.ccu / baseline.ccu
    result: dict[tuple[int, int], float] = {}
    for key, games in ratios.items():
        value = median(games.values()) if len(games) >= MARKET_MIN_GAMES else 1.0
        result[key] = value if value > 0 else 1.0
    return result


def window_growth(latest: Snapshot, baseline: Snapshot, market_ratio: float) -> WindowGrowth:
    ratio = latest.ccu / max(baseline.ccu, BASELINE_CCU_FLOOR)
    return WindowGrowth(
        baseline_at=baseline.timestamp,
        baseline_ccu=baseline.ccu,
        delta=latest.ccu - baseline.ccu,
        pct=round((ratio - 1) * 100, _PCT_PRECISION),
        market_ratio=market_ratio,
        adjusted_pct=round((ratio / market_ratio - 1) * 100, _PCT_PRECISION),
    )


def ccu_slope_per_hour(history: Sequence[Snapshot]) -> float | None:
    """Least-squares CCU slope over the 72h ending at the latest snapshot."""
    if not history:
        return None
    latest_at = max(snapshot.timestamp for snapshot in history)
    points = [
        ((snapshot.timestamp - latest_at) / 3600, snapshot.ccu)
        for snapshot in history
        if snapshot.timestamp >= latest_at - WINDOW_72H
    ]
    if len(points) < 2 or -min(x for x, _ in points) * 3600 < MIN_BASELINE_AGE:
        return None
    mean_x = math.fsum(x for x, _ in points) / len(points)
    mean_y = math.fsum(y for _, y in points) / len(points)
    covariance = math.fsum((x - mean_x) * (y - mean_y) for x, y in points)
    variance = math.fsum((x - mean_x) ** 2 for x, _ in points)
    return covariance / variance


def breakout_score(latest: Snapshot, adjusted_pct: float | None) -> float:
    """0-100 score. `adjusted_pct` is None on a cold start."""
    surge = _clamp(math.log10(max(latest.ccu / max(latest.visits, VISITS_FLOOR), 1e-9) / 1e-5) / 3)
    ratio = like_ratio(latest.upvotes, latest.downvotes)
    enough_votes = ratio is not None and latest.upvotes + latest.downvotes >= _MIN_QUALITY_VOTES
    quality = _clamp((ratio - 50) / 50) if enough_votes else 0.5
    retention = _clamp((latest.favorites / latest.visits) / 0.05) if latest.visits > 0 else 0.0
    confidence = _clamp(math.log10(latest.ccu + 1) / 3)
    if adjusted_pct is None:
        weighted = 0.70 * surge + 0.20 * quality + 0.10 * retention
    else:
        velocity = _clamp(math.log2(1 + max(adjusted_pct, 0) / 100) / 4)
        weighted = 0.50 * velocity + 0.25 * surge + 0.15 * quality + 0.10 * retention
    return round(100 * confidence * weighted, 2)


def _early_jump_reason(
    latest: Snapshot, windows: Sequence[WindowGrowth], is_cold_start: bool
) -> Literal["growth", "ccu_per_visit"] | None:
    if latest.ccu < EARLY_MIN_CCU:
        return None
    if any(w.delta >= EARLY_MIN_DELTA and w.adjusted_pct >= EARLY_MIN_ADJUSTED_PCT for w in windows):
        return "growth"
    if latest.visits < VISITS_FLOOR or latest.ccu / latest.visits < EARLY_MIN_CCU_PER_VISIT:
        return None
    if is_cold_start or max(w.adjusted_pct for w in windows) > EARLY_MAX_DECLINE_PCT:
        return "ccu_per_visit"
    return None


def _game_metrics(
    universe_id: int,
    history: Sequence[Snapshot],  # ascending, non-empty
    baselines: tuple[Snapshot | None, Snapshot | None],
    ratios: Mapping[tuple[int, int], float],
) -> GameMetrics:
    latest = history[-1]
    growth_24h, growth_72h = (
        None
        if baseline is None
        else window_growth(latest, baseline, ratios[(baseline.timestamp, latest.timestamp)])
        for baseline in baselines
    )
    windows = [growth for growth in (growth_24h, growth_72h) if growth is not None]
    is_cold_start = growth_72h is None
    best = max((growth.adjusted_pct for growth in windows), default=None)
    favorites_per_visit = per_visit(latest.favorites, latest.visits)
    reason = _early_jump_reason(latest, windows, is_cold_start)
    is_traction = (
        TRACTION_MIN_CCU <= latest.ccu <= TRACTION_MAX_CCU
        and favorites_per_visit is not None
        and favorites_per_visit >= TRACTION_MIN_FAV_PER_VISIT
        and (growth_72h is None or growth_72h.adjusted_pct > 0)
    )
    return GameMetrics(
        universe_id=universe_id,
        captured_at=latest.timestamp,
        ccu=latest.ccu,
        visits=latest.visits,
        favorites=latest.favorites,
        upvotes=latest.upvotes,
        downvotes=latest.downvotes,
        like_ratio=like_ratio(latest.upvotes, latest.downvotes),
        ccu_per_visit=per_visit(latest.ccu, latest.visits),
        favorites_per_visit=favorites_per_visit,
        growth_24h=growth_24h,
        growth_72h=growth_72h,
        ccu_slope_per_hour=ccu_slope_per_hour(history),
        snapshot_count=len(history),
        is_cold_start=is_cold_start,
        breakout_score=breakout_score(latest, best),
        is_early_jump=reason is not None,
        early_jump_reason=reason,
        is_validated_traction=is_traction,
        traction_provisional=is_traction and is_cold_start,
    )


def score_games(histories: Mapping[int, Sequence[Snapshot]]) -> dict[int, GameMetrics]:
    """Metrics for every game with at least one snapshot. Input order is irrelevant."""
    ordered = {
        universe_id: sorted(history, key=lambda snapshot: snapshot.timestamp)
        for universe_id, history in histories.items()
        if history
    }
    baselines = {
        universe_id: (select_baseline(history, WINDOW_24H), select_baseline(history, WINDOW_72H))
        for universe_id, history in ordered.items()
    }
    needed = {
        (baseline.timestamp, ordered[universe_id][-1].timestamp)
        for universe_id, chosen in baselines.items()
        for baseline in chosen
        if baseline is not None
    }
    # The market for a period is every game polled at both ends of it, not only the games
    # that happen to use its start as their own baseline.
    ratios = market_ratios(
        (snapshot, history[-1])
        for history in ordered.values()
        for snapshot in history
        if (snapshot.timestamp, history[-1].timestamp) in needed
    )
    return {
        universe_id: _game_metrics(universe_id, history, baselines[universe_id], ratios)
        for universe_id, history in ordered.items()
    }
