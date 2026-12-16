"""Pydantic models for the REST API: query parameters and responses."""

from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, Field, model_validator

from backend.analysis import AnalyzedGame
from backend.gaps import GapCell
from backend.loops import LoopId
from backend.models import Snapshot
from backend.scoring import WindowGrowth
from backend.themes import Theme

View = Literal["early_jumps", "validated_traction", "all"]
LoopFilter = LoopId | Literal["unclassified"]
SortKey = Literal[
    "breakout_score",
    "ccu",
    "growth",
    "growth_24h",
    "growth_72h",
    "like_ratio",
    "ccu_per_visit",
    "favorites_per_visit",
    "visits",
    "favorites",
    "created_at",
    "updated_at",
    "title",
]

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def iso_utc(timestamp: int) -> str:
    """Unix seconds as an ISO-8601 UTC string ending in 'Z'."""
    # Arithmetic rather than fromtimestamp(), which rejects pre-1970 values on Windows.
    return (_EPOCH + timedelta(seconds=timestamp)).strftime("%Y-%m-%dT%H:%M:%SZ")


class GameQuery(BaseModel):
    """Query parameters of GET /api/games."""

    view: View = "early_jumps"
    q: str = Field("", max_length=100)  # words that must all appear in the title or creator name
    min_like_ratio: float = Field(0, ge=0, le=100)
    created_within_days: int | None = Field(None, ge=1)
    updated_within_days: int | None = Field(None, ge=1)
    loop: list[LoopFilter] = Field(default_factory=list)
    loop_match: Literal["any", "primary"] = "any"
    theme: str | None = None
    min_ccu: int | None = Field(None, ge=0)
    max_ccu: int | None = Field(None, ge=0)
    sort: SortKey = "breakout_score"
    order: Literal["asc", "desc"] = "desc"
    limit: int = Field(100, ge=1, le=500)
    offset: int = Field(0, ge=0)

    @model_validator(mode="after")
    def _check_ccu_range(self) -> "GameQuery":
        if self.min_ccu is not None and self.max_ccu is not None and self.min_ccu > self.max_ccu:
            raise ValueError("min_ccu must not be greater than max_ccu")
        return self


class Health(BaseModel):
    status: Literal["ok"] = "ok"


class RefreshStatus(BaseModel):
    state: Literal["idle", "running"]
    phase: Literal["discovering", "fetching"] | None
    trigger: Literal["manual", "auto"] | None
    games_planned: int
    games_done: int
    started_at: str | None
    last_success_at: str | None
    next_update_at: str | None  # when the data becomes stale and is updated automatically
    is_stale: bool
    last_run_status: Literal["success", "partial", "failed"] | None
    last_error: str | None


class RefreshResponse(BaseModel):
    started: bool
    reason: Literal["started", "already_running", "fresh", "cooldown"]
    retry_after_seconds: int | None
    status: RefreshStatus


class Growth(BaseModel):
    baseline_at: str
    baseline_ccu: int
    delta: int
    pct: float
    market_ratio: float
    adjusted_pct: float

    @classmethod
    def from_window(cls, growth: WindowGrowth | None) -> "Growth | None":
        if growth is None:
            return None
        return cls(
            baseline_at=iso_utc(growth.baseline_at),
            baseline_ccu=growth.baseline_ccu,
            delta=growth.delta,
            pct=growth.pct,
            market_ratio=growth.market_ratio,
            adjusted_pct=growth.adjusted_pct,
        )


