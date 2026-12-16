"""SQLite persistence for poll runs, games and snapshots."""

from collections.abc import Mapping, Sequence
from dataclasses import fields
from pathlib import Path

import aiosqlite

from backend.models import GameDetail, GameRecord, PollRun, Snapshot, VoteCount

SCHEMA_VERSION = 2

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 10000;

CREATE TABLE IF NOT EXISTS poll_runs (
  id                 INTEGER PRIMARY KEY AUTOINCREMENT,
  trigger            TEXT    NOT NULL CHECK (trigger IN ('manual','auto','cli')),
  status             TEXT    NOT NULL CHECK (status IN ('running','success','partial','failed')),
  started_at         INTEGER NOT NULL,
  finished_at        INTEGER,
  games_discovered   INTEGER NOT NULL DEFAULT 0,
  games_planned      INTEGER NOT NULL DEFAULT 0,
  snapshots_written  INTEGER NOT NULL DEFAULT 0,
  request_count      INTEGER NOT NULL DEFAULT 0,
  rate_limited_count INTEGER NOT NULL DEFAULT 0,
  error              TEXT
);
CREATE INDEX IF NOT EXISTS idx_poll_runs_status ON poll_runs (status, finished_at DESC);

CREATE TABLE IF NOT EXISTS games (
  universe_id       INTEGER PRIMARY KEY,
  root_place_id     INTEGER NOT NULL,
  title             TEXT    NOT NULL,
  description       TEXT    NOT NULL DEFAULT '',
  creator_id        INTEGER,
  creator_name      TEXT    NOT NULL DEFAULT '',
  creator_type      TEXT    NOT NULL DEFAULT '',
  genre             TEXT    NOT NULL DEFAULT '',
  genre_l1          TEXT    NOT NULL DEFAULT '',
  genre_l2          TEXT    NOT NULL DEFAULT '',
  created_at        INTEGER NOT NULL,
  updated_at        INTEGER NOT NULL,
  discovery_source  TEXT    NOT NULL,   -- first source: 'sort:<sortId>' or 'search:<keyword>'
  first_seen_at     INTEGER NOT NULL,
  last_seen_at      INTEGER NOT NULL,   -- timestamp of the latest snapshot
  last_ccu          INTEGER NOT NULL DEFAULT 0,
  icon_url          TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_games_last_seen ON games (last_seen_at DESC, last_ccu DESC);

CREATE TABLE IF NOT EXISTS snapshots (
  universe_id  INTEGER NOT NULL REFERENCES games (universe_id) ON DELETE CASCADE,
  timestamp    INTEGER NOT NULL,        -- always poll_runs.started_at, shared by the whole run
  poll_run_id  INTEGER NOT NULL REFERENCES poll_runs (id),
  ccu          INTEGER NOT NULL,
  visits       INTEGER NOT NULL,
  favorites    INTEGER NOT NULL,
  upvotes      INTEGER,                 -- NULL when votes were unavailable
  downvotes    INTEGER,
  PRIMARY KEY (universe_id, timestamp)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS idx_snapshots_timestamp ON snapshots (timestamp);
"""

_POLL_RUN_COLUMNS = frozenset(
    {
        "trigger",
        "status",
        "started_at",
        "finished_at",
        "games_discovered",
        "games_planned",
        "snapshots_written",
        "request_count",
        "rate_limited_count",
        "error",
    }
)

_GAME_COLUMNS = tuple(field.name for field in fields(GameRecord))
_SNAPSHOT_COLUMNS = tuple(field.name for field in fields(Snapshot))
_SNAPSHOT_SELECT = ", ".join(_SNAPSHOT_COLUMNS)
_KEEP_ON_CONFLICT = frozenset({"universe_id", "discovery_source", "first_seen_at", "icon_url"})

_UPSERT_GAME = (
    f"INSERT INTO games ({', '.join(_GAME_COLUMNS)}) "
    f"VALUES ({', '.join(':' + column for column in _GAME_COLUMNS)}) "
    "ON CONFLICT (universe_id) DO UPDATE SET "
    + ", ".join(f"{column} = excluded.{column}" for column in _GAME_COLUMNS if column not in _KEEP_ON_CONFLICT)
    # An icon that could not be fetched this time must not erase the stored one.
    + ", icon_url = COALESCE(NULLIF(excluded.icon_url, ''), icon_url)"
)

_INSERT_SNAPSHOT = (
    "INSERT OR REPLACE INTO snapshots "
    "(universe_id, timestamp, poll_run_id, ccu, visits, favorites, upvotes, downvotes) "
    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
)


async def _migrate(db: aiosqlite.Connection) -> None:
    """Bring a database created by an older version up to SCHEMA."""
    async with db.execute("PRAGMA table_info(games)") as cursor:
        columns = {row[1] for row in await cursor.fetchall()}
    if "icon_url" not in columns:
        try:
            await db.execute("ALTER TABLE games ADD COLUMN icon_url TEXT NOT NULL DEFAULT ''")
        except aiosqlite.OperationalError as exc:
            # Another process may have migrated since the check.
            if "duplicate column" not in str(exc):
                raise


async def open_db(path: Path) -> aiosqlite.Connection:
    """Open the database, creating its directory and schema if needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    db = await aiosqlite.connect(path)
    try:
        await db.executescript(SCHEMA)
        await _migrate(db)
        await db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        await db.commit()
    except BaseException:
        await db.close()
        raise
    db.row_factory = aiosqlite.Row
    return db


async def create_poll_run(db: aiosqlite.Connection, trigger: str, started_at: int) -> int:
    cursor = await db.execute(
        "INSERT INTO poll_runs (trigger, status, started_at) VALUES (?, 'running', ?)", (trigger, started_at)
    )
    await db.commit()
    assert cursor.lastrowid is not None
    return cursor.lastrowid


async def update_poll_run(db: aiosqlite.Connection, run_id: int, **fields: int | str | None) -> None:
    unknown = set(fields) - _POLL_RUN_COLUMNS
    if unknown:
        raise ValueError(f"unknown poll_runs columns: {sorted(unknown)}")
    if not fields:
        return
    assignments = ", ".join(f'"{column}" = ?' for column in fields)
    await db.execute(f"UPDATE poll_runs SET {assignments} WHERE id = ?", (*fields.values(), run_id))
    await db.commit()


async def fail_interrupted_runs(db: aiosqlite.Connection, now: int) -> int:
    cursor = await db.execute(
        "UPDATE poll_runs SET status = 'failed', error = 'interrupted', finished_at = ? WHERE status = 'running'",
        (now,),
    )
    await db.commit()
    return cursor.rowcount


async def latest_good_run_finished_at(db: aiosqlite.Connection) -> int | None:
    async with db.execute("SELECT MAX(finished_at) FROM poll_runs WHERE status IN ('success', 'partial')") as cursor:
        row = await cursor.fetchone()
    return None if row is None else row[0]


async def write_chunk(
    db: aiosqlite.Connection,
    run_id: int,
    timestamp: int,
    details: Sequence[GameDetail],
    votes: Mapping[int, VoteCount],
    sources: Mapping[int, str],
    icons: Mapping[int, str] | None = None,
) -> int:
    """Upsert games and their snapshots in one transaction; return the snapshot count."""
    game_rows: list[dict[str, int | str | None]] = []
    snapshot_rows: list[tuple[int | None, ...]] = []
    for detail in {detail.universe_id: detail for detail in details}.values():
        game_rows.append(
            {
                "universe_id": detail.universe_id,
                "root_place_id": detail.root_place_id,
                "title": detail.title,
                "description": detail.description,
                "creator_id": detail.creator_id,
                "creator_name": detail.creator_name,
                "creator_type": detail.creator_type,
                "genre": detail.genre,
                "genre_l1": detail.genre_l1,
                "genre_l2": detail.genre_l2,
                "created_at": detail.created_at,
                "updated_at": detail.updated_at,
                # Carried-over games have no source this run; their stored one is kept on conflict.
                "discovery_source": sources.get(detail.universe_id, "carryover"),
                "first_seen_at": timestamp,
                "last_seen_at": timestamp,
                "last_ccu": detail.ccu,
                "icon_url": (icons or {}).get(detail.universe_id, ""),
            }
        )
        vote = votes.get(detail.universe_id)
        snapshot_rows.append(
            (
                detail.universe_id,
                timestamp,
                run_id,
                detail.ccu,
                detail.visits,
                detail.favorites,
                None if vote is None else vote.upvotes,
                None if vote is None else vote.downvotes,
            )
        )
    try:
        await db.executemany(_UPSERT_GAME, game_rows)
        await db.executemany(_INSERT_SNAPSHOT, snapshot_rows)
        await db.commit()
    except BaseException:
        await db.rollback()
        raise
    return len(snapshot_rows)


async def data_version(db: aiosqlite.Connection) -> int:
    """A number that changes whenever another connection commits to the database."""
    async with db.execute("PRAGMA data_version") as cursor:
        row = await cursor.fetchone()
    assert row is not None
    return row[0]


async def running_run(db: aiosqlite.Connection) -> PollRun | None:
    async with db.execute(
        "SELECT trigger, started_at, games_planned, snapshots_written FROM poll_runs "
        "WHERE status = 'running' ORDER BY id DESC LIMIT 1"
    ) as cursor:
        row = await cursor.fetchone()
    return None if row is None else PollRun(*row)


async def latest_finished_run(db: aiosqlite.Connection) -> tuple[str, str | None, int] | None:
    async with db.execute(
        "SELECT status, error, finished_at FROM poll_runs WHERE status != 'running' ORDER BY finished_at DESC, id DESC LIMIT 1"
    ) as cursor:
        row = await cursor.fetchone()
    return None if row is None else (row[0], row[1], row[2])


async def carryover_ids(
    db: aiosqlite.Connection, *, seen_since: int, min_ccu: int, exclude: set[int], limit: int
) -> list[int]:
    """Recently tracked, still active games outside `exclude`, busiest first."""
    async with db.execute(
        "SELECT universe_id FROM games WHERE last_seen_at >= ? AND last_ccu >= ? "
        "ORDER BY last_ccu DESC, universe_id",
        (seen_since, min_ccu),
    ) as cursor:
        rows = await cursor.fetchall()
    # Filtered here rather than in SQL: `exclude` can exceed SQLite's parameter limit.
    return [row[0] for row in rows if row[0] not in exclude][: max(0, limit)]


async def load_games(db: aiosqlite.Connection) -> list[GameRecord]:
    async with db.execute(f"SELECT {', '.join(_GAME_COLUMNS)} FROM games ORDER BY universe_id") as cursor:
        rows = await cursor.fetchall()
    return [GameRecord(*row) for row in rows]


async def load_recent_snapshots(db: aiosqlite.Connection, since: int) -> dict[int, list[Snapshot]]:
    """Snapshots at or after `since`, plus each game's latest one however old."""
    query = (
        f"SELECT {_SNAPSHOT_SELECT} FROM snapshots WHERE timestamp >= ? "
        "UNION "
        f"SELECT {', '.join('s.' + column for column in _SNAPSHOT_COLUMNS)} FROM "
        "(SELECT universe_id AS id, MAX(timestamp) AS latest FROM snapshots GROUP BY universe_id) "
        "JOIN snapshots AS s ON s.universe_id = id AND s.timestamp = latest "
        "ORDER BY universe_id, timestamp"
    )
    async with db.execute(query, (since,)) as cursor:
        rows = await cursor.fetchall()
    histories: dict[int, list[Snapshot]] = {}
    for row in rows:
        histories.setdefault(row[0], []).append(Snapshot(*row))
    return histories


async def load_game_history(db: aiosqlite.Connection, universe_id: int) -> list[Snapshot]:
    async with db.execute(
        f"SELECT {_SNAPSHOT_SELECT} FROM snapshots WHERE universe_id = ? ORDER BY timestamp", (universe_id,)
    ) as cursor:
        rows = await cursor.fetchall()
    return [Snapshot(*row) for row in rows]
