"""Deterministic gameplay-loop classifier. Pure functions: no I/O."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal, get_args

from backend.text import normalize

LoopId = Literal[
    "tower_defense",
    "asymmetrical_horror",
    "obby_parkour",
    "rng_gacha",
    "survival_extraction",
    "pvp_arena",
    "tycoon",
    "incremental_simulator",
    "social_hangout",
]
LOOP_IDS: tuple[str, ...] = get_args(LoopId)  # fixed order, also the tie-break
UNCLASSIFIED = "unclassified"
LOOP_LABELS: dict[str, str] = {
    "tower_defense": "Tower Defense",
    "asymmetrical_horror": "Asymmetrical Horror",
    "obby_parkour": "Obby / Parkour",
    "rng_gacha": "RNG / Gacha",
    "survival_extraction": "Survival / Extraction",
    "pvp_arena": "PvP Arena",
    "tycoon": "Tycoon",
    "incremental_simulator": "Incremental / Simulator",
    "social_hangout": "Social / Hangout",
    UNCLASSIFIED: "Unclassified",
}

DESCRIPTION_LIMIT = 1_500
TAG_THRESHOLD = 3
_TITLE_WEIGHT, _TITLE_CAP = 3, 2
_DESCRIPTION_CAP = 3
_GENRE_BONUS = 3


def _compile(*patterns: str) -> tuple[re.Pattern[str], ...]:
    return tuple(re.compile(pattern) for pattern in patterns)


_TITLE_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "tower_defense": _compile(r"tower defen[cs]e", r"\btd\b", r"\bdefen[cs]e\b"),
    "asymmetrical_horror": _compile(
        r"\bhorror\b", r"\bscary\b", r"\bkiller\b", r"\bmurder(er)?\b", r"\bforsaken\b",
        r"\bnightmare\b", r"\bhaunted\b", r"\bbackrooms\b",
    ),
    "obby_parkour": _compile(
        r"\bobby\b", r"\bparkour\b", r"\btower of\b", r"\bdifficulty chart\b", r"\bonly up\b",
        r"\bclimb(ing)?\b",
    ),
    "rng_gacha": _compile(
        r"\brng\b", r"\bgacha\b", r"\broll(ing)?\b", r"\bspin\b", r"\bluck(y)?\b",
        r"\bunbox(ing)?\b", r"\bcase opening\b",
    ),
    "survival_extraction": _compile(
        r"\bsurviv(e|al|or|ing)\b", r"\bextract(ion)?\b", r"\b\d+ (nights|days) (in|at|on|with)\b",
        r"\bapocalypse\b", r"\boutbreak\b", r"\bescape\b", r"\bdead rails\b",
    ),
    "pvp_arena": _compile(
        r"\bpvp\b", r"\bbattlegrounds?\b", r"\barena\b", r"\bduels?\b", r"\brivals\b",
        r"\bfight(ing)?\b", r"\b1v1\b", r"\bfps\b", r"\bshooter\b", r"\bgun(s|fight)?\b",
        r"\bwars?\b", r"\bcombat\b",
    ),
    "tycoon": _compile(
        r"\btycoon\b",
        r"\b(my|your|own a|run a) \w+ (shop|store|restaurant|hotel|mall|farm|factory|business|empire)\b",
        r"\bfactory\b", r"\bempire\b",
    ),
    "incremental_simulator": _compile(
        r"\bsimulator\b", r"\bincremental\b", r"\bsim\b", r"\bclicker\b", r"\bidle\b",
        r"\bevery (second|click|step)\b", r"\+ ?1\b", r"\bgrow an?\b", r"\btraining\b",
        r"\bfish(ing)?\b", r"\bmin(e|ing)\b", r"\bsteal an?\b",
    ),
    "social_hangout": _compile(
        r"\bhang ?out\b", r"\brp\b", r"\brole ?play\b", r"\bvibe\b", r"\bvoice\b",
        r"\b(vc|mic up)\b", r"\bchill\b", r"\bdress\b", r"\bavatar\b", r"\boutfits?\b",
        r"\bcafe\b", r"\bclub\b",
    ),
}

_DESCRIPTION_PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    "tower_defense": _compile(
        r"tower defen[cs]e",
        r"(place|summon|upgrade|deploy) (your )?(towers?|units?|troops?)",
        r"waves? of (enemies|zombies|monsters)",
    ),
    "asymmetrical_horror": _compile(
        r"\bhorror\b", r"\bscary\b", r"\b(killer|murderer|monster) (and|vs|versus|hunts?|chases?)\b",
        r"\b(survivors?|innocents?|sheriff)\b", r"\b1 ?v(s)? ?(4|5|8|all)\b", r"\bjumpscares?\b",
    ),
    "obby_parkour": _compile(
        r"\bobby\b", r"\bparkour\b", r"\bobstacle courses?\b", r"\bcheckpoints?\b",
        r"\bwall ?(hop|jump)",
    ),
    "rng_gacha": _compile(
        r"\brng\b", r"\bgacha\b", r"\broll for\b", r"\b(auras?|rare|rarest|rarity|rarities)\b",
        r"\b(1 in|one in) \d", r"\bluck (boost|potion|multiplier)", r"\bsummon(ing)?\b", r"\bodds\b",
    ),
    "survival_extraction": _compile(
        r"\bsurviv(e|al|ing)\b", r"\bextract(ion)?\b", r"\b(craft|scavenge|loot)\b",
        r"\b(hunger|campfire|base building)\b", r"\bescape\b",
    ),
    "pvp_arena": _compile(
        r"\bpvp\b", r"\bbattlegrounds?\b", r"\barena\b", r"\bduels?\b", r"\b(fps|shooter)\b",
        r"\b1v1\b", r"\bfight (other )?players\b", r"\b(kills|killstreak|combos?|movesets?)\b",
    ),
    "tycoon": _compile(
        r"\btycoon\b",
        r"\bdroppers?\b",
        r"\b(build|run|manage|expand) (your )?(own )?(\w+ )?"
        r"(base|factory|business|restaurant|shop|store|empire|hotel|park)\b",
        r"\b(customers|employees|workers)\b",
    ),
    "incremental_simulator": _compile(
        r"\bsimulator\b", r"\bincremental\b", r"\brebirths?\b", r"\bprestige\b", r"\bmultipliers?\b",
        r"\b(unlock|discover) new (areas|worlds|zones|islands)\b", r"\b(hatch|eggs?)\b",
        r"\bupgrades?\b", r"\bautoclick\b", r"\b(sell|collect) (your |the )?\w+ (to|for)\b",
    ),
    "social_hangout": _compile(
        r"\bhang ?out\b", r"\brole ?play(ing)?\b", r"\b(make|meet) (new )?friends\b",
        r"\b(voice chat|vc)\b", r"\b(adopt|family|neighborhood)\b",
        r"\b(dress up|outfits?|avatars?)\b",
    ),
}

_GENRE_L2: dict[str, str] = {
    "tycoon": "tycoon",
    "incremental simulator": "incremental_simulator",
    "idle": "incremental_simulator",
    "tower defense": "tower_defense",
    "battlegrounds & fighting": "pvp_arena",
    "deathmatch shooter": "pvp_arena",
    "battle royale": "pvp_arena",
    "1 vs all": "asymmetrical_horror",
    "escape": "survival_extraction",
    "open world & survival rpg": "survival_extraction",
    "classic obby": "obby_parkour",
    "tower obby": "obby_parkour",
    "runner": "obby_parkour",
    "dress up": "social_hangout",
}

_GENRE_L1: dict[str, str] = {
    "survival": "survival_extraction",
    "shooter": "pvp_arena",
    "obby & platformer": "obby_parkour",
    "social": "social_hangout",
    "roleplay & avatar sim": "social_hangout",
}


@dataclass(frozen=True, slots=True)
class LoopResult:
    primary: str  # a LoopId, or "unclassified"
    tags: tuple[str, ...]  # every loop scoring >= 3, best first
    scores: Mapping[str, int]


def _matches(patterns: tuple[re.Pattern[str], ...], text: str) -> int:
    return sum(1 for pattern in patterns if pattern.search(text))


def classify_loops(title: str, description: str, genre_l1: str, genre_l2: str) -> LoopResult:
    clean_title = normalize(title)
    clean_description = normalize(description)[:DESCRIPTION_LIMIT]
    # The more specific genre_l2 wins; genre_l1 applies only when genre_l2 maps to nothing.
    genre_loop = _GENRE_L2.get((genre_l2 or "").lower()) or _GENRE_L1.get((genre_l1 or "").lower())
    scores = {
        loop: _TITLE_WEIGHT * min(_TITLE_CAP, _matches(_TITLE_PATTERNS[loop], clean_title))
        + min(_DESCRIPTION_CAP, _matches(_DESCRIPTION_PATTERNS[loop], clean_description))
        + (_GENRE_BONUS if loop == genre_loop else 0)
        for loop in LOOP_IDS
    }
    # sorted() is stable, so equal scores keep the LOOP_IDS order.
    tags = tuple(
        sorted((loop for loop in LOOP_IDS if scores[loop] >= TAG_THRESHOLD), key=lambda loop: -scores[loop])
    )
    return LoopResult(primary=tags[0] if tags else UNCLASSIFIED, tags=tags, scores=scores)
