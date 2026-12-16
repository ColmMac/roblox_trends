# Roblox Trend Tracker: Implementation Plan

Six sequential tickets. Implement one per pass, in order, and do not start a ticket until the previous ticket's verification command passes. Read **Shared Context** before every ticket: it holds facts and conventions that all tickets rely on.

| # | Ticket | Depends on |
|---|---|---|
| 1 | SQLite schema & live Roblox ingestion client | none |
| 2 | Velocity, retention & breakout scoring engine | 1 |
| 3 | Gameplay loop classifier & gap detection engine | 1, 2 |
| 4 | FastAPI layer & stale-cache refresh orchestrator | 1, 2, 3 |
| 5 | React + Vite + Tailwind dashboard | 4 |
| 6 | Single-command runner & end-to-end verification | 1–5 |

---

## Shared Context

### A. Verified Roblox API facts (probed live on 2026-12-16)

These override the original specification wherever the two differ.

| Purpose | Use this | Observed behaviour |
|---|---|---|
| Sort discovery | `GET https://apis.roblox.com/explore-api/v1/get-sorts?sessionId={uuid4}&device=computer&country=all` | `sessionId` is **required** (400 without it). Paginate with `&sortsPageToken={nextSortsPageToken}` until the token is empty or missing. 5 pages gave 910 unique games. |
| Keyword discovery | `GET https://apis.roblox.com/search-api/omni-search?searchQuery={kw}&sessionId={uuid4}&pageType=all` | 40 games per page. Next page: `&pageToken={nextPageToken}`. Advertised limit is 4 requests/second. |
| Game details | `GET https://games.roblox.com/v1/games?universeIds=1,2,3` | **Maximum 50 IDs.** 51 or more returns `400 {"errors":[{"code":9,...}]}`. |
| Votes | `GET https://games.roblox.com/v1/games/votes?universeIds=1,2,3` | Maximum 100 IDs. 101 returns 400 with the **plain-text** body `Invalid input.` |

**Do not use these; they are dead:**
- `explore-api.roblox.com`: the host does not respond. The service lives under `apis.roblox.com/explore-api`.
- `games.roblox.com/v1/games/list`: returns 404. Keyword discovery uses `omni-search` instead.

**The real rate limit on `v1/games` is far stricter than its headers say.** The headers advertise 300 requests/minute, but about 11 requests of 50 IDs inside roughly 60 seconds trigger a 429 lockout of about 30–45 seconds, while `x-ratelimit-remaining` still reads 280+. Consequences:
- 429 responses carry **no `Retry-After`** header. `x-ratelimit-reset` is misleading (it read `5` when 30 more seconds were needed). Never use the `x-ratelimit-*` headers for pacing.
- Smaller batches are less efficient, not more. Always send full batches of 50.
- Pace `v1/games` at **one request per 6 seconds with no burst** (verified: 32 of 32 requests succeeded at this pace; one per 4 seconds after a burst of 6 did not hold).
- A full poll (about 1,500 games, 30 batches) therefore takes **about 3 minutes**. Refresh must be a background job with progress, and results must be committed chunk by chunk so the UI fills in early.

**Response shapes** (only the fields we use):

```jsonc
// get-sorts. Only sorts with contentType == "Games" contain games; skip others (e.g. "Filters").
{ "sorts": [ { "contentType": "Games", "sortId": "up-and-coming", "sortDisplayName": "Up-and-Coming",
    "games": [ { "universeId": 10774764208, "rootPlaceId": 127888232241302, "name": "...",
                 "playerCount": 1338016, "isSponsored": false } ] } ],
  "nextSortsPageToken": "eyJ..." }

// omni-search. Only groups with contentGroupType == "Game".
{ "searchResults": [ { "contentGroupType": "Game",
    "contents": [ { "universeId": 3754482795, "rootPlaceId": 10253248401, "name": "...",
                    "playerCount": 4573, "isSponsored": false } ] } ],
  "nextPageToken": "eyJ..." }

// v1/games. Unknown IDs are silently omitted from "data". description/genre fields may be null or "".
{ "data": [ { "id": 994732206, "rootPlaceId": 2753915549, "name": "Blox Fruits", "description": "...",
    "creator": { "id": 4372130, "name": "Gamer Robot Inc", "type": "Group" },
    "playing": 282546, "visits": 66100015407, "favoritedCount": 20453122,
    "created": "2019-01-16T03:29:19.433Z", "updated": "2026-12-09T05:39:32.674Z",
    "genre": "Adventure", "genre_l1": "RPG", "genre_l2": "Action RPG" } ] }

// v1/games/votes. Unknown IDs are silently omitted.
{ "data": [ { "id": 994732206, "upVotes": 13004664, "downVotes": 1077582 } ] }
```

Timestamps have 0 to 3 fractional digits (`...19Z`, `...19.4Z`, `...19.433Z`). `datetime.fromisoformat` on Python 3.11+ parses all of them.

Known `sortId` values: `top-trending`, `up-and-coming`, `top-playing-now`, `fun-with-friends`, `top-revisited`, `top-earning`, `top-paid-access`, `top-rated`, `most-popular`, and several `trending-in-*`. Treat the list as open-ended and never hard-code it as a whitelist.

### B. Toolchain

- **Python runs through `uv` only.** On the target machine bare `python` is 3.7.3 (32-bit) and will fail. Use `uv run ...` in every command. Pin 3.12 with a `.python-version` file.
- Node 26 and npm 11 are installed. Vite 8, Vitest 5 and Tailwind 4 all support this.
- The shell is Windows PowerShell 5.1. There `curl` is an alias for `Invoke-WebRequest`, so write **`curl.exe`**. `&&` is not available.
- All commands run from the repository root unless stated.

### C. Conventions

- Backend package: `backend/`. Absolute imports (`from backend.db import ...`). Type annotations on every function.
- **Time:** SQLite and Python internals use integer Unix seconds (UTC). JSON uses ISO-8601 UTC strings ending in `Z`.
- **Ratios:** `like_ratio` and every `*_pct` value are percentages (`87.5` means 87.5%). `ccu_per_visit` and `favorites_per_visit` are raw fractions.
- **Unknown is `None`/`null`, never `0`.** A game with zero votes has `like_ratio = None`.
- Roblox IDs can exceed 2^31. Use Python `int`, SQLite `INTEGER` and JS `number` (all observed values are below 2^53).
- Scoring and classification are pure functions: no I/O, and "now" is passed in as an argument.
- **No stubs, no `TODO`s, no mock data in application code.** If Roblox is unreachable, show the cached data and the error. Tests may use `httpx.MockTransport` with inline payloads; application code must never fall back to them.
- No LLM calls anywhere.
- Use a generic User-Agent: `roblox-trend-tracker/1.0`. Send no cookies or credentials.

### D. Final file layout

```
pyproject.toml  uv.lock  .python-version  .gitignore  README.md  PLAN.md
run.py  run.bat  run.sh
backend/
  __init__.py  config.py  models.py  db.py  ingest.py      # T1
  seed_keywords.txt                                        # T1
  roblox/__init__.py  roblox/rate_limiter.py  roblox/client.py   # T1
  scoring.py                                               # T2
  loops.py  themes.py  gaps.py  text.py                    # T3
  schemas.py  analysis.py  orchestrator.py  main.py        # T4
scripts/smoke_test.py                                      # T1
tests/
  test_rate_limiter.py  test_client.py  test_ingest.py     # T1
  test_scoring.py                                          # T2
  test_loops.py  test_themes.py  test_gaps.py              # T3
  test_orchestrator.py  test_api.py                        # T4
frontend/                                                  # T5
data/tracker.db                                            # runtime, git-ignored
```

---

## Ticket 1: SQLite Schema & Live Roblox Ingestion Client

### Goal & files

Discover live games, fetch their details and votes within the real rate limits, and persist them as timestamped snapshots.

**Create:** `pyproject.toml`, `.python-version` (`3.12`), `.gitignore`, `backend/__init__.py`, `backend/config.py`, `backend/models.py`, `backend/db.py`, `backend/ingest.py`, `backend/seed_keywords.txt`, `backend/roblox/__init__.py`, `backend/roblox/rate_limiter.py`, `backend/roblox/client.py`, `scripts/smoke_test.py`, `tests/test_rate_limiter.py`, `tests/test_client.py`, `tests/test_ingest.py`. `uv sync` generates `uv.lock`.

