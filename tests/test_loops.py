import pytest

from backend.loops import LOOP_IDS, LOOP_LABELS, UNCLASSIFIED, classify_loops
from backend.text import normalize, singularize


@pytest.mark.parametrize(
    ("title", "genre_l1", "genre_l2", "expected"),
    [
        ("[🎄] Garden Tower Defense 🌻", "Strategy", "Tower Defense", "tower_defense"),
        ("Insomnia [Horror]", "", "", "asymmetrical_horror"),
        ("Escape Kitty's House! [OBBY]", "Obby & Platformer", "", "obby_parkour"),
        ("🏰 Sword RNG 🎲", "", "", "rng_gacha"),
        ("99 Nights in the Forest", "Survival", "", "survival_extraction"),
        ("Ultimate Battlegrounds", "Action", "Battlegrounds & Fighting", "pvp_arena"),
        ("Museum Tycoon🏛️", "Simulation", "Tycoon", "tycoon"),
        ("Gym Star Simulator 💪", "Simulation", "Incremental Simulator", "incremental_simulator"),
        ("Metro Life 🎄 City RP", "Roleplay & Avatar Sim", "Life", "social_hangout"),
        ("Turbo Soccer ⚽ [Season 1]", "Sports & Racing", "Sports", UNCLASSIFIED),
        ("(7 DAYS LEFT🔥) Project Wheelie", "Simulation", "Vehicle Sim", UNCLASSIFIED),
    ],
)
def test_primary_loop(title: str, genre_l1: str, genre_l2: str, expected: str) -> None:
    assert classify_loops(title, "", genre_l1, genre_l2).primary == expected


def test_multiple_tags_tie_break_by_loop_order() -> None:
    result = classify_loops("Sword RNG Simulator", "", "", "")
    assert result.tags == ("rng_gacha", "incremental_simulator")
    assert result.primary == "rng_gacha"


def test_higher_score_sorts_first() -> None:
    result = classify_loops("Sword RNG Simulator", "Rebirth for multipliers", "", "")
    assert result.tags == ("incremental_simulator", "rng_gacha")


def test_score_caps_and_genre_precedence() -> None:
    result = classify_loops(
        "Scary Horror Killer", "horror scary survivor jumpscare 1v4", "Shooter", "Tycoon"
    )
    assert result.scores["asymmetrical_horror"] == 3 * 2 + 3
    assert result.scores["tycoon"] == 3
    assert result.scores["pvp_arena"] == 0  # genre_l2 mapped, so genre_l1 is ignored


def test_description_alone_needs_three_patterns() -> None:
    assert classify_loops("Lobby", "obby parkour", "", "").primary == UNCLASSIFIED
    assert classify_loops("Lobby", "obby parkour checkpoints", "", "").primary == "obby_parkour"


def test_description_is_truncated_after_1500_characters() -> None:
    words = "obby parkour checkpoints"
    assert classify_loops("Lobby", "a " * 800 + words, "", "").primary == UNCLASSIFIED


@pytest.mark.parametrize("title", ["", "🎮🔥✨", "ゲーム 世界"])
def test_unreadable_title_is_unclassified_unless_genre_maps(title: str) -> None:
    assert normalize(title) == ""
    assert classify_loops(title, "", "", "").primary == UNCLASSIFIED
    assert classify_loops(title, "", "", "Tycoon").primary == "tycoon"


def test_null_description_and_stylised_letters() -> None:
    assert classify_loops("𝗧𝘆𝗰𝗼𝗼𝗻", None, "", "").primary == "tycoon"  # type: ignore[arg-type]


def test_labels_cover_every_loop() -> None:
    assert list(LOOP_LABELS) == [*LOOP_IDS, UNCLASSIFIED]
    assert set(classify_loops("", "", "", "").scores) == set(LOOP_IDS)


def test_normalize_rules() -> None:
    assert normalize("Kitty’s [+1] see https://x.io/a?b=1 DON'T!") == "kittys +1 see don t"
    assert normalize(None) == ""


@pytest.mark.parametrize(
    ("word", "expected"),
    [("swords", "sword"), ("gas", "gas"), ("boss", "boss"), ("bonus", "bonus"), ("axis", "axis")],
)
def test_singularize(word: str, expected: str) -> None:
    assert singularize(word) == expected