class GameRow(BaseModel):
    universe_id: int
    root_place_id: int
    title: str
    creator_name: str
    creator_type: str
    genre_l1: str
    genre_l2: str
    roblox_url: str
    created_at: str
    updated_at: str
    captured_at: str
    discovery_source: str
    icon_url: str
    is_current: bool
    ccu: int
    visits: int
    favorites: int
    upvotes: int | None
    downvotes: int | None
    like_ratio: float | None
    ccu_per_visit: float | None
    favorites_per_visit: float | None
    growth_24h: Growth | None
    growth_72h: Growth | None
    ccu_slope_per_hour: float | None
    snapshot_count: int
    is_cold_start: bool
    breakout_score: float
    is_early_jump: bool
    early_jump_reason: Literal["growth", "ccu_per_visit"] | None
    is_validated_traction: bool
    traction_provisional: bool
    primary_loop: str
    loops: list[str]
    themes: list[str]

    @staticmethod
    def values(game: AnalyzedGame) -> dict[str, object]:
        record, metrics = game.record, game.metrics
        return {
            "universe_id": record.universe_id,
            "root_place_id": record.root_place_id,
            "title": record.title,
            "creator_name": record.creator_name,
            "creator_type": record.creator_type,
            "genre_l1": record.genre_l1,
            "genre_l2": record.genre_l2,
            "roblox_url": f"https://www.roblox.com/games/{record.root_place_id}",
            "created_at": iso_utc(record.created_at),
            "updated_at": iso_utc(record.updated_at),
            "captured_at": iso_utc(metrics.captured_at),
            "discovery_source": record.discovery_source,
            "icon_url": record.icon_url,
            "is_current": game.is_current,
            "ccu": metrics.ccu,
            "visits": metrics.visits,
            "favorites": metrics.favorites,
            "upvotes": metrics.upvotes,
            "downvotes": metrics.downvotes,
            "like_ratio": metrics.like_ratio,
            "ccu_per_visit": metrics.ccu_per_visit,
            "favorites_per_visit": metrics.favorites_per_visit,
            "growth_24h": Growth.from_window(metrics.growth_24h),
            "growth_72h": Growth.from_window(metrics.growth_72h),
            "ccu_slope_per_hour": metrics.ccu_slope_per_hour,
            "snapshot_count": metrics.snapshot_count,
            "is_cold_start": metrics.is_cold_start,
            "breakout_score": metrics.breakout_score,
            "is_early_jump": metrics.is_early_jump,
            "early_jump_reason": metrics.early_jump_reason,
            "is_validated_traction": metrics.is_validated_traction,
            "traction_provisional": metrics.traction_provisional,
            "primary_loop": game.loops.primary,
            "loops": list(game.loops.tags),
            "themes": list(game.themes),
        }

    @classmethod
    def from_game(cls, game: AnalyzedGame) -> "GameRow":
        return cls.model_validate(cls.values(game))


class GameDetailResponse(GameRow):
    description: str

    @classmethod
    def from_game(cls, game: AnalyzedGame) -> "GameDetailResponse":
        return cls.model_validate({**cls.values(game), "description": game.record.description})


class ViewCounts(BaseModel):
    early_jumps: int
    validated_traction: int
    all: int


class GamesResponse(BaseModel):
    total: int
    limit: int
    offset: int
    items: list[GameRow]
    view_counts: ViewCounts
    refresh: RefreshStatus


class HistoryPoint(BaseModel):
    timestamp: str
    ccu: int
    visits: int
    favorites: int
    upvotes: int | None
    downvotes: int | None


class HistoryResponse(BaseModel):
    universe_id: int
    points: list[HistoryPoint]

    @classmethod
    def from_snapshots(cls, universe_id: int, snapshots: Iterable[Snapshot]) -> "HistoryResponse":
        return cls(
            universe_id=universe_id,
            points=[
                HistoryPoint(
                    timestamp=iso_utc(snapshot.timestamp),
                    ccu=snapshot.ccu,
                    visits=snapshot.visits,
                    favorites=snapshot.favorites,
                    upvotes=snapshot.upvotes,
                    downvotes=snapshot.downvotes,
                )
                for snapshot in snapshots
            ],
        )


class LoopInfo(BaseModel):
    id: str
    label: str


class ThemeResponse(BaseModel):
    id: str
    label: str
    kind: Literal["curated", "keyword"]
    rising_count: int
    total_count: int
    total_ccu: int
    lift: float
    trend_score: float
    is_trending: bool

    @classmethod
    def from_theme(cls, theme: Theme) -> "ThemeResponse":
        return cls.model_validate(theme, from_attributes=True)


class TopGame(BaseModel):
    universe_id: int
    title: str
    ccu: int


class GapCellResponse(BaseModel):
    loop: str
    theme: str
    total_ccu: int
    game_count: int
    avg_ccu: float
    median_ccu: float
    top_game_share: float
    is_opportunity: bool
    top_games: list[TopGame]

    @classmethod
    def from_cell(cls, cell: GapCell) -> "GapCellResponse":
        return cls(
            loop=cell.loop,
            theme=cell.theme,
            total_ccu=cell.total_ccu,
            game_count=cell.game_count,
            avg_ccu=cell.avg_ccu,
            median_ccu=cell.median_ccu,
            top_game_share=cell.top_game_share,
            is_opportunity=cell.is_opportunity,
            top_games=[TopGame(universe_id=uid, title=title, ccu=ccu) for uid, title, ccu in cell.top_games],
        )


class GapsResponse(BaseModel):
    loops: list[LoopInfo]
    themes: list[ThemeResponse]
    cells: list[GapCellResponse]
    median_cell_avg_ccu: float
    unclassified_game_count: int
    refresh: RefreshStatus