### Interface contracts

**`pyproject.toml`**

```toml
[project]
name = "roblox-trend-tracker"
version = "1.0.0"
requires-python = ">=3.11"
dependencies = ["fastapi>=0.168,<1", "uvicorn>=0.58,<1", "httpx>=0.29,<1", "aiosqlite>=0.22,<1", "pydantic>=2.14,<3"]

[dependency-groups]
dev = ["pytest>=9.2,<10", "pytest-asyncio>=1.5,<2"]

[tool.uv]
package = false

[tool.pytest.ini_options]
pythonpath = ["."]
testpaths = ["tests"]
asyncio_mode = "auto"
```

`.gitignore`: `.venv/`, `data/`, `__pycache__/`, `.pytest_cache/`, `node_modules/`, `frontend/dist/`, `*.log`.

**SQLite DDL (exact).** Run it idempotently on every connection open. Then set `PRAGMA user_version = 1`.

```sql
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
  last_ccu          INTEGER NOT NULL DEFAULT 0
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
```

All snapshots in one run share `timestamp = poll_runs.started_at`. Ticket 2's market adjustment depends on this.

**`backend/config.py`**: frozen dataclass `Settings` with `@classmethod def from_env(cls) -> Settings`. Each field is overridable by an environment variable named `TRACKER_<FIELD_UPPER>`.

| Field | Default | Meaning |
|---|---|---|
| `db_path: Path` | `data/tracker.db` | Parent directory is created on open |
| `seed_keywords_path: Path` | `backend/seed_keywords.txt` | One keyword per line; `#` comments and blank lines ignored |
| `games_rate: float` / `games_burst: int` | `0.1667` / `1` | Tokens per second / capacity for `v1/games` |
| `votes_rate` / `votes_burst` | `1.0` / `2` | `v1/games/votes` |
| `explore_rate` / `explore_burst` | `1.0` / `2` | `get-sorts` |
| `search_rate` / `search_burst` | `2.0` / `1` | `omni-search` |
| `games_batch_size` / `votes_batch_size` | `50` / `100` | Clamp to at most 50 / 100 |
| `max_sort_pages` | `10` | Safety stop for pagination |
| `discovery_limit` | `1500` | Max discovered games per poll |
| `carryover_limit` | `250` | Max previously tracked games re-polled when not rediscovered |
| `carryover_max_age_days` / `carryover_min_ccu` | `14` / `10` | Carryover eligibility |
| `request_timeout_seconds` | `20.0` | |
| `stale_after_seconds` | `1800` | Used in Ticket 4 |

Resolve relative paths against the repository root, not the current directory.

**`backend/seed_keywords.txt`**: `simulator, incremental, tycoon, tower defense, horror, escape, obby, parkour, rng, gacha, survival, extraction, pvp, battlegrounds, hangout, roleplay, anime, brainrot, fishing, grow a garden` (one per line).

**`backend/models.py`**: frozen, slotted dataclasses.

```python
@dataclass(frozen=True, slots=True)
class DiscoveredGame:
    universe_id: int
    player_count: int
    source: str                     # 'sort:up-and-coming' | 'search:tycoon'

@dataclass(frozen=True, slots=True)
class GameDetail:
    universe_id: int; root_place_id: int; title: str; description: str
    creator_id: int | None; creator_name: str; creator_type: str
    genre: str; genre_l1: str; genre_l2: str
    ccu: int; visits: int; favorites: int
    created_at: int; updated_at: int

@dataclass(frozen=True, slots=True)
class VoteCount:
    upvotes: int; downvotes: int

@dataclass(frozen=True, slots=True)
class GameRecord:                   # one row of `games`
    universe_id: int; root_place_id: int; title: str; description: str
    creator_id: int | None; creator_name: str; creator_type: str
    genre: str; genre_l1: str; genre_l2: str
    created_at: int; updated_at: int; discovery_source: str
    first_seen_at: int; last_seen_at: int; last_ccu: int

@dataclass(frozen=True, slots=True)
class Snapshot:
    universe_id: int; timestamp: int; ccu: int; visits: int; favorites: int
    upvotes: int | None; downvotes: int | None

@dataclass(frozen=True, slots=True)
class PollProgress:
    run_id: int; phase: Literal["discovering", "fetching"]
    games_planned: int; games_done: int

@dataclass(frozen=True, slots=True)
class PollResult:
    run_id: int; status: Literal["success", "partial", "failed"]
    games_discovered: int; games_planned: int; snapshots_written: int
    request_count: int; rate_limited_count: int; error: str | None
```

**`backend/roblox/rate_limiter.py`**

```python
class TokenBucket:
    def __init__(self, rate: float, capacity: float, *,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None: ...
    async def acquire(self) -> None: ...          # waits for one token; FIFO via asyncio.Lock
    def penalize(self, seconds: float) -> None: ...  # empties the bucket and blocks all callers for `seconds`
```

`penalize` must also delay callers already waiting in `acquire`: re-check the blocked-until time after each sleep. Overlapping penalties keep the later deadline.

**`backend/roblox/client.py`**

```python
class RobloxAPIError(Exception):
    def __init__(self, message: str, *, status: int | None = None, url: str = "") -> None: ...

@dataclass(slots=True)
class ClientStats:
    request_count: int = 0          # every HTTP attempt, retries included
    rate_limited_count: int = 0     # every 429 received

class RobloxClient:
    stats: ClientStats
    def __init__(self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep) -> None: ...
    async def __aenter__(self) -> "RobloxClient": ...
    async def __aexit__(self, *exc: object) -> None: ...
    async def fetch_sort_games(self) -> list[DiscoveredGame]: ...
    async def search_games(self, keyword: str) -> list[DiscoveredGame]: ...          # first page only
    async def fetch_game_details(self, universe_ids: Sequence[int]) -> list[GameDetail]: ...
    async def fetch_votes(self, universe_ids: Sequence[int]) -> dict[int, VoteCount]: ...
```

`fetch_game_details` and `fetch_votes` accept any number of IDs and batch internally. One `sessionId` (uuid4) per client instance. One `TokenBucket` per endpoint.

Retry policy, in one private `_get_json(url, params, bucket)`:

| Condition | Action |
|---|---|
| 429 | `delay = max(retry_after or 0, min(60, 5 * 2**attempt)) + uniform(0, 1)`, with `attempt` starting at 0. Call `bucket.penalize(delay)`, then go through `acquire` again. At most 6 attempts in total. |
| 500, 502, 503, 504, `httpx.TransportError` | `delay = min(30, 2**attempt) + uniform(0, 1)`. At most 4 attempts in total. |
| Any other non-2xx, or invalid JSON on a 2xx | Raise `RobloxAPIError` immediately. |

**`backend/db.py`**

```python
async def open_db(path: Path) -> aiosqlite.Connection: ...   # mkdir, pragmas, DDL, row_factory = aiosqlite.Row
async def create_poll_run(db, trigger: str, started_at: int) -> int: ...
async def update_poll_run(db, run_id: int, **fields: int | str | None) -> None: ...  # whitelist column names
async def fail_interrupted_runs(db, now: int) -> int: ...    # 'running' -> 'failed', error='interrupted'
async def latest_good_run_finished_at(db) -> int | None: ... # max finished_at with status success/partial
async def write_chunk(db, run_id: int, timestamp: int, details: Sequence[GameDetail],
                      votes: Mapping[int, VoteCount], sources: Mapping[int, str]) -> int: ...  # one transaction
async def latest_finished_run(db) -> tuple[str, str | None] | None: ...   # (status, error) of the newest non-running run
async def carryover_ids(db, *, seen_since: int, min_ccu: int, exclude: set[int], limit: int) -> list[int]: ...
async def load_games(db) -> list[GameRecord]: ...
async def load_recent_snapshots(db, since: int) -> dict[int, list[Snapshot]]: ...
async def load_game_history(db, universe_id: int) -> list[Snapshot]: ...   # ascending by timestamp
```

`write_chunk` upserts `games` (on conflict, update everything **except** `discovery_source` and `first_seen_at`) and uses `INSERT OR REPLACE` for snapshots. `load_recent_snapshots` returns every snapshot with `timestamp >= since` **plus each game's latest snapshot even if it is older**, ascending by time.

