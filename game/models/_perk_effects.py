# Build: 2
"""Registry of perk / class-passive effect types.

Every `effect.type` that data/fighter_classes.json puts on a class
`passive_ability` or a `perk_tree` entry must be declared here, together
with every field its handler reads and the range each field may take. Static
item passives (game/passives, category STATIC) feed the same lookup through
their `effect_type`, so those types are declared here as well.

Why a registry at all: effect types used to be plain strings that only the
data mentioned. Six of them (atk_per_kill, def_per_hit_taken, crit_armor_pen,
status_resist_pct, damage_bonus_on_low_hp, bonus_points) shipped for months
with no reader — the perks were bought and did nothing — and so did fields
like `max_stacks` / `hp_threshold` that no handler looked at.
tests/test_perk_effect_registry.py is the gate that keeps it from happening
again: it requires every data effect and field to be declared here, every
declared type to be read by name somewhere in game/, and every
(type, field) pair to change a battle or level-up outcome.

Pure data on purpose: no project imports, so game.models can re-export it
without touching the import graph.
"""
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping, Tuple

__all__ = ["PerkEffectSpec", "PERK_EFFECTS", "PERK_UPGRADE_SUFFIX"]

# `<type>` + this suffix names an upgrade perk whose value REPLACES the class
# passive's contribution of `<type>` (see get_perk_effects). Allowed only for
# specs declared upgradable.
PERK_UPGRADE_SUFFIX = "_upgrade"

# Fraction-shaped fields (0.05 == 5%). The lower rail is positive on purpose:
# a value of 0 is a perk that does nothing, which is exactly the failure this
# registry exists to catch.
_FRACTION = (0.01, 1.0)
# Flat per-stack bonuses (+N ATK per kill, +N DEF per hit).
_FLAT_PER_STACK = (1, 50)
_STACK_CAP = (1, 100)
_BONUS_POINTS = (1, 5)
# Blood Fury: max bonus up to +200%, threshold below 90% HP. The threshold
# stays < 1.0 so the low-HP ramp (battle/_manager_stats.py) never divides by
# zero; 0.0 is legal (full bonus only at 0 HP).
_LOW_HP_MAX_VALUE = (0.01, 2.0)
_LOW_HP_THRESHOLD = (0.0, 0.9)


@dataclass(frozen=True)
class PerkEffectSpec:
    """Declaration of one effect type.

    fields:     {field name: (low, high)} — every field the handler reads
                (`type` excluded), with its legal range.
    optional:   fields a perk may leave out; the rest are required.
    upgradable: whether `<type>_upgrade` perks may exist for this type.
                An upgrade carries `value` only (it is read through
                get_perk_effects), so only value-only types make sense here.
    class_passive_only: the type may sit only on a class `passive_ability`,
                never in a perk_tree or a static item passive. For effects
                read per class rather than per fighter (bonus_points: stat
                points earned are a function of level and class, so a perk
                or an item carrying it would pay every past level at once
                when taken and leave a debt when removed).
    """
    fields: Mapping[str, Tuple[float, float]]
    optional: frozenset = frozenset()
    upgradable: bool = False
    class_passive_only: bool = False


def _spec(optional=(), upgradable=False, class_passive_only=False, **fields):
    """Value-only fraction spec unless fields are given explicitly."""
    return PerkEffectSpec(
        fields=MappingProxyType(fields or {"value": _FRACTION}),
        optional=frozenset(optional), upgradable=upgradable,
        class_passive_only=class_passive_only)


PERK_EFFECTS = MappingProxyType({
    # Derived stats (game/models/fighterstatsmixin.py).
    "damage_bonus": _spec(),
    "hp_bonus_pct": _spec(),
    "crit_chance_bonus": _spec(),
    "dodge_chance_bonus": _spec(),
    "crit_damage_bonus": _spec(),
    "damage_reduction": _spec(),
    # Injury roll (game/models/_fighter.py).
    "reduce_injury_severity": _spec(),
    # Battle snapshot (game/battle/_manager_stats.py).
    "lifesteal_pct": _spec(),
    "on_kill_heal_pct": _spec(),
    "bonus_gold_pct": _spec(),
    "crit_armor_pen": _spec(),
    "regen_per_turn_pct": _spec(upgradable=True),
    "on_dodge_counter": _spec(upgradable=True),
    "atk_per_kill": _spec(value=_FLAT_PER_STACK),
    "def_per_hit_taken": _spec(value=_FLAT_PER_STACK, max_stacks=_STACK_CAP),
    "status_resist_pct": _spec(optional=("enemy_dodge_reduction",),
                               value=_FRACTION,
                               enemy_dodge_reduction=_FRACTION),
    "damage_bonus_on_low_hp": _spec(max_value=_LOW_HP_MAX_VALUE,
                                    hp_threshold=_LOW_HP_THRESHOLD),
    # Stat points per level (models/_data.class_points_per_level).
    "bonus_points": _spec(class_passive_only=True, value=_BONUS_POINTS),
})
