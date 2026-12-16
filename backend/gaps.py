"""(Core Loop x Theme) aggregation and opportunity detection. Pure functions: no I/O."""

from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median

from backend.loops import UNCLASSIFIED

MIN_ACTIVE_CCU = 10

_MIN_GAMES, _MAX_GAMES = 2, 10
_MIN_AVG_MULTIPLE = 1.5
_MAX_TOP_SHARE = 0.8
_TOP_GAMES = 5


@dataclass(frozen=True, slots=True)
class GapInput:
    universe_id: int
    title: str
    ccu: int
    primary_loop: str
    themes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class GapCell:
    loop: str
    theme: str
    total_ccu: int
    game_count: int
    avg_ccu: float
    median_ccu: float
    top_game_share: float  # largest game's CCU / total_ccu
    is_opportunity: bool
    top_games: tuple[tuple[int, str, int], ...]  # up to 5 of (universe_id, title, ccu)


@dataclass(frozen=True, slots=True)
class GapMatrix:
    cells: tuple[GapCell, ...]
    median_cell_avg_ccu: float
    unclassified_game_count: int


def _build_cell(loop: str, theme: str, games: Sequence[GapInput], median_avg: float) -> GapCell:
    ranked = sorted(games, key=lambda game: (-game.ccu, game.universe_id))
    total = sum(game.ccu for game in ranked)
    average = total / len(ranked)
    top_share = ranked[0].ccu / total
    return GapCell(
        loop=loop,
        theme=theme,
        total_ccu=total,
        game_count=len(ranked),
        avg_ccu=average,
        median_ccu=float(median(game.ccu for game in ranked)),
        top_game_share=top_share,
        is_opportunity=(
            _MIN_GAMES <= len(ranked) <= _MAX_GAMES
            and average >= _MIN_AVG_MULTIPLE * median_avg
            and top_share <= _MAX_TOP_SHARE
        ),
        top_games=tuple((game.universe_id, game.title, game.ccu) for game in ranked[:_TOP_GAMES]),
    )


def build_gap_matrix(games: Sequence[GapInput]) -> GapMatrix:
    grouped: dict[tuple[str, str], list[GapInput]] = {}
    unclassified = 0
    for game in games:
        if game.ccu < MIN_ACTIVE_CCU:
            continue
        if game.primary_loop == UNCLASSIFIED:
            unclassified += 1
            continue
        for theme in set(game.themes):
            grouped.setdefault((game.primary_loop, theme), []).append(game)

    averages = [sum(game.ccu for game in found) / len(found) for found in grouped.values()]
    median_avg = float(median(averages)) if averages else 0.0
    cells = (_build_cell(loop, theme, found, median_avg) for (loop, theme), found in grouped.items())
    return GapMatrix(
        cells=tuple(sorted(cells, key=lambda c: (not c.is_opportunity, -c.avg_ccu, c.loop, c.theme))),
        median_cell_avg_ccu=median_avg,
        unclassified_game_count=unclassified,
    )