**`backend/ingest.py`**

```python
ProgressCallback = Callable[[PollProgress], None]
async def run_poll(settings: Settings, trigger: Literal["manual", "auto", "cli"], *,
                   client: RobloxClient | None = None, max_games: int | None = None,
                   on_progress: ProgressCallback | None = None,
                   now: Callable[[], float] = time.time) -> PollResult: ...
def prioritize(discovered: Sequence[DiscoveredGame], limit: int) -> list[int]: ...
```

`run_poll` opens its own database connection. It creates and closes its own `RobloxClient` unless one is passed in, in which case the caller owns it. Steps:
1. Create the `poll_runs` row (`running`).
2. Discover: all sort pages, then every seed keyword. A failing source is recorded and skipped.
3. Deduplicate by `universe_id`, keeping the source with the best tier. Order by `(tier, -player_count)`. Tier 0: `up-and-coming`, `top-trending`, `trending-in-*`. Tier 1: all other sorts. Tier 2: search. Truncate to `discovery_limit`.
4. Append `carryover_ids`. Apply `max_games` last if given. Set `games_planned`.
5. For each chunk of 100 IDs, fetch details (2 batches) and votes (1 batch) concurrently, call `write_chunk`, update `snapshots_written`, and report progress.
6. Finish with the status, counters and `finished_at`.

Status: `success` if nothing failed; `partial` if at least one snapshot was written but some source or batch failed; `failed` if no snapshots were written. `run_poll` returns a `PollResult` on failure instead of raising. On `asyncio.CancelledError`, mark the run `failed` with error `cancelled`, then re-raise.

**`scripts/smoke_test.py`**: hits live Roblox. Args: `--limit N` (default 100), `--full`, `--db PATH` (default `data/smoke.db`). It adds the repository root to `sys.path`, reconfigures stdout to UTF-8, runs `run_poll(trigger="cli")`, prints request, 429 and row counts plus the top 10 games by CCU, then checks:
- status is `success` or `partial`, and at least 200 games were discovered;
- at least 90% of planned games have a snapshot;
- at least one stored game has `visits > 0`, non-null votes and a non-empty creator.

Print `SMOKE TEST PASSED` and exit 0, or `SMOKE TEST FAILED: <reason>` and exit 1.

### Edge cases

- A game missing from the `v1/games` response (deleted or private): skip it. This is not an error.
- A game missing from votes, or a failed votes batch: store `NULL` votes, keep the snapshot, and mark the run `partial` only if the batch failed.
- A 400 on a details batch: split the batch in half and retry each half; drop a single ID that still fails. This also protects against Roblox lowering the batch cap.
- Null `description`, `genre_l1`, `genre_l2` or `creator`: store `''`, or `NULL` for `creator_id`.
- Skip entries with `isSponsored == true` in both discovery sources.
- `nextSortsPageToken` repeating: stop paginating.
- A keyword or title containing emoji or non-Latin text must survive the round trip. Windows consoles default to cp1252, hence the UTF-8 reconfiguration.
- All discovery fails but tracked games exist: still poll the carryover set.

### Required tests (offline, `httpx.MockTransport`, injected clock and sleep)

- `TokenBucket`: burst then spacing at the configured rate; `penalize` delays a waiting caller.
- Client: 429, 429, 200 succeeds with delays of at least 5s then 10s; six 429s raise `RobloxAPIError`; 120 IDs produce detail batches of 50/50/20 and vote batches of 100/20; a 400 triggers splitting; pagination stops; non-`Games` sorts and sponsored entries are ignored.
- Ingest: `prioritize` ordering and deduplication; all snapshots share one timestamp; `partial` and `failed` statuses; upsert preserves `first_seen_at` and `discovery_source`; carryover works.

### Verification

```powershell
uv sync
uv run pytest tests/test_rate_limiter.py tests/test_client.py tests/test_ingest.py -q
uv run python scripts/smoke_test.py --limit 100
```

Pass: all tests green, and the smoke test prints `SMOKE TEST PASSED` with exit code 0.

---

## Ticket 2: Velocity, Retention & Breakout Scoring Engine

### Goal & files

Pure functions that turn snapshot histories into metrics, a 0–100 breakout score, and the two category flags.

**Create:** `backend/scoring.py`, `tests/test_scoring.py`. **Modify:** nothing.

### Interface contracts

```python
MIN_BASELINE_AGE = 1200          # seconds; ignore snapshots closer than 20 minutes
WINDOW_24H, WINDOW_72H = 86_400, 259_200
BASELINE_CCU_FLOOR = 10
MARKET_MIN_BASELINE_CCU = 100
MARKET_MIN_GAMES = 30
VISITS_FLOOR = 1_000

EARLY_MIN_CCU = 50
EARLY_MIN_DELTA = 50
EARLY_MIN_ADJUSTED_PCT = 50.0
EARLY_MIN_CCU_PER_VISIT = 0.001
EARLY_MAX_DECLINE_PCT = -20.0

TRACTION_MIN_CCU, TRACTION_MAX_CCU = 2_000, 25_000
TRACTION_MIN_FAV_PER_VISIT = 0.005

@dataclass(frozen=True, slots=True)
class WindowGrowth:
    baseline_at: int; baseline_ccu: int
    delta: int                   # current - baseline
    pct: float                   # raw growth
    market_ratio: float          # 1.0 when unknown
    adjusted_pct: float          # growth relative to the market

@dataclass(frozen=True, slots=True)
class GameMetrics:
    universe_id: int; captured_at: int
    ccu: int; visits: int; favorites: int; upvotes: int | None; downvotes: int | None
    like_ratio: float | None; ccu_per_visit: float | None; favorites_per_visit: float | None
    growth_24h: WindowGrowth | None; growth_72h: WindowGrowth | None
    ccu_slope_per_hour: float | None
    snapshot_count: int; is_cold_start: bool
    breakout_score: float
    is_early_jump: bool; early_jump_reason: Literal["growth", "ccu_per_visit"] | None
    is_validated_traction: bool; traction_provisional: bool

def like_ratio(upvotes: int | None, downvotes: int | None) -> float | None: ...
def per_visit(value: int, visits: int) -> float | None: ...
def select_baseline(history: Sequence[Snapshot], window: int) -> Snapshot | None: ...
def market_ratios(pairs: Iterable[tuple[Snapshot, Snapshot]]) -> dict[tuple[int, int], float]: ...
def window_growth(latest: Snapshot, baseline: Snapshot, market_ratio: float) -> WindowGrowth: ...
def ccu_slope_per_hour(history: Sequence[Snapshot]) -> float | None: ...
def breakout_score(latest: Snapshot, adjusted_pct: float | None) -> float: ...
def score_games(histories: Mapping[int, Sequence[Snapshot]]) -> dict[int, GameMetrics]: ...
```

**Rules**

1. `like_ratio = 100 * up / (up + down)`. `None` if either is `None` or the sum is 0.
2. `per_visit = value / visits`. `None` if `visits <= 0`.
3. **Baseline:** let `latest` be the last snapshot. The baseline is the **oldest** snapshot with `latest.timestamp - window <= timestamp <= latest.timestamp - MIN_BASELINE_AGE`, or `None`. Any game with a 24h baseline therefore also has a 72h baseline.
4. **Market ratio.** Roblox-wide CCU swings heavily by time of day, so comparing a morning poll with an evening one would flag almost every game as rising. Correct for it: for each `(baseline.timestamp, latest.timestamp)` pair, take the median of `latest.ccu / baseline.ccu` over games whose baseline CCU is at least `MARKET_MIN_BASELINE_CCU`. With fewer than `MARKET_MIN_GAMES` such games, or a median of 0, use `1.0`.
5. **Growth:** with `base = max(baseline.ccu, BASELINE_CCU_FLOOR)`: `pct = (current / base - 1) * 100` and `adjusted_pct = (current / base / market_ratio - 1) * 100`. `delta` uses the real baseline CCU.
6. `is_cold_start = growth_72h is None`. Let `best` be the maximum `adjusted_pct` of the available windows.
7. `ccu_slope_per_hour`: least-squares slope of CCU over snapshots in the last 72h. `None` with fewer than 2 points or a span under `MIN_BASELINE_AGE`. For display only.
8. **Early Jump**, checked in this order:
   - `"growth"`: `ccu >= 50`, and some window has both `delta >= 50` and `adjusted_pct >= 50`.
   - `"ccu_per_visit"`: `ccu >= 50`, `visits >= 1000`, `ccu_per_visit >= 0.001`, and either cold start or `best > -20`.
