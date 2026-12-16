"""Runtime settings, overridable through TRACKER_* environment variables."""

import os
from dataclasses import dataclass, fields
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
ENV_PREFIX = "TRACKER_"
MAX_GAMES_BATCH = 50
MAX_VOTES_BATCH = 100


@dataclass(frozen=True)
class Settings:
    db_path: Path = Path("data/tracker.db")
    seed_keywords_path: Path = Path("backend/seed_keywords.txt")
    games_rate: float = 0.1667
    games_burst: int = 1
    votes_rate: float = 1.0
    votes_burst: int = 2
    explore_rate: float = 1.0
    explore_burst: int = 2
    search_rate: float = 2.0
    search_burst: int = 1
    games_batch_size: int = MAX_GAMES_BATCH
    votes_batch_size: int = MAX_VOTES_BATCH
    max_sort_pages: int = 10
    discovery_limit: int = 1500
    carryover_limit: int = 1000
    carryover_max_age_days: int = 14
    carryover_min_ccu: int = 10
    request_timeout_seconds: float = 20.0
    stale_after_seconds: int = 21_600

    def __post_init__(self) -> None:
        for name in ("db_path", "seed_keywords_path"):
            path = Path(getattr(self, name))
            object.__setattr__(self, name, path if path.is_absolute() else REPO_ROOT / path)
        for name, maximum in (("games_batch_size", MAX_GAMES_BATCH), ("votes_batch_size", MAX_VOTES_BATCH)):
            object.__setattr__(self, name, max(1, min(maximum, getattr(self, name))))

    @classmethod
    def from_env(cls) -> "Settings":
        overrides: dict[str, Path | float | int] = {}
        for field in fields(cls):
            variable = ENV_PREFIX + field.name.upper()
            raw = os.environ.get(variable, "").strip()
            if not raw:
                continue
            convert = Path if isinstance(field.default, Path) else type(field.default)
            try:
                overrides[field.name] = convert(raw)
            except ValueError as exc:
                raise ValueError(f"invalid value for {variable}: {raw!r}") from exc
        return cls(**overrides)  # type: ignore[arg-type]
