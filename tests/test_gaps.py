import random

import pytest

from backend.gaps import GapCell, GapInput, build_gap_matrix


def cell_games(theme: str, ccus: list[int], loop: str = "tycoon", start: int = 1) -> list[GapInput]:
    return [GapInput(start + i, f"{theme} {i}", ccu, loop, (theme,)) for i, ccu in enumerate(ccus)]


def filler() -> list[GapInput]:
    """Three small cells that pin the median cell average at 100."""
    return [g for i in range(3) for g in cell_games(f"filler{i}", [100], start=1000 + i)]


def target(ccus: list[int]) -> GapCell:
    matrix = build_gap_matrix(filler() + cell_games("target", ccus))
    return next(cell for cell in matrix.cells if cell.theme == "target")


@pytest.mark.parametrize(("count", "expected"), [(1, False), (2, True), (10, True), (11, False)])
def test_opportunity_game_count_bounds(count: int, expected: bool) -> None:
    assert target([1000] * count).is_opportunity is expected


@pytest.mark.parametrize(("ccus", "expected"), [([800, 200], True), ([801, 199], False)])
def test_opportunity_top_share_bound(ccus: list[int], expected: bool) -> None:
    assert target(ccus).is_opportunity is expected


@pytest.mark.parametrize(("ccu", "expected"), [(150, True), (149, False)])
def test_opportunity_average_bound(ccu: int, expected: bool) -> None:
    assert target([ccu, ccu]).is_opportunity is expected


def test_cell_statistics_and_top_games() -> None:
    cell = target([10, 60, 20, 50, 30, 40])
    assert (cell.total_ccu, cell.game_count, cell.avg_ccu, cell.median_ccu) == (210, 6, 35.0, 35.0)
    assert cell.top_game_share == 60 / 210
    assert [ccu for _, _, ccu in cell.top_games] == [60, 50, 40, 30, 20]


def test_filtering_unclassified_and_multiple_themes() -> None:
    matrix = build_gap_matrix(
        [
            GapInput(1, "a", 10, "tycoon", ("x", "y")),
            GapInput(2, "b", 9, "tycoon", ("x",)),
            GapInput(3, "c", 500, "unclassified", ("x",)),
            GapInput(4, "d", 9, "unclassified", ()),
            GapInput(5, "e", 500, "pvp_arena", ()),
        ]
    )
    assert [(c.loop, c.theme, c.game_count) for c in matrix.cells] == [("tycoon", "x", 1), ("tycoon", "y", 1)]
    assert matrix.unclassified_game_count == 1


def test_sort_order_puts_opportunities_first_then_ties_by_name() -> None:
    games = (
        filler()
        + cell_games("huge", [9000])
        + cell_games("niche", [500, 500], start=50)
        + cell_games("b", [100], loop="pvp_arena", start=60)
    )
    keys = [(c.loop, c.theme) for c in build_gap_matrix(games).cells]
    assert keys == [
        ("tycoon", "niche"),
        ("tycoon", "huge"),
        ("pvp_arena", "b"),
        ("tycoon", "filler0"),
        ("tycoon", "filler1"),
        ("tycoon", "filler2"),
    ]


def test_empty_input() -> None:
    matrix = build_gap_matrix([])
    assert (matrix.cells, matrix.median_cell_avg_ccu, matrix.unclassified_game_count) == ((), 0.0, 0)


def test_output_is_independent_of_input_order() -> None:
    games = filler() + cell_games("tie", [500, 500, 500, 500, 500, 500], start=50)
    expected = build_gap_matrix(games)
    assert build_gap_matrix(games) == expected
    assert build_gap_matrix(random.Random(5).sample(games, len(games))) == expected