9. **Validated Traction:** `2000 <= ccu <= 25000` and `favorites_per_visit >= 0.005` and:
   - cold start: qualifies with `traction_provisional = True`;
   - otherwise: `growth_72h.adjusted_pct > 0` (this is the "positive CCU slope" requirement, market-corrected) with `traction_provisional = False`.
10. A game may be in both categories.
11. `snapshot_count` is the number of snapshots in the supplied history (in practice, the last 72h), not the all-time total.

**Breakout score** (`clamp` limits to 0..1; round the result to 2 decimals):

```
surge      = clamp(log10(max(ccu / max(visits, 1000), 1e-9) / 1e-5) / 3)
quality    = clamp((like_ratio - 50) / 50) if up + down >= 20 else 0.5     # null votes -> 0.5
retention  = clamp((favorites / visits) / 0.05) if visits > 0 else 0
confidence = clamp(log10(ccu + 1) / 3)
velocity   = clamp(log2(1 + max(adjusted_pct, 0) / 100) / 4)

cold start:   100 * confidence * (0.70*surge + 0.20*quality + 0.10*retention)
with history: 100 * confidence * (0.50*velocity + 0.25*surge + 0.15*quality + 0.10*retention)
```

These thresholds were calibrated on 1,458 live games: on a cold start about 152 are Early Jumps, about 221 are provisional Validated Traction, and 70 are both.

### Edge cases

Zero votes; null votes; zero visits; zero CCU; a single snapshot; baseline CCU of 0; two snapshots 5 minutes apart (still cold start); a previous snapshot older than 72h (cold start); an empty history (omit the game); `log10` of zero (guarded above).

### Required tests

Expected scores must match to ±0.01:

| `ccu, visits, favorites, up, down` | `adjusted_pct` | Score |
|---|---|---|
| `800, 40000, 1200, 90, 10` | `None` | `89.04` |
| `800, 40000, 1200, 90, 10` | `1500.0` | `90.01` |
| `5000, 10000000, 100000, 9000, 1000` | `0.0` | `28.16` |
| `50, 500, 0, 0, 0` | `None` | `45.54` |
| `0, 0, 0, 0, 0` | `None` | `0.0` |

Also test:
- 50 → 800 CCU over 12h in a one-game market: `pct == 1500`, Early Jump with reason `growth`.
- 40 games going 100 → 150 plus one going 100 → 450: market ratio is 1.5; the outlier's `adjusted_pct == 200`; none of the 40 is a growth jump.
- A high-ratio game with `best = -40` is not an Early Jump.
- Validated Traction is inclusive at exactly 2,000 and 25,000 CCU and excluded at 1,999 and 25,001.
- Every edge case listed above, and that input order does not affect results.

### Verification

```powershell
uv run pytest tests/test_scoring.py -q
```

Pass: all green, including the five exact score rows.

---

## Ticket 3: Gameplay Loop Classifier & Gap Detection Engine

### Goal & files

Tag each game with gameplay loops, extract trending themes from rising games, and aggregate the `(Core Loop × Theme)` matrix. Deterministic, standard library only.

**Create:** `backend/text.py`, `backend/loops.py`, `backend/themes.py`, `backend/gaps.py`, `tests/test_loops.py`, `tests/test_themes.py`, `tests/test_gaps.py`.

### Interface contracts

**`backend/text.py`**

```python
def normalize(text: str | None) -> str: ...
def singularize(word: str) -> str: ...
```

`normalize`, in order: NFKC, lowercase, curly apostrophe to `'`, replace `https?://\S+` with a space, delete `'` when followed by `s\b`, replace every character outside `[a-z0-9+\s]` with a space, collapse whitespace, strip.
`singularize`: drop a final `s` if the word is longer than 3 characters and does not end in `ss`, `us` or `is`.

**`backend/loops.py`**

```python
LoopId = Literal["tower_defense", "asymmetrical_horror", "obby_parkour", "rng_gacha",
                 "survival_extraction", "pvp_arena", "tycoon", "incremental_simulator", "social_hangout"]
UNCLASSIFIED = "unclassified"
LOOP_LABELS: dict[str, str]     # "Tower Defense", "Asymmetrical Horror", "Obby / Parkour", "RNG / Gacha",
                                # "Survival / Extraction", "PvP Arena", "Tycoon", "Incremental / Simulator",
                                # "Social / Hangout", "Unclassified"

@dataclass(frozen=True, slots=True)
class LoopResult:
    primary: str                # a LoopId, or "unclassified"
    tags: tuple[str, ...]       # every loop scoring >= 3, best first
    scores: Mapping[str, int]

def classify_loops(title: str, description: str, genre_l1: str, genre_l2: str) -> LoopResult: ...
```

Scoring per loop: `3 * min(2, distinct title patterns matched) + min(3, distinct description patterns matched) + genre bonus`. Use the first 1,500 characters of the normalized description. The genre bonus is `3`: use the `genre_l2` mapping if present, otherwise the `genre_l1` mapping. A loop needs **3 or more** to become a tag. Sort tags by score descending, then by the `LoopId` order above.

Patterns run on normalized text. Compile them at import.

| Loop | Title patterns | Description patterns |
|---|---|---|
| `tower_defense` | `tower defen[cs]e` · `\btd\b` · `\bdefen[cs]e\b` | `tower defen[cs]e` · `(place\|summon\|upgrade\|deploy) (your )?(towers?\|units?\|troops?)` · `waves? of (enemies\|zombies\|monsters)` |
| `asymmetrical_horror` | `\bhorror\b` · `\bscary\b` · `\bkiller\b` · `\bmurder(er)?\b` · `\bforsaken\b` · `\bnightmare\b` · `\bhaunted\b` · `\bbackrooms\b` | `\bhorror\b` · `\bscary\b` · `\b(killer\|murderer\|monster) (and\|vs\|versus\|hunts?\|chases?)\b` · `\b(survivors?\|innocents?\|sheriff)\b` · `\b1 ?v(s)? ?(4\|5\|8\|all)\b` · `\bjumpscares?\b` |
| `obby_parkour` | `\bobby\b` · `\bparkour\b` · `\btower of\b` · `\bdifficulty chart\b` · `\bonly up\b` · `\bclimb(ing)?\b` | `\bobby\b` · `\bparkour\b` · `\bobstacle courses?\b` · `\bcheckpoints?\b` · `\bwall ?(hop\|jump)` |
| `rng_gacha` | `\brng\b` · `\bgacha\b` · `\broll(ing)?\b` · `\bspin\b` · `\bluck(y)?\b` · `\bunbox(ing)?\b` · `\bcase opening\b` | `\brng\b` · `\bgacha\b` · `\broll for\b` · `\b(auras?\|rare\|rarest\|rarity\|rarities)\b` · `\b(1 in\|one in) \d` · `\bluck (boost\|potion\|multiplier)` · `\bsummon(ing)?\b` · `\bodds\b` |
| `survival_extraction` | `\bsurviv(e\|al\|or\|ing)\b` · `\bextract(ion)?\b` · `\b\d+ (nights\|days) (in\|at\|on\|with)\b` · `\bapocalypse\b` · `\boutbreak\b` · `\bescape\b` · `\bdead rails\b` | `\bsurviv(e\|al\|ing)\b` · `\bextract(ion)?\b` · `\b(craft\|scavenge\|loot)\b` · `\b(hunger\|campfire\|base building)\b` · `\bescape\b` |
| `pvp_arena` | `\bpvp\b` · `\bbattlegrounds?\b` · `\barena\b` · `\bduels?\b` · `\brivals\b` · `\bfight(ing)?\b` · `\b1v1\b` · `\bfps\b` · `\bshooter\b` · `\bgun(s\|fight)?\b` · `\bwars?\b` · `\bcombat\b` | `\bpvp\b` · `\bbattlegrounds?\b` · `\barena\b` · `\bduels?\b` · `\b(fps\|shooter)\b` · `\b1v1\b` · `\bfight (other )?players\b` · `\b(kills\|killstreak\|combos?\|movesets?)\b` |
| `tycoon` | `\btycoon\b` · `\b(my\|your\|own a\|run a) \w+ (shop\|store\|restaurant\|hotel\|mall\|farm\|factory\|business\|empire)\b` · `\bfactory\b` · `\bempire\b` | `\btycoon\b` · `\bdroppers?\b` · `\b(build\|run\|manage\|expand) (your )?(own )?(\w+ )?(base\|factory\|business\|restaurant\|shop\|store\|empire\|hotel\|park)\b` · `\b(customers\|employees\|workers)\b` |
| `incremental_simulator` | `\bsimulator\b` · `\bincremental\b` · `\bsim\b` · `\bclicker\b` · `\bidle\b` · `\bevery (second\|click\|step)\b` · `\+ ?1\b` · `\bgrow an?\b` · `\btraining\b` · `\bfish(ing)?\b` · `\bmin(e\|ing)\b` · `\bsteal an?\b` | `\bsimulator\b` · `\bincremental\b` · `\brebirths?\b` · `\bprestige\b` · `\bmultipliers?\b` · `\b(unlock\|discover) new (areas\|worlds\|zones\|islands)\b` · `\b(hatch\|eggs?)\b` · `\bupgrades?\b` · `\bautoclick\b` · `\b(sell\|collect) (your \|the )?\w+ (to\|for)\b` |
| `social_hangout` | `\bhang ?out\b` · `\brp\b` · `\brole ?play\b` · `\bvibe\b` · `\bvoice\b` · `\b(vc\|mic up)\b` · `\bchill\b` · `\bdress\b` · `\bavatar\b` · `\boutfits?\b` · `\bcafe\b` · `\bclub\b` | `\bhang ?out\b` · `\brole ?play(ing)?\b` · `\b(make\|meet) (new )?friends\b` · `\b(voice chat\|vc)\b` · `\b(adopt\|family\|neighborhood)\b` · `\b(dress up\|outfits?\|avatars?)\b` |

