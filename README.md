# Roblox Trend Tracker

A local dashboard for spotting Roblox experiences that are taking off. It polls Roblox's public
endpoints, stores a snapshot of each game in SQLite, and shows:

- **Early Jumps**: games growing quickly or unusually busy for their age.
- **Validated Traction**: mid-sized games with strong retention.
- **All Games**: everything tracked, with search, filters, sorting and a per-game history drawer.
- **Opportunities**: gameplay loop × theme combinations with demand and little competition.

Everything runs on your machine. No account, API key or LLM is involved.

## Prerequisites

- [uv](https://docs.astral.sh/uv/getting-started/installation/) (it installs Python 3.12 and the
  Python packages for you)
- [Node.js](https://nodejs.org/) 22.12 or newer, including npm

## Quick start

Windows:

```powershell
.\run.bat
```

macOS / Linux:

```sh
./run.sh
```

The first run installs the frontend dependencies, then starts the backend on
`http://127.0.0.1:8000` and the dashboard on <http://127.0.0.1:5173/>, and opens the dashboard in
your browser. Press Ctrl+C to stop both.

| Option | Effect |
|---|---|
| `--no-browser` | Do not open a browser. |
| `--check` | Start everything, verify it end to end against live Roblox, stop, and exit 0 (passed) or 1. |

## Updates every 6 hours

**While the app is running**, it updates itself whenever the last successful update is more than
6 hours old. No browser has to be open. *Update now* starts one at any time.

**While the app is closed**, Windows Task Scheduler can do it. Set this up once, after the first run:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\schedule_updates.ps1
```

This adds the task *Roblox Trend Tracker Update*, which runs `python -m backend.update` in the
background at 00:00, 06:00, 12:00 and 18:00. It runs while you are signed in. It does not wake the
computer: an update missed while it was off or asleep runs once it is back. Results are logged in
`data/update.log`. If you move this folder, run the command again. To remove the task:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\schedule_updates.ps1 -Remove
```

On macOS / Linux, add this to `crontab -e` instead:

```
0 */6 * * * cd /path/to/roblox_trends && .venv/bin/python -m backend.update
```

A scheduled update is skipped if the data is less than an hour old (`--force` overrides this), and
tries up to three times, 5 minutes apart, if it fails. The app and the scheduled task never poll at
the same time, and an open dashboard shows the progress and results of both.

**A full update takes 3 to 5 minutes because of Roblox rate limits, with results appearing
progressively** as each batch of games is stored. The dashboard stays usable meanwhile and shows
cached data.

A manual update is declined for 60 seconds after one finishes. After a failed update, the app waits
5 minutes before trying again.

A poll discovers games from Roblox's discovery sorts and from keyword searches, up to 1,500 games,
and also re-checks up to 1,000 recently tracked games that are still active.

## Definitions

**Growth** is measured over two windows, 24 hours and 72 hours. The baseline is the oldest snapshot
inside the window (with 30 minutes of leeway, since updates never start at exactly the same second)
that is at least 20 minutes older than the latest one. *Raw growth* is
`current CCU / max(baseline CCU, 10) - 1`. *Adjusted growth* divides that ratio by the median ratio
of the whole market over the same period (games with a baseline of at least 100 CCU; used only when
there are 30 or more of them), so a platform-wide weekend spike does not count as a breakout.
A game without a 72-hour baseline is a *cold start*.

**Early Jumps** and **Validated Traction** list only games seen in the last 72 hours of data. Older
ones stay in **All Games**, marked *last seen*.

**Early Jumps** need at least 50 CCU and one of:

1. growth: in either window, at least 50 more players **and** adjusted growth of 50% or more; or
2. CCU per visit: at least 1,000 visits and `CCU / visits` of 0.001 or more, provided the game is a
   cold start or its best adjusted growth is above -20%.

**Validated Traction** needs all of:

- 2,000 to 25,000 CCU;
- favorites per visit of 0.005 or more;
- positive adjusted 72-hour growth. Without a 72-hour baseline this cannot be tested, and the game
  is marked *provisional*.

**Breakout score** (0 to 100) is a weighted sum, scaled down for small games:

| Part | Meaning (each clamped to 0–1) | Weight | Weight without growth data |
|---|---|---|---|
| velocity | `log2(1 + best adjusted growth) / 4` (declines count as 0) | 0.50 | – |
| surge | `CCU / max(visits, 1000)` on a log scale from 0.00001 to 0.01 | 0.25 | 0.70 |
| quality | like ratio from 50% to 100%; neutral 0.5 below 20 votes | 0.15 | 0.20 |
| retention | favorites per visit, full marks at 0.05 | 0.10 | 0.10 |

The sum is multiplied by `log10(CCU + 1) / 3` (capped at 1, reached near 1,000 CCU).

**Opportunity cells.** Each game with at least 10 CCU gets one primary gameplay loop (from its
title, description and genre) and any number of themes (from its title). Only games seen in the last
72 hours of data are used. A loop × theme cell is an opportunity when all of these hold:

- it has 2 to 10 games;
- its average CCU is at least 1.5 times the median of all cells' average CCU;
- no single game holds more than 80% of the cell's CCU.

## Configuration

Set any of these environment variables before starting:

| Variable | Default | Meaning |
|---|---|---|
| `TRACKER_DB_PATH` | `data/tracker.db` | Database file. Relative paths start at the repository root. |
| `TRACKER_SEED_KEYWORDS_PATH` | `backend/seed_keywords.txt` | Search keywords for discovery. |
| `TRACKER_STALE_AFTER_SECONDS` | `21600` | Age at which the running app updates the data by itself. |
| `TRACKER_DISCOVERY_LIMIT` | `1500` | Maximum discovered games per poll. |
| `TRACKER_CARRYOVER_LIMIT` | `1000` | Maximum previously tracked games re-checked per poll. |
| `TRACKER_CARRYOVER_MAX_AGE_DAYS` | `14` | Stop re-checking games not seen for this long. |
| `TRACKER_CARRYOVER_MIN_CCU` | `10` | Minimum last CCU for a game to be re-checked. |
| `TRACKER_MAX_SORT_PAGES` | `10` | Pages of discovery sorts to read. |
| `TRACKER_GAMES_BATCH_SIZE` | `50` | IDs per game-details request (maximum 50). |
| `TRACKER_VOTES_BATCH_SIZE` | `100` | IDs per votes request (maximum 100). |
| `TRACKER_GAMES_RATE` / `TRACKER_GAMES_BURST` | `0.1667` / `1` | Game-details requests per second / burst. |
| `TRACKER_VOTES_RATE` / `TRACKER_VOTES_BURST` | `1.0` / `2` | Votes (and, separately, icon) requests per second / burst. |
| `TRACKER_EXPLORE_RATE` / `TRACKER_EXPLORE_BURST` | `1.0` / `2` | Discovery-sort requests per second / burst. |
| `TRACKER_SEARCH_RATE` / `TRACKER_SEARCH_BURST` | `2.0` / `1` | Search requests per second / burst. |
| `TRACKER_REQUEST_TIMEOUT_SECONDS` | `20` | Timeout for one Roblox request. |

Raising the request rates causes lockouts from Roblox and makes polls slower, not faster.

`backend/seed_keywords.txt` holds one search keyword per line; text after `#` is a comment. Edit it
to steer discovery towards the genres you care about. Changes apply from the next poll.

## Running tests

```powershell
uv run pytest -q
```

```powershell
npm --prefix frontend test
```

The frontend tests need the dependencies installed (`npm --prefix frontend ci`, or run the app
once). Neither suite uses the network. The live end-to-end check is:

```powershell
.\run.bat --check
```

## Data and reset

All data is in `data/` (by default `data/tracker.db` and its SQLite side files). To start over, stop
the app and delete the `data/` folder. History, and therefore growth, starts again from zero.

## Troubleshooting

- **"port 8000 (or 5173) already in use"**: another copy of the tracker, or another program, holds
  the port. The runner never kills it. Stop it yourself; on Windows, find its process ID with
  `Get-NetTCPConnection -LocalPort 8000,5173 -State Listen`.
- **429 errors or a partial poll**: Roblox is rate limiting you, sometimes for 30 to 45 seconds. The
  client backs off and retries. Avoid running several pollers at once, and wait before refreshing
  again.
- **`python` fails or is too old**: do not run `python run.py` directly. Use `run.bat` / `run.sh` or
  `uv run python run.py`; uv provides the right Python.
- **"uv is not installed"**: install it from the link above and open a new terminal.
- **"Terminate batch job (Y/N)?" after Ctrl+C**: a Windows `cmd` quirk. The servers are already
  stopping; either answer is fine.
- **The dashboard reports an "interrupted" poll**: the app was stopped while a poll was running
  (including at the end of `--check`). Stored results are kept; refresh to poll again.

## Limitations

- Growth exists only between updates that actually ran, and a fresh database has no growth figures.
- Roblox's `created` date is when the experience was created, not when it was released.
- The endpoints are public but undocumented and may change or stop working.
- Discovery does not cover every experience on Roblox, only what the sorts and searches return.
- Game icons are loaded by your browser from Roblox's image servers.
- The servers listen on `127.0.0.1` only and have no authentication; this is a single-user tool.
