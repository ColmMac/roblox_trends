import random

import pytest

from backend.themes import MAX_THEMES, ThemeInput, analyze_themes, title_ngrams


def game(uid: int, title: str, score: float = 0.0, ccu: int = 100) -> ThemeInput:
    return ThemeInput(uid, title, ccu, score)


def _population() -> list[ThemeInput]:
    """150 rising games (three mention lantern) above 300 quiet ones (one does)."""
    rising = [game(uid, "Lantern Keeper" if uid <= 3 else f"q{uid}", score=50) for uid in range(1, 151)]
    quiet = [game(uid, "Lantern" if uid == 151 else f"q{uid}") for uid in range(151, 451)]
    return rising + quiet


def test_keyword_in_three_rising_titles_is_trending() -> None:
    result = analyze_themes(_population())
    themes = {theme.id: theme for theme in result.themes}
    bigram = themes["kw:lantern keeper"]
    assert bigram.is_trending and bigram.kind == "keyword" and bigram.label == "Lantern Keeper"
    assert (bigram.rising_count, bigram.total_count, bigram.total_ccu) == (3, 3, 300)
    assert bigram.lift == pytest.approx((3.5 / 151) / (3.5 / 451))
    assert "kw:lantern" not in themes  # same rising_count as the bigram
    assert "kw:keeper" not in themes
    assert result.by_game[1] == ("kw:lantern keeper",)
    assert 151 not in result.by_game


def test_unigram_survives_when_it_rises_more_than_the_bigram() -> None:
    games = _population()
    games[3] = game(4, "Lantern", score=50)
    ids = [theme.id for theme in analyze_themes(games).themes]
    assert "kw:lantern" in ids and "kw:lantern keeper" in ids


def test_boilerplate_and_loop_words_never_become_themes() -> None:
    games = [game(uid, "[UPDATE] Christmas Tycoons Towers!") for uid in range(1, 6)]
    result = analyze_themes(games)
    assert result.themes == () and result.by_game == {}


def test_ngrams_respect_segments_and_curated_patterns() -> None:
    assert title_ngrams("Lost Temples | Golden Idol") == {
        "lost", "temple", "lost temple", "golden", "idol", "golden idol"
    }
    assert title_ngrams("Lantern of Keeper") == {"lantern", "keeper"}
    assert title_ngrams("Zombie Abilities 2x [99]") == set()


def test_curated_themes_order_and_non_trending_tail() -> None:
    games = [game(1, "Space Pets", ccu=10), game(2, "Zombie", ccu=500)]
    result = analyze_themes(games)
    assert [theme.id for theme in result.themes] == ["zombie", "animals_pets", "space_scifi"]
    assert not any(theme.is_trending for theme in result.themes)
    assert result.themes[2].label == "Space / Sci-Fi"
    assert result.by_game[1] == ("animals_pets", "space_scifi")


def test_fewer_games_than_rising_set_gives_unit_lift() -> None:
    result = analyze_themes([game(uid, "Zombie") for uid in range(1, 4)])
    assert result.themes[0].lift == 1.0 and result.themes[0].is_trending


def test_rising_set_ties_break_on_universe_id() -> None:
    games = [game(uid, "Zombie" if uid > 150 else f"q{uid}") for uid in range(1, 154)]
    assert analyze_themes(games).themes[0].rising_count == 0


def test_theme_count_is_capped_and_by_game_matches() -> None:
    words = [f"zz{a}{b}" for a in "abcde" for b in "abcde"]
    games = [game(i * 3 + n, word) for i, word in enumerate(words) for n in range(3)]
    result = analyze_themes(games)
    assert len(result.themes) == MAX_THEMES
    kept = {theme.id for theme in result.themes}
    assert all(set(ids) <= kept for ids in result.by_game.values())


@pytest.mark.parametrize("title", ["", "🎮🔥", "ゲーム"])
def test_empty_inputs(title: str) -> None:
    assert analyze_themes([]).themes == ()
    assert analyze_themes([game(1, title)]).themes == ()


def test_output_is_independent_of_input_order() -> None:
    games = _population()
    expected = analyze_themes(games)
    assert analyze_themes(games) == expected
    assert analyze_themes(random.Random(3).sample(games, len(games))) == expected