The `\|` in this table is Markdown escaping; write a plain `|` in code. A middle dot separates patterns.

Genre mappings (compare lowercased):
- `genre_l2`: `tycoon`→tycoon; `incremental simulator`, `idle`→incremental_simulator; `tower defense`→tower_defense; `battlegrounds & fighting`, `deathmatch shooter`, `battle royale`→pvp_arena; `1 vs all`→asymmetrical_horror; `escape`, `open world & survival rpg`→survival_extraction; `classic obby`, `tower obby`, `runner`→obby_parkour; `dress up`→social_hangout.
- `genre_l1`: `survival`→survival_extraction; `shooter`→pvp_arena; `obby & platformer`→obby_parkour; `social`, `roleplay & avatar sim`→social_hangout.

About 28% of live games end up `unclassified`. That is correct: sports, vehicle, physics and sandbox games do not fit the nine requested archetypes. Do not force them into one.

**`backend/themes.py`**

```python
@dataclass(frozen=True, slots=True)
class ThemeInput:
    universe_id: int; title: str; ccu: int; breakout_score: float

@dataclass(frozen=True, slots=True)
class Theme:
    id: str                     # curated key, or 'kw:<ngram>'
    label: str
    kind: Literal["curated", "keyword"]
    rising_count: int; total_count: int; total_ccu: int
    lift: float; trend_score: float; is_trending: bool

@dataclass(frozen=True, slots=True)
class ThemeAnalysis:
    themes: tuple[Theme, ...]                        # sorted, at most MAX_THEMES
    by_game: Mapping[int, tuple[str, ...]]           # only IDs present in `themes`

RISING_SET_SIZE = 150; MIN_RISING_COUNT = 3; MIN_LIFT = 1.0; MAX_THEMES = 20
def title_ngrams(title: str) -> set[str]: ...
def analyze_themes(games: Sequence[ThemeInput]) -> ThemeAnalysis: ...
```

Curated themes, matched against the normalized **title**:

| ID | Pattern |
|---|---|
| `anime` | `\b(anime\|jujutsu\|naruto\|shinobi\|ninja\|one piece\|dragon ball\|saiyan\|demon slayer\|bleach\|titan\|jjk)\b` |
| `brainrot` | `\b(brainrots?\|skibidi\|sigma\|tung\|67\|meme)\b` |
| `zombie` | `\b(zombies?\|undead\|infected)\b` |
| `animals_pets` | `\b(pets?\|cats?\|dogs?\|animals?\|capybaras?\|dragons?\|dinos?\|dinosaurs?\|horses?)\b` |
| `vehicles` | `\b(cars?\|bikes?\|trucks?\|trains?\|planes?\|boats?\|drive\|driving\|racing\|moped)\b` |
| `food_cooking` | `\b(food\|restaurant\|cook(ing)?\|pizza\|burger\|cafe\|bakery\|shawarma)\b` |
| `fishing_ocean` | `\b(fish(ing)?\|ocean\|sea\|shark\|underwater)\b` |
| `farming_garden` | `\b(farm(ing)?\|garden\|plants?\|crops?\|seeds?)\b` |
| `superhero_powers` | `\b(super ?hero(es)?\|powers?\|superpowers?\|abilities\|ability)\b` |
| `military_war` | `\b(war\|army\|military\|soldiers?\|tank)\b` |
| `fantasy_medieval` | `\b(swords?\|knights?\|magic\|wizards?\|kingdom\|medieval\|dungeons?\|fantasy)\b` |
| `space_scifi` | `\b(space\|planets?\|galaxy\|aliens?\|robots?\|mech\|ai)\b` |
| `school` | `\b(school\|teacher\|classroom\|college)\b` |
| `prison_crime` | `\b(prison\|jail\|heist\|mafia\|gang\|police\|criminal)\b` |
| `sports` | `\b(soccer\|football\|basketball\|volleyball\|gym\|boxing\|skate)\b` |
| `physics_ragdoll` | `\b(ragdoll\|physics\|crash\|destruction)\b` |
| `speed` | `\bspeed\b` |
| `fashion_avatar` | `\b(fashion\|avatars?\|outfits?\|dress\|makeup)\b` |
| `mining_digging` | `\b(min(e\|ing\|er)\|dig(ging)?\|drill\|ores?)\b` |
| `music` | `\b(music\|karaoke\|piano\|rhythm\|dance)\b` |

Labels are title-cased with ` / ` between the parts (`Animals / Pets`, `Space / Sci-Fi`). A keyword theme's label is its n-gram in title case.

`title_ngrams`:
1. Split the raw title on `[ ] ( ) | - : !`, then normalize each segment.
2. A word is usable if it is longer than 2 characters, contains no digit, and is in none of these sets:
   - `STOPWORDS`: ordinary English function words, pronouns and auxiliaries.
   - `BOILERPLATE`: `update updated updates upd release released beta alpha event events season part version code codes like likes favorite favourite follow join group groups discord roblox game games play playing player players official free robux premium gamepass vip server servers private hour hours day days week weekly daily soon back limited admin abuse huge big best fun friends friend make sure thanks thank please support enjoy visit visits experience experiences christmas xmas winter holiday halloween fischmas anniversary chapter reward rewards exclusive bug bugs fix fixes fixed added add working early access tip tips note warning credits created inspired link earn unlock collect upgrade upgrades use using want need become world worlds time real realistic try start click win wins let going way project ultimate super new`
   - `LOOP_WORDS`: `simulator sim simulators tycoon tycoons tower defense defence td obby obbies parkour rng gacha roll horror scary survival survive surviving survivor survivors escape extraction pvp battleground battlegrounds arena fight fighting battle battles duel duels fps shooter roleplay rp role hangout incremental clicker idle steal build building grow`. Without this set the matrix fills with empty intersections such as Tycoon × "tycoon".
3. Emit singularized unigrams, plus bigrams of adjacent usable words within a segment.
4. Drop any n-gram that a curated pattern matches.

`analyze_themes`:
- The rising set is the top `RISING_SET_SIZE` games by `(-breakout_score, universe_id)`.
- `lift = ((rising_count + 0.5) / (rising_n + 1)) / ((total_count + 0.5) / (total_n + 1))`
- `trend_score = rising_count * log2(1 + lift)`
- `is_trending = rising_count >= 3 and lift >= 1.0`
- Keyword themes are kept only if trending. Drop a unigram when a kept bigram contains it with the same `rising_count`.
- Output order: trending themes by `(-trend_score, id)`, then the remaining curated themes with `total_count >= 1` by `(-total_ccu, id)`. Cut to `MAX_THEMES`.

