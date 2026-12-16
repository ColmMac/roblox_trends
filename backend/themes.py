"""Curated and keyword theme extraction from game titles. Pure functions: no I/O."""

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from backend.text import normalize, singularize

RISING_SET_SIZE = 150
MIN_RISING_COUNT = 3
MIN_LIFT = 1.0
MAX_THEMES = 20

_KEYWORD_PREFIX = "kw:"
_SEGMENT_BREAKS = re.compile(r"[\[\]()|\-:!]")
_DIGIT = re.compile(r"\d")

# id -> (label, pattern matched against the normalized title)
_CURATED: dict[str, tuple[str, re.Pattern[str]]] = {
    theme_id: (label, re.compile(pattern))
    for theme_id, label, pattern in (
        ("anime", "Anime",
         r"\b(anime|jujutsu|naruto|shinobi|ninja|one piece|dragon ball|saiyan|demon slayer|bleach|titan|jjk)\b"),
        ("brainrot", "Brainrot", r"\b(brainrots?|skibidi|sigma|tung|67|meme)\b"),
        ("zombie", "Zombie", r"\b(zombies?|undead|infected)\b"),
        ("animals_pets", "Animals / Pets",
         r"\b(pets?|cats?|dogs?|animals?|capybaras?|dragons?|dinos?|dinosaurs?|horses?)\b"),
        ("vehicles", "Vehicles", r"\b(cars?|bikes?|trucks?|trains?|planes?|boats?|drive|driving|racing|moped)\b"),
        ("food_cooking", "Food / Cooking", r"\b(food|restaurant|cook(ing)?|pizza|burger|cafe|bakery|shawarma)\b"),
        ("fishing_ocean", "Fishing / Ocean", r"\b(fish(ing)?|ocean|sea|shark|underwater)\b"),
        ("farming_garden", "Farming / Garden", r"\b(farm(ing)?|garden|plants?|crops?|seeds?)\b"),
        ("superhero_powers", "Superhero / Powers", r"\b(super ?hero(es)?|powers?|superpowers?|abilities|ability)\b"),
        ("military_war", "Military / War", r"\b(war|army|military|soldiers?|tank)\b"),
        ("fantasy_medieval", "Fantasy / Medieval",
         r"\b(swords?|knights?|magic|wizards?|kingdom|medieval|dungeons?|fantasy)\b"),
        ("space_scifi", "Space / Sci-Fi", r"\b(space|planets?|galaxy|aliens?|robots?|mech|ai)\b"),
        ("school", "School", r"\b(school|teacher|classroom|college)\b"),
        ("prison_crime", "Prison / Crime", r"\b(prison|jail|heist|mafia|gang|police|criminal)\b"),
        ("sports", "Sports", r"\b(soccer|football|basketball|volleyball|gym|boxing|skate)\b"),
        ("physics_ragdoll", "Physics / Ragdoll", r"\b(ragdoll|physics|crash|destruction)\b"),
        ("speed", "Speed", r"\bspeed\b"),
        ("fashion_avatar", "Fashion / Avatar", r"\b(fashion|avatars?|outfits?|dress|makeup)\b"),
        ("mining_digging", "Mining / Digging", r"\b(min(e|ing|er)|dig(ging)?|drill|ores?)\b"),
        ("music", "Music", r"\b(music|karaoke|piano|rhythm|dance)\b"),
    )
}

# Includes the fragments `normalize` leaves behind from contractions ("don't" -> "don t").
STOPWORDS: frozenset[str] = frozenset("""
    about above after again against all almost also although always among and another any anyone
    anything are aren around because been before being below between both but can cannot could
    couldn did didn does doesn doing don done down during each either else enough even ever every
    everyone everything few for from further get gets getting got had hadn has hasn have haven
    having her here hers herself him himself his how however into isn its itself just least less
    lets many may maybe might mine more most much must mustn myself neither never nobody none nor
    not nothing now off often once one only onto other others ought our ours ourselves out over
    own per quite rather really same shall shan she should shouldn since some someone something
    still such than that the their theirs them themselves then there these they thing things
    this those though through thus too under unless until upon very was wasn way were weren what
    whatever when whenever where whether which while who whoever whom whose why will with within
    without won would wouldn yes yet you your yours yourself yourselves
""".split())

BOILERPLATE: frozenset[str] = frozenset("""
    update updated updates upd release released beta alpha event events season part version code
    codes like likes favorite favourite follow join group groups discord roblox game games play
    playing player players official free robux premium gamepass vip server servers private hour
    hours day days week weekly daily soon back limited admin abuse huge big best fun friends
    friend make sure thanks thank please support enjoy visit visits experience experiences
    christmas xmas winter holiday halloween fischmas anniversary chapter reward rewards
    exclusive bug bugs fix fixes fixed added add working early access tip tips note warning
    credits created inspired link earn unlock collect upgrade upgrades use using want need
    become world worlds time real realistic try start click win wins let going way project
    ultimate super new
""".split())

# Without these the matrix fills with empty intersections such as Tycoon x "tycoon".
LOOP_WORDS: frozenset[str] = frozenset("""
    simulator sim simulators tycoon tycoons tower defense defence td obby obbies parkour rng
    gacha roll horror scary survival survive surviving survivor survivors escape extraction pvp
    battleground battlegrounds arena fight fighting battle battles duel duels fps shooter
    roleplay rp role hangout incremental clicker idle steal build building grow
""".split())

