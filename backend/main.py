"""FastAPI application. Run with one worker: the poll orchestrator lives in-process."""

import time
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response

from backend import db as database
from backend.analysis import AnalysisCache, AnalyzedGame
from backend.config import Settings
from backend.ingest import run_poll
from backend.loops import LOOP_IDS, LOOP_LABELS, UNCLASSIFIED
from backend.orchestrator import PollFn, RefreshOrchestrator
from backend.schemas import (
    GameDetailResponse,
    GameQuery,
    GameRow,
    GamesResponse,
    GapCellResponse,
    GapsResponse,
    Health,
    HistoryResponse,
    LoopInfo,
    RefreshResponse,
    RefreshStatus,
    SortKey,
    ThemeResponse,
    View,
    ViewCounts,
)

SECONDS_PER_DAY = 86_400


def _in_view(game: AnalyzedGame, view: View) -> bool:
    if view == "all":
        return True
    # A game that polls no longer return keeps its last metrics, which say nothing about today.
    if not game.is_current:
        return False
    return game.metrics.is_early_jump if view == "early_jumps" else game.metrics.is_validated_traction


def _matches(game: AnalyzedGame, query: GameQuery, now: float) -> bool:
    """Every filter except `view`."""
    record, metrics = game.record, game.metrics
    if query.q:
        text = f"{record.title} {record.creator_name}".casefold()
        if not all(word in text for word in query.q.casefold().split()):
            return False
    if query.min_like_ratio > 0 and (metrics.like_ratio is None or metrics.like_ratio < query.min_like_ratio):
        return False
    if (
        query.created_within_days is not None
        and record.created_at < now - query.created_within_days * SECONDS_PER_DAY
    ):
        return False
    if (
        query.updated_within_days is not None
        and record.updated_at < now - query.updated_within_days * SECONDS_PER_DAY
    ):
        return False
    if query.loop:
        if query.loop_match == "primary":
            loops: Sequence[str] = (game.loops.primary,)
        else:
            loops = game.loops.tags or (UNCLASSIFIED,)
        if not set(loops).intersection(query.loop):
            return False
    if query.theme is not None and query.theme not in game.themes:
        return False
    if query.min_ccu is not None and metrics.ccu < query.min_ccu:
        return False
    return query.max_ccu is None or metrics.ccu <= query.max_ccu


def _sort_value(game: AnalyzedGame, sort: SortKey) -> float | str | None:
    if sort == "title":
        return game.record.title.casefold()
    if sort == "created_at":
        return game.record.created_at
    if sort == "updated_at":
        return game.record.updated_at
    if sort == "growth":
        return game.metrics.best_adjusted_pct
    if sort in ("growth_24h", "growth_72h"):
        growth = getattr(game.metrics, sort)
        return None if growth is None else growth.adjusted_pct
    return getattr(game.metrics, sort)


def _sort_games(games: Sequence[AnalyzedGame], sort: SortKey, descending: bool) -> list[AnalyzedGame]:
    """Nulls last in both directions; ties by universe_id ascending."""
    by_id = sorted(games, key=lambda game: game.record.universe_id)
    known = [game for game in by_id if _sort_value(game, sort) is not None]
    unknown = [game for game in by_id if _sort_value(game, sort) is None]
    # A reversed sort is still stable, so equal values keep the universe_id order.
    known.sort(key=lambda game: _sort_value(game, sort), reverse=descending)
    return known + unknown


def _cache(request: Request) -> AnalysisCache:
    return request.app.state.cache


def _orchestrator(request: Request) -> RefreshOrchestrator:
    return request.app.state.orchestrator


Cache = Annotated[AnalysisCache, Depends(_cache)]
Orchestrator = Annotated[RefreshOrchestrator, Depends(_orchestrator)]


async def _find_game(cache: AnalysisCache, universe_id: int) -> AnalyzedGame:
    game = (await cache.get()).games.get(universe_id)
    if game is None:
        raise HTTPException(status_code=404, detail="game not found")
    return game


def create_app(settings: Settings | None = None, *, poll: PollFn = run_poll) -> FastAPI:
    config = settings if settings is not None else Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db = await database.open_db(config.db_path)
        try:
            cache = AnalysisCache(db)
            orchestrator = RefreshOrchestrator(config, db, cache, poll=poll)
            await orchestrator.startup()
            app.state.db = db
            app.state.cache = cache
            app.state.orchestrator = orchestrator
            try:
                orchestrator.start_monitor()
                yield
            finally:
                await orchestrator.shutdown()
        finally:
            await db.close()

    app = FastAPI(title="Roblox Trend Tracker", version="1.0.0", lifespan=lifespan)

    @app.get("/api/health")
    async def health() -> Health:
        return Health()

    @app.get("/api/status")
    async def status(orchestrator: Orchestrator) -> RefreshStatus:
        return orchestrator.status()

    @app.post("/api/refresh")
    async def refresh(response: Response, orchestrator: Orchestrator) -> RefreshResponse:
        decision = await orchestrator.request_manual()
        response.status_code = 202 if decision.started else 200
        return RefreshResponse(
            started=decision.started,
            reason=decision.reason,
            retry_after_seconds=decision.retry_after_seconds,
            status=orchestrator.status(),
        )

    @app.get("/api/games")
    async def games(
        query: Annotated[GameQuery, Query()], cache: Cache, orchestrator: Orchestrator
    ) -> GamesResponse:
        await orchestrator.request_auto()
        analysis = await cache.get()
        now = time.time()
        matching = [game for game in analysis.games.values() if _matches(game, query, now)]
        view_counts = ViewCounts(
            early_jumps=sum(_in_view(game, "early_jumps") for game in matching),
            validated_traction=sum(_in_view(game, "validated_traction") for game in matching),
            all=len(matching),
        )
        selected = _sort_games(
            [game for game in matching if _in_view(game, query.view)], query.sort, query.order == "desc"
        )
        return GamesResponse(
            total=len(selected),
            limit=query.limit,
            offset=query.offset,
            items=[GameRow.from_game(game) for game in selected[query.offset : query.offset + query.limit]],
            view_counts=view_counts,
            refresh=orchestrator.status(),
        )

    @app.get("/api/gaps")
    async def gaps(cache: Cache, orchestrator: Orchestrator) -> GapsResponse:
        await orchestrator.request_auto()
        analysis = await cache.get()
        return GapsResponse(
            loops=[LoopInfo(id=loop, label=LOOP_LABELS[loop]) for loop in LOOP_IDS],
            themes=[ThemeResponse.from_theme(theme) for theme in analysis.themes],
            cells=[GapCellResponse.from_cell(cell) for cell in analysis.gaps.cells],
            median_cell_avg_ccu=analysis.gaps.median_cell_avg_ccu,
            unclassified_game_count=analysis.gaps.unclassified_game_count,
            refresh=orchestrator.status(),
        )

    @app.get("/api/games/{universe_id}")
    async def game_detail(universe_id: int, cache: Cache) -> GameDetailResponse:
        return GameDetailResponse.from_game(await _find_game(cache, universe_id))

    @app.get("/api/games/{universe_id}/history")
    async def game_history(universe_id: int, request: Request, cache: Cache) -> HistoryResponse:
        # Checked first, so an ID too large for SQLite is a 404 rather than an overflow.
        await _find_game(cache, universe_id)
        snapshots = await database.load_game_history(request.app.state.db, universe_id)
        return HistoryResponse.from_snapshots(universe_id, snapshots)

    return app


app = create_app()