**`backend/gaps.py`**

```python
@dataclass(frozen=True, slots=True)
class GapInput:
    universe_id: int; title: str; ccu: int; primary_loop: str; themes: tuple[str, ...]

@dataclass(frozen=True, slots=True)
class GapCell:
    loop: str; theme: str
    total_ccu: int; game_count: int; avg_ccu: float; median_ccu: float
    top_game_share: float                          # largest game's CCU / total_ccu
    is_opportunity: bool
    top_games: tuple[tuple[int, str, int], ...]    # up to 5 of (universe_id, title, ccu)

@dataclass(frozen=True, slots=True)
class GapMatrix:
    cells: tuple[GapCell, ...]; median_cell_avg_ccu: float; unclassified_game_count: int

MIN_ACTIVE_CCU = 10
def build_gap_matrix(games: Sequence[GapInput]) -> GapMatrix: ...
```

- Only games with `ccu >= 10` count. `unclassified` games are counted separately and get no row.
- Use the **primary loop only**, so a game sits in one row. It may sit in several theme columns, so column totals must not be added together.
- `is_opportunity` requires all of: `2 <= game_count <= 10`; `avg_ccu >= 1.5 * median_cell_avg_ccu`; `top_game_share <= 0.8`. The last condition rejects niches where one hit game accounts for nearly all the demand.
- Sort cells by `(-is_opportunity, -avg_ccu, loop, theme)`. Emit non-empty cells only.

### Edge cases

Empty or null description; emoji-only or fully non-Latin titles (normalize to `''`, so `unclassified` with no themes unless the genre maps); an empty game list; fewer than 150 games; stylised Unicode letters (handled by NFKC); cells whose total CCU is tiny; score ties resolved by the stated order.

### Required tests

Classifier (empty description unless given):

| Title | `genre_l1` / `genre_l2` | Expected primary |
|---|---|---|
| `[🎄] Garden Tower Defense 🌻` | Strategy / Tower Defense | `tower_defense` |
| `Insomnia [Horror]` | – / – | `asymmetrical_horror` |
| `Escape Kitty's House! [OBBY]` | Obby & Platformer / – | `obby_parkour` |
| `🏰 Sword RNG 🎲` | – / – | `rng_gacha` |
| `99 Nights in the Forest` | Survival / – | `survival_extraction` |
| `Ultimate Battlegrounds` | Action / Battlegrounds & Fighting | `pvp_arena` |
| `Museum Tycoon🏛️` | Simulation / Tycoon | `tycoon` |
| `Gym Star Simulator 💪` | Simulation / Incremental Simulator | `incremental_simulator` |
| `Metro Life 🎄 City RP` | Roleplay & Avatar Sim / Life | `social_hangout` |
| `Turbo Soccer ⚽ [Season 1]` | Sports & Racing / Sports | `unclassified` |
| `(7 DAYS LEFT🔥) Project Wheelie` | Simulation / Vehicle Sim | `unclassified` |

Also: `Sword RNG Simulator` carries both `rng_gacha` and `incremental_simulator` tags; a keyword in 3 rising titles and few others becomes trending; `tycoon`, `update` and `christmas` never become themes; opportunity boundaries at 1, 2, 10 and 11 games and at share 0.8; output is identical across repeated runs and shuffled input.

### Verification

```powershell
uv run pytest tests/test_loops.py tests/test_themes.py tests/test_gaps.py -q
```

---

## Ticket 4: FastAPI REST Layer & Stale-Cache Refresh Orchestrator

### Goal & files

Serve everything from SQLite, and run at most one background poll at a time.

**Create:** `backend/schemas.py` (Pydantic response models), `backend/analysis.py`, `backend/orchestrator.py`, `backend/main.py`, `tests/test_orchestrator.py`, `tests/test_api.py`.

### Interface contracts

**`backend/analysis.py`**

```python
@dataclass(frozen=True, slots=True)
class AnalyzedGame:
    record: GameRecord; metrics: GameMetrics; loops: LoopResult; themes: tuple[str, ...]

@dataclass(frozen=True, slots=True)
class Analysis:
    games: Mapping[int, AnalyzedGame]; themes: tuple[Theme, ...]; gaps: GapMatrix; built_at: int

class AnalysisCache:
    def __init__(self, db: aiosqlite.Connection, *, now: Callable[[], float] = time.time) -> None: ...
    def invalidate(self) -> None: ...
    async def get(self) -> Analysis: ...     # rebuilds only when invalidated; concurrent callers share one rebuild
```

