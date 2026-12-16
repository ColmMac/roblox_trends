"""Cached in-memory analysis of the database: metrics, loops, themes and gaps."""

import asyncio
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass

import aiosqlite

from backend import db as database
from backend.gaps import GapInput, GapMatrix, build_gap_matrix
from backend.loops import LoopResult, classify_loops
from backend.models import GameRecord, Snapshot
from backend.scoring import HISTORY_WINDOW, GameMetrics, score_games
from backend.themes import Theme, ThemeInput, analyze_themes

_LoopKey = tuple[int, int]  # (universe_id, hash of the classified text)


@dataclass(frozen=True, slots=True)
class AnalyzedGame:
    record: GameRecord
    metrics: GameMetrics
    loops: LoopResult
    themes: tuple[str, ...]
    is_current: bool  # False once recent polls no longer include the game


@dataclass(frozen=True, slots=True)
class Analysis:
    games: Mapping[int, AnalyzedGame]
    themes: tuple[Theme, ...]
    gaps: GapMatrix
    built_at: int


def _analyze(
    records: Sequence[GameRecord],
    histories: Mapping[int, Sequence[Snapshot]],
    known_loops: Mapping[_LoopKey, LoopResult],
    built_at: int,
) -> tuple[Analysis, dict[_LoopKey, LoopResult]]:
    """The CPU-bound half of a rebuild. Returns the analysis and the next loop cache."""
    # A poll can commit between the two reads, so keep only games present in both.
    metrics = score_games(
        {record.universe_id: histories[record.universe_id] for record in records if record.universe_id in histories}
    )
    scored = [record for record in records if record.universe_id in metrics]

    loop_cache: dict[_LoopKey, LoopResult] = {}
    loops: dict[int, LoopResult] = {}
    for record in scored:
        text = (record.title, record.description, record.genre_l1, record.genre_l2)
        key = (record.universe_id, hash(text))
        result = known_loops.get(key)
        if result is None:
            result = classify_loops(*text)
        loop_cache[key] = loops[record.universe_id] = result

    newest = max((found.captured_at for found in metrics.values()), default=0)
    current = [record for record in scored if metrics[record.universe_id].captured_at >= newest - HISTORY_WINDOW]
    current_ids = {record.universe_id for record in current}
    themes = analyze_themes(
        [
            ThemeInput(
                record.universe_id,
                record.title,
                metrics[record.universe_id].ccu,
                metrics[record.universe_id].breakout_score,
            )
            for record in current
        ]
    )
    gaps = build_gap_matrix(
        [
            GapInput(
                record.universe_id,
                record.title,
                metrics[record.universe_id].ccu,
                loops[record.universe_id].primary,
                themes.by_game.get(record.universe_id, ()),
            )
            for record in current
        ]
    )
    games = {
        record.universe_id: AnalyzedGame(
            record=record,
            metrics=metrics[record.universe_id],
            loops=loops[record.universe_id],
            themes=themes.by_game.get(record.universe_id, ()),
            is_current=record.universe_id in current_ids,
        )
        for record in scored
    }
    return Analysis(games=games, themes=themes.themes, gaps=gaps, built_at=built_at), loop_cache


class AnalysisCache:
    def __init__(self, db: aiosqlite.Connection, *, now: Callable[[], float] = time.time) -> None:
        self._db = db
        self._now = now
        self._lock = asyncio.Lock()
        self._analysis: Analysis | None = None
        self._loops: dict[_LoopKey, LoopResult] = {}
        self._version = 0
        self._built_version = -1

    def invalidate(self) -> None:
        self._version += 1

    async def get(self) -> Analysis:
        """The current analysis, at least as new as the last invalidation before this call."""
        wanted = self._version
        async with self._lock:
            # Whoever held the lock may already have built what this caller needs.
            if self._analysis is None or self._built_version < wanted:
                # Taken before reading, so an invalidation during the build is not lost.
                version = self._version
                self._analysis = await self._rebuild()
                self._built_version = version
            return self._analysis

    async def _rebuild(self) -> Analysis:
        records = await database.load_games(self._db)
        newest = max((record.last_seen_at for record in records), default=0)
        histories = await database.load_recent_snapshots(self._db, newest - HISTORY_WINDOW)
        analysis, self._loops = await asyncio.to_thread(
            _analyze, records, histories, self._loops, int(self._now())
        )
        return analysis