_EXCLUDED = STOPWORDS | BOILERPLATE | LOOP_WORDS


@dataclass(frozen=True, slots=True)
class ThemeInput:
    universe_id: int
    title: str
    ccu: int
    breakout_score: float


@dataclass(frozen=True, slots=True)
class Theme:
    id: str  # curated key, or 'kw:<ngram>'
    label: str
    kind: Literal["curated", "keyword"]
    rising_count: int
    total_count: int
    total_ccu: int
    lift: float
    trend_score: float
    is_trending: bool


@dataclass(frozen=True, slots=True)
class ThemeAnalysis:
    themes: tuple[Theme, ...]  # sorted, at most MAX_THEMES
    by_game: Mapping[int, tuple[str, ...]]  # only IDs present in `themes`


def _is_usable(word: str) -> bool:
    # The singular is checked too, so a plural such as "towers" cannot slip past "tower".
    return (
        len(word) > 2
        and not _DIGIT.search(word)
        and word not in _EXCLUDED
        and singularize(word) not in _EXCLUDED
    )


def _is_curated(text: str) -> bool:
    return any(pattern.search(text) for _, pattern in _CURATED.values())


def title_ngrams(title: str) -> set[str]:
    """Singularized unigrams and in-segment bigrams that no curated theme already covers."""
    ngrams: set[str] = set()
    for segment in _SEGMENT_BREAKS.split(title or ""):
        words = normalize(segment).split()
        usable = [_is_usable(word) for word in words]
        for size in (1, 2):
            for start in range(len(words) - size + 1):
                if not all(usable[start:start + size]):
                    continue
                raw = words[start:start + size]
                ngram = " ".join(singularize(word) for word in raw)
                # Both forms: "abilities" is curated but its singular "abilitie" is not.
                if not (_is_curated(ngram) or _is_curated(" ".join(raw))):
                    ngrams.add(ngram)
    return ngrams


def _theme_ids(title: str) -> set[str]:
    clean = normalize(title)
    curated = {theme_id for theme_id, (_, pattern) in _CURATED.items() if pattern.search(clean)}
    return curated | {_KEYWORD_PREFIX + ngram for ngram in title_ngrams(title)}


def _build_theme(
    theme_id: str, members: Sequence[ThemeInput], rising: frozenset[int], total_n: int
) -> Theme:
    rising_count = sum(1 for game in members if game.universe_id in rising)
    total_count = len(members)
    lift = ((rising_count + 0.5) / (len(rising) + 1)) / ((total_count + 0.5) / (total_n + 1))
    if theme_id in _CURATED:
        label, kind = _CURATED[theme_id][0], "curated"
    else:
        words = theme_id.removeprefix(_KEYWORD_PREFIX).split()
        label, kind = " ".join(word.capitalize() for word in words), "keyword"
    return Theme(
        id=theme_id,
        label=label,
        kind=kind,
        rising_count=rising_count,
        total_count=total_count,
        total_ccu=sum(game.ccu for game in members),
        lift=lift,
        trend_score=rising_count * math.log2(1 + lift),
        is_trending=rising_count >= MIN_RISING_COUNT and lift >= MIN_LIFT,
    )


def _drop_redundant_unigrams(themes: Sequence[Theme]) -> list[Theme]:
    """Remove a keyword unigram that a kept bigram explains just as well."""
    covered = {
        (_KEYWORD_PREFIX + word, theme.rising_count)
        for theme in themes
        if theme.kind == "keyword" and " " in theme.id
        for word in theme.id.removeprefix(_KEYWORD_PREFIX).split()
    }
    return [theme for theme in themes if (theme.id, theme.rising_count) not in covered]


def analyze_themes(games: Sequence[ThemeInput]) -> ThemeAnalysis:
    ranked = sorted(games, key=lambda game: (-game.breakout_score, game.universe_id))
    rising = frozenset(game.universe_id for game in ranked[:RISING_SET_SIZE])
    game_themes = {game.universe_id: _theme_ids(game.title) for game in ranked}
    members: dict[str, list[ThemeInput]] = {}
    for game in ranked:
        for theme_id in game_themes[game.universe_id]:
            members.setdefault(theme_id, []).append(game)

    candidates = [_build_theme(theme_id, found, rising, len(ranked)) for theme_id, found in members.items()]
    trending = sorted(
        _drop_redundant_unigrams([theme for theme in candidates if theme.is_trending]),
        key=lambda theme: (-theme.trend_score, theme.id),
    )
    others = sorted(
        (theme for theme in candidates if theme.kind == "curated" and not theme.is_trending),
        key=lambda theme: (-theme.total_ccu, theme.id),
    )
    themes = tuple((trending + others)[:MAX_THEMES])

    by_game: dict[int, tuple[str, ...]] = {}
    for universe_id, theme_ids in game_themes.items():
        kept = tuple(theme.id for theme in themes if theme.id in theme_ids)
        if kept:
            by_game[universe_id] = kept
    return ThemeAnalysis(themes=themes, by_game=by_game)