A rebuild loads games plus snapshots from the last 72h **before the newest snapshot** (plus each game's latest), then runs Tickets 2 and 3. Themes and gaps use only games whose latest snapshot is within 72h of the newest one. Run the CPU work in `asyncio.to_thread`. Cache loop results by `(universe_id, hash of title + description + genres)` so text is not re-classified on every chunk. Invalidation during a rebuild must trigger another rebuild on the next `get`.

**`backend/orchestrator.py`**

```python
PollFn = Callable[..., Awaitable[PollResult]]     # same signature as ingest.run_poll

@dataclass(frozen=True, slots=True)
class RefreshDecision:
    started: bool
    reason: Literal["started", "already_running", "fresh", "cooldown"]
    retry_after_seconds: int | None

class RefreshOrchestrator:
    def __init__(self, settings: Settings, db: aiosqlite.Connection, cache: AnalysisCache, *,
                 poll: PollFn = run_poll, now: Callable[[], float] = time.time) -> None: ...
    async def startup(self) -> None: ...                  # fail_interrupted_runs, load last good finish + latest_finished_run
    async def request_manual(self) -> RefreshDecision: ...
    async def request_auto(self) -> RefreshDecision: ...  # starts only if stale
    def status(self) -> RefreshStatus: ...
    async def shutdown(self) -> None: ...                 # cancel and await the running task
```

- One `asyncio.Lock` guards check-and-start. The poll runs in one `asyncio.Task`, held by a strong reference. The lock is **not** held during the poll.
- Stale: no good run yet, or the last good run (`success` or `partial`) finished more than `stale_after_seconds` ago.
- Cooldown: 60 seconds after any run finishes for manual refresh. For auto refresh, 300 seconds after a **failed** run, so page polling cannot hammer Roblox during an outage.
- Each progress callback updates the in-memory status and invalidates the cache.
- Catch and record unexpected exceptions from the task. They must not be lost or crash the server.

**`backend/main.py`**: `def create_app(settings: Settings | None = None, *, poll: PollFn = run_poll) -> FastAPI` and module-level `app = create_app()`. Use a lifespan handler to open the read connection, then create the cache and the orchestrator. Importing the module must not touch the database or the network. Run with **one** worker.

**Endpoints**

| Method & path | Behaviour |
|---|---|
| `GET /api/health` | `{"status":"ok"}`; no database access |
| `GET /api/status` | `RefreshStatus`; never triggers a refresh |
| `POST /api/refresh` | Manual refresh. `202` if started, `200` if not |
| `GET /api/games` | Filtered list. Calls `request_auto()` first, then **returns cached data immediately** |
| `GET /api/gaps` | Gap matrix. Also calls `request_auto()` |
| `GET /api/games/{universe_id}` | One game, with description. `404` if unknown |
| `GET /api/games/{universe_id}/history` | All snapshots, ascending. `404` if unknown |

`GET /api/games` query parameters (all optional, combined with AND):

| Parameter | Type / values | Default |
|---|---|---|
| `view` | `early_jumps`, `validated_traction`, `all` | `early_jumps` |
| `min_like_ratio` | float 0–100. A null ratio is excluded when this is above 0 | `0` |
| `created_within_days` / `updated_within_days` | int ≥ 1 | none |
| `loop` | loop ID or `unclassified`; repeatable (OR) | none |
| `loop_match` | `any` (any tag) or `primary` | `any` |
| `theme` | theme ID | none |
| `min_ccu` / `max_ccu` | int ≥ 0, inclusive | none |
| `sort` | `breakout_score`, `ccu`, `growth_24h`, `growth_72h`, `like_ratio`, `ccu_per_visit`, `favorites_per_visit`, `visits`, `favorites`, `created_at`, `updated_at`, `title` | `breakout_score` |
| `order` | `asc`, `desc` | `desc` |
| `limit` / `offset` | 1–500 / ≥ 0 | `100` / `0` |

Growth sorts use `adjusted_pct`. **Nulls sort last in both directions.** Ties break on `universe_id` ascending. `min_ccu > max_ccu` returns `422`.

**Response schemas** (example values)

```jsonc
// RefreshStatus
{ "state": "running",                    // "idle" | "running"
  "phase": "fetching",                   // "discovering" | "fetching" | null
  "trigger": "auto",                     // "manual" | "auto" | null
  "games_planned": 1500, "games_done": 400,
  "started_at": "2026-12-16T16:40:00Z",  // null when idle
  "last_success_at": "2026-12-16T15:02:11Z",  // null before the first good run
  "is_stale": true,
  "last_run_status": "success",          // "success" | "partial" | "failed" | null
  "last_error": null }

// POST /api/refresh
{ "started": false, "reason": "cooldown", "retry_after_seconds": 42, "status": { /* RefreshStatus */ } }

// GameRow
{ "universe_id": 994732206, "root_place_id": 2753915549, "title": "Blox Fruits",
  "creator_name": "Gamer Robot Inc", "creator_type": "Group",
  "genre_l1": "RPG", "genre_l2": "Action RPG",
  "roblox_url": "https://www.roblox.com/games/2753915549",
  "created_at": "2019-01-16T03:29:19Z", "updated_at": "2026-12-09T05:39:32Z",
  "captured_at": "2026-12-16T16:40:00Z", "discovery_source": "sort:top-playing-now",
  "ccu": 282546, "visits": 66100015407, "favorites": 20453122,
  "upvotes": 13004664, "downvotes": 1077582,
  "like_ratio": 92.35, "ccu_per_visit": 0.00000427, "favorites_per_visit": 0.000309,
  "growth_24h": { "baseline_at": "2026-12-15T18:00:00Z", "baseline_ccu": 250000, "delta": 32546,
                  "pct": 13.02, "market_ratio": 1.1, "adjusted_pct": 2.74 },   // or null
  "growth_72h": null,
  "ccu_slope_per_hour": 1435.2,          // or null
  "snapshot_count": 2, "is_cold_start": false, "breakout_score": 13.25,
  "is_early_jump": false, "early_jump_reason": null,
  "is_validated_traction": false, "traction_provisional": false,
  "primary_loop": "unclassified", "loops": [], "themes": [] }

// GET /api/games
{ "total": 152, "limit": 100, "offset": 0, "items": [ /* GameRow */ ],
  "view_counts": { "early_jumps": 152, "validated_traction": 221, "all": 1458 },
  "refresh": { /* RefreshStatus */ } }

// GET /api/games/{id}
{ /* all GameRow fields */ "description": "..." }

// GET /api/games/{id}/history
{ "universe_id": 994732206,
  "points": [ { "timestamp": "2026-12-16T16:40:00Z", "ccu": 282546, "visits": 66100015407,
                "favorites": 20453122, "upvotes": 13004664, "downvotes": 1077582 } ] }

// GET /api/gaps
{ "loops":  [ { "id": "tycoon", "label": "Tycoon" } ],      // all nine, fixed order
  "themes": [ { "id": "food_cooking", "label": "Food / Cooking", "kind": "curated", "rising_count": 4,
                "total_count": 15, "total_ccu": 120000, "lift": 2.81, "trend_score": 7.71, "is_trending": true } ],
  "cells":  [ { "loop": "tycoon", "theme": "food_cooking", "total_ccu": 93112, "game_count": 9,
                "avg_ccu": 10345.78, "median_ccu": 3502, "top_game_share": 0.55, "is_opportunity": true,
                "top_games": [ { "universe_id": 1, "title": "Example Restaurant", "ccu": 51212 } ] } ],
  "median_cell_avg_ccu": 4544.75, "unclassified_game_count": 414,
  "refresh": { /* RefreshStatus */ } }
```

`view_counts` reflects every filter except `view`, so the tab counts stay meaningful while filtering.

### Edge cases

- Empty database: `200` with empty lists and `refresh.state == "running"`.
- Ten simultaneous stale reads start exactly one poll.
- A poll that fails leaves cached data served and fills `last_error`.
- A crash mid-poll leaves a `running` row; `startup` marks it `failed`.
- `GET /api/games/{id}` for an ID above 2^31 works.
- Server shutdown during a poll exits promptly without a traceback.

### Required tests (no network: inject `poll`)

Use `httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")`. `ASGITransport` does not run lifespan handlers, so wrap the test in `async with app.router.lifespan_context(app):`. Seed the temporary database through `write_chunk`. Cover every edge case above, each filter alone and combined, null-last sorting in both directions, pagination, 422 responses, the fresh / cooldown / already-running decisions, and that repeated filtering makes zero poll calls while the data is fresh.

### Verification

```powershell
uv run pytest -q
```

Then, in one terminal:

```powershell
uv run uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

And in another (the first call starts a live poll, and rows appear within about 30 seconds):

```powershell
curl.exe -s "http://127.0.0.1:8000/api/games?view=all&limit=2"
curl.exe -s -X POST "http://127.0.0.1:8000/api/refresh"
curl.exe -s "http://127.0.0.1:8000/api/status"
curl.exe -s "http://127.0.0.1:8000/api/gaps"
```

Pass: all tests green; the POST returns `"reason":"already_running"`; `games_done` increases between status calls; `games` then returns live rows.

---

## Ticket 5: React + Vite + Tailwind Analytics Dashboard

### Goal & files

A dense, dark, single-page analytics UI over the Ticket 4 API.

**Create in `frontend/`:** `package.json`, `package-lock.json` (generated), `tsconfig.json`, `vite.config.ts`, `index.html`, `src/main.tsx`, `src/index.css`, `src/App.tsx`, `src/api/types.ts`, `src/api/client.ts`, `src/lib/format.ts`, `src/lib/filters.ts`, `src/components/{Header,FilterBar,GameTable,GapMatrix,GameDrawer,Sparkline,LoopTag}.tsx`, `src/lib/format.test.ts`, `src/lib/filters.test.ts`.

### Interface contracts

**Dependencies** (resolved together without peer conflicts on 2026-12-16): `react` and `react-dom` `^19.3.1`, `@tanstack/react-query` `^5.108.7`. Dev: `vite ^8.4.4`, `@vitejs/plugin-react ^6.3.1`, `tailwindcss` and `@tailwindcss/vite` `^4.3.5`, `typescript ^7.0.2`, `vitest ^5.1.2`, `@types/react ^19`, `@types/react-dom ^19`, `@types/node ^24`. Add no chart or component library.

Scripts: `dev` = `vite`, `build` = `tsc --noEmit && vite build`, `test` = `vitest run`.

**Tailwind 4 is configured through CSS.** Put `@import "tailwindcss";` and an `@theme` block in `src/index.css` and add `tailwindcss()` to the Vite plugins. Do not create `tailwind.config.js` or a PostCSS config.

**`vite.config.ts`:** `server: { host: "127.0.0.1", port: 5173, strictPort: true, proxy: { "/api": "http://127.0.0.1:8000" } }`. Use `127.0.0.1`, not `localhost`, which can resolve to IPv6 on Windows. The app calls relative `/api/...` URLs, so no CORS setup is needed.

```ts
// src/api/types.ts mirrors the Ticket 4 schemas exactly; nullable fields are `T | null`
export type View = "early_jumps" | "validated_traction" | "all";
export interface Filters {
  view: View; minLikeRatio: number;
  createdWithinDays: 14 | 30 | 90 | null; updatedWithinDays: 7 | 14 | 30 | null;
  loops: string[]; loopMatch: "any" | "primary"; theme: string | null;
  minCcu: number | null; maxCcu: number | null;
  sort: SortKey; order: "asc" | "desc"; offset: number;
}

// src/lib/filters.ts
export const DEFAULT_FILTERS: Filters;
export function toQueryString(f: Filters): string;                 // omits defaults and nulls
export function filtersFromSearch(search: string): Filters;        // ignores invalid values

// src/api/client.ts: throws ApiError with the status and message on non-2xx
export function getGames(f: Filters, signal?: AbortSignal): Promise<GamesResponse>;
export function getGame(id: number, signal?: AbortSignal): Promise<GameDetail>;
export function getHistory(id: number, signal?: AbortSignal): Promise<HistoryResponse>;
export function getGaps(signal?: AbortSignal): Promise<GapsResponse>;
export function getStatus(signal?: AbortSignal): Promise<RefreshStatus>;
export function postRefresh(): Promise<RefreshResponse>;

// src/lib/format.ts: null renders as "–"
export function compact(n: number | null): string;        // 66100015407 -> "66.1B"
export function pct(n: number | null, signed?: boolean): string;
export function ratio(n: number | null): string;          // 0.00000427 -> "0.0004%"
export function relativeTime(iso: string | null, now?: number): string;

// src/components/Sparkline.tsx: hand-written inline SVG
export function Sparkline(p: { points: { t: number; v: number }[]; label: string; height?: number }): JSX.Element;
```

**Behaviour**

- **Header:** app name, "Updated 12m ago", and a **Refresh / Poll Now** button. While running it is disabled and shows `Polling 400 / 1,500` with a thin progress bar. Show a banner for `last_error`, and show the `cooldown` reason when a refresh is declined.
- **Data flow:** loading the page calls `/api/games`, which starts the automatic refresh when the data is stale. Poll `/api/status` every 3s while running and every 60s while idle. While running, refetch games and gaps every 10s, and once more when the state becomes `idle`. Keep the previous rows visible during refetches.
- **FilterBar:** three view tabs with counts; Like Ratio slider plus number input, with `75%` and `85%` presets; Game Age (14 / 30 / 90 days / All Time); Last Updated (Any / 7 / 14 / 30 days); multi-select loop chips including Unclassified; CCU min and max; Reset. Debounce the slider and number inputs by 250ms. Any filter change resets `offset` to 0. Mirror filters to the URL query with `history.replaceState`.
- **GameTable columns:** Title (with creator), Loop, CCU, Growth (adjusted % from the best window; tooltip shows raw %, baseline CCU and baseline time), Score, Like %, CCU/Visits, Favs/Visits, Visits, Age, Updated. Sort on the server by clicking headers, with `aria-sort`. Growth sorts by `growth_72h`. Sticky header, rows about 36px high, right-aligned tabular numerals, horizontal scroll on narrow screens, Previous / Next paging. Cold-start rows show a `NEW` badge instead of growth. Provisional traction shows a `provisional` badge.
- **GapMatrix:** collapsible panel. Rows are loops, columns are themes. A toggle picks **Trending only** (default) or all themes. Each cell shows average CCU (large), game count and total CCU, with background intensity by log of average CCU. Opportunity cells get an outline and a text label, not colour alone. Clicking a cell sets `view=all`, `loops=[loop]`, `loopMatch=primary`, `theme`, `minCcu=10`, clears the other filters and scrolls to the table. Show the active theme as a removable chip.
- **GameDrawer:** slides in from the right when a row is clicked or Enter is pressed on it. Contents: title, creator, loop and theme tags, CCU and Visits sparklines with min, max and latest values, the velocity metrics (`CCU/Visits`, `Favorites/Visits`, `Like %`, 24h and 72h growth, slope per hour), description, and an **Open on Roblox** link (`target="_blank" rel="noreferrer"`). Close on Escape, backdrop click or the close button; return focus to the row.
- **Style:** near-black background, one accent colour, green and red only for growth direction (always with a + or − sign).

### Edge cases

First ever load (empty database, poll running): show "First poll in progress, results appear as they arrive", not "no results". No matches: offer Reset. Backend down: show an error with Retry, not a blank page. Sparkline with 1 point: draw a dot and the note "Trend appears after the next poll". Flat series: centre the line and avoid dividing by zero. Space points by real time, since polls are irregular. Roblox text is untrusted: render it as text only, never with `dangerouslySetInnerHTML`.

### Verification

```powershell
npm --prefix frontend install
npm --prefix frontend test
npm --prefix frontend run build
```

Then, with the Ticket 4 server running:

```powershell
npm --prefix frontend run dev
```

Pass: tests and build succeed. At `http://127.0.0.1:5173`, live rows load; each filter changes the table and the URL; sorting works; on a freshly populated database, a gap cell filters the table to the same number of games the cell shows; the drawer opens with sparklines and a working Roblox link; the browser console has no errors.

---

## Ticket 6: Single-Command Local Runner & End-to-End Verification

### Goal & files

**Create:** `run.py` (standard library only), `run.bat`, `run.sh`. **Modify:** `README.md`.

### Interface contracts

```
run.bat [--no-browser] [--check]      # Windows
./run.sh [--no-browser] [--check]     # macOS / Linux
```

Both wrappers change to the repository root and run `uv run python run.py` with all arguments forwarded, and they return its exit code. If `uv` is missing, print the install URL and exit 1. `run.sh` needs LF line endings: add a `.gitattributes` containing `*.sh text eol=lf` and `*.bat text eol=crlf`.

```python
def ensure_frontend_deps(root: Path) -> None: ...
def port_is_free(port: int) -> bool: ...
def wait_for_http(url: str, timeout: float, procs: Sequence[subprocess.Popen[bytes]]) -> None: ...
def stop(procs: Sequence[subprocess.Popen[bytes]]) -> None: ...
def check() -> bool: ...
def main(argv: Sequence[str] | None = None) -> int: ...
```

Startup sequence:
1. Check that `node` is available and that ports 8000 and 5173 are free. Name the busy port in the error. Never kill the process that holds it.
2. Run `npm ci` in `frontend/` if `node_modules` is missing or older than `package-lock.json`. Find npm with `shutil.which("npm")`, because on Windows it is `npm.cmd`.
3. Start `[sys.executable, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", "8000"]`.
4. Start Vite as `[node, "node_modules/vite/bin/vite.js"]` with `cwd=frontend`. **Do not go through `npm run dev`:** on Windows that leaves an orphaned Node process after shutdown.
5. Wait for `http://127.0.0.1:8000/api/health` and `http://127.0.0.1:5173/`, at most 60s each. Print the URL and open the browser unless `--no-browser` or `--check` is set.
6. On Ctrl+C, or if either process exits, stop both: terminate, wait 10s, then kill. Return 0 on Ctrl+C and 1 if a child died unexpectedly.

`--check` runs steps 1–5 against the real database and live Roblox, then asserts through the Vite proxy (port 5173):
- `/` contains `<div id="root">`;
- `/api/games?view=all` reaches `total >= 1` within 120s;
- the top game's `/history` has at least one point, and its `roblox_url` contains its `root_place_id`;
- `/api/gaps` returns nine loops;
- two simultaneous `POST /api/refresh` calls do not both return `started: true`.

It then stops both servers, confirms both ports are free, prints `E2E CHECK PASSED` or the failing assertion, and exits 0 or 1.

**`README.md` sections:** what it does; prerequisites (uv, Node 22.12+); quick start; how refresh works (on demand, stale after 30 minutes, **a full poll takes about 3 minutes because of Roblox limits, with results appearing progressively**); how Early Jumps, Validated Traction, the breakout score and opportunity cells are defined; configuration (the `TRACKER_*` table and `seed_keywords.txt`); running tests; data location and reset (delete `data/`); troubleshooting (port in use, 429s, bare `python` being too old); limitations.

Limitations to state: growth exists only between polls you actually ran; Roblox's `created` date is when the experience was created, not when it was released; the endpoints are public but undocumented and may change.

### Edge cases

Port already in use; Ctrl+C during `npm ci` or during a live poll; a child crashing at startup (print its output and stop the other); a repository path containing spaces; running from another directory; a second launch while the first is running.

### Verification

```powershell
uv run pytest -q
npm --prefix frontend test
.\run.bat --check
```

Pass: all tests green, and the last command prints `E2E CHECK PASSED` with exit code 0. Finally, run `.\run.bat`, confirm the dashboard opens, press Ctrl+C, and confirm that this prints nothing:

```powershell
Get-NetTCPConnection -LocalPort 8000,5173 -State Listen -ErrorAction SilentlyContinue
```
