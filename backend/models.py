"""Immutable records passed between the client, the database and ingestion."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class DiscoveredGame:
    universe_id: int
    player_count: int
    source: str  # 'sort:up-and-coming' | 'search:tycoon'


@dataclass(frozen=True, slots=True)
class GameDetail:
    universe_id: int
    root_place_id: int
    title: str
    description: str
    creator_id: int | None
    creator_name: str
    creator_type: str
    genre: str
    genre_l1: str
    genre_l2: str
    ccu: int
    visits: int
    favorites: int
    created_at: int
    updated_at: int


@dataclass(frozen=True, slots=True)
class VoteCount:
    upvotes: int
    downvotes: int


@dataclass(frozen=True, slots=True)
class GameRecord:
    """One row of `games`."""

    universe_id: int
    root_place_id: int
    title: str
    description: str
    creator_id: int | None
    creator_name: str
    creator_type: str
    genre: str
    genre_l1: str
    genre_l2: str
    created_at: int
    updated_at: int
    discovery_source: str
    first_seen_at: int
    last_seen_at: int
    last_ccu: int
    icon_url: str


@dataclass(frozen=True, slots=True)
class Snapshot:
    universe_id: int
    timestamp: int
    ccu: int
    visits: int
    favorites: int
    upvotes: int | None
    downvotes: int | None


@dataclass(frozen=True, slots=True)
class PollRun:
    """The `poll_runs` row of a poll that has not finished."""

    trigger: str
    started_at: int
    games_planned: int
    snapshots_written: int


@dataclass(frozen=True, slots=True)
class PollProgress:
    run_id: int
    phase: Literal["discovering", "fetching"]
    games_planned: int
    games_done: int


@dataclass(frozen=True, slots=True)
class PollResult:
    run_id: int
    status: Literal["success", "partial", "failed"]
    games_discovered: int
    games_planned: int
    snapshots_written: int
    request_count: int
    rate_limited_count: int
    error: str | None
