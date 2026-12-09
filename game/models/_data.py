# Build: 4
"""models._data — module-level game-data collections, filled by _wire_data.

These start EMPTY on purpose: they are placeholders, not a fallback.
GameEngine._wire_data() fills them in place from data_loader (see the
in-place contract in CLAUDE.md). A collection that is still empty when a
Fighter is built means the bundled JSON failed to load — the accessors below
turn that into one explicit error instead of a bare KeyError/IndexError deep
inside Fighter construction.
"""
from ._imports import *  # noqa: F401,F403
from ._helpers import *  # noqa: F401,F403

FIGHTER_NAMES = []


FIGHTER_CLASSES = {}


FORGE_WEAPONS = []


FORGE_ARMOR = []


FORGE_ACCESSORIES = []


ALL_FORGE_ITEMS = []


EXPEDITIONS = []


RELICS = {}


SHARD_TIERS = {}


# Class used for an unknown class id (a save from a build with a class this
# one lacks) and as the default for a new hire.
DEFAULT_FIGHTER_CLASS = "mercenary"


class MissingGameDataError(RuntimeError):
    """Bundled game data required to build a fighter is not loaded."""


def fighter_class_data(fighter_class):
    """Class definition for `fighter_class`, falling back to the default class.

    Raises MissingGameDataError when fighter_classes.json never loaded —
    there is no class to fall back to, and every Fighter needs one.
    """
    cls_data = (FIGHTER_CLASSES.get(fighter_class)
                or FIGHTER_CLASSES.get(DEFAULT_FIGHTER_CLASS))
    if cls_data is None:
        raise MissingGameDataError(
            "fighter_classes.json is not loaded (no "
            f"{DEFAULT_FIGHTER_CLASS!r} class): the data files are missing or "
            "corrupt in this install")
    return cls_data


def class_passive_effect(fighter_class):
    """Effect dict of the class passive ability, or {}.

    No default-class fallback on purpose: an unknown class id borrows the
    default class's numbers, not its passive.
    """
    passive = FIGHTER_CLASSES.get(fighter_class, {}).get("passive_ability")
    return passive.get("effect", {}) if passive else {}


def class_points_per_level(fighter_class):
    """Stat points a fighter of this class earns per level: the class base
    plus the class passive's bonus_points (mercenary Versatile: 3 + 1).

    The one definition of the effective value — Fighter.points_per_level,
    the class screen and the save's legacy key all go through it.
    """
    points = fighter_class_data(fighter_class)["points_per_level"]
    effect = class_passive_effect(fighter_class)
    if effect.get("type") == "bonus_points":
        points += effect.get("value", 0)
    return int(points)


def random_fighter_name():
    """A random name from fighter_names.json (MissingGameDataError if empty)."""
    if not FIGHTER_NAMES:
        raise MissingGameDataError(
            "fighter_names.json is not loaded: the data files are missing or "
            "corrupt in this install")
    return random.choice(FIGHTER_NAMES)
