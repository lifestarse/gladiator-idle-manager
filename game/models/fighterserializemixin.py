# Build: 10
"""Fighter _FighterSerializeMixin — to_dict / from_dict save round-trip."""
from ._imports import *  # noqa: F401,F403
from ._helpers import *  # noqa: F401,F403
from ._scaling import DifficultyScaler
from ._combat import CombatUnit
from ._data import (FIGHTER_NAMES, FIGHTER_CLASSES, DEFAULT_FIGHTER_CLASS,
                    fighter_class_data)


def _is_stat_alloc(value):
    """True for a well-formed stat_alloc: a dict with a non-negative int
    (bool excluded) for every primary stat."""
    return isinstance(value, dict) and all(
        type(value.get(stat)) is int and value[stat] >= 0
        for stat in FIGHTER_PRIMARY_STATS)


def _stat_alloc_from_save(data, fighter_class):
    """The fighter's allocated stat points, from a save dict.

    A valid `stat_alloc` key means this build family wrote the save last and
    is authoritative. Without it the save was written by a build from before
    the key (those rebuild the fighter dict from a fixed key list, dropping
    it): the fact is derived from the legacy primary stats as
    max(0, legacy - current class base). Decided by the key's presence, not
    by schema_version, so it holds on every round trip through an old build.
    A missing or non-numeric legacy stat means nothing was allocated.
    """
    saved = data.get("stat_alloc")
    if _is_stat_alloc(saved):
        return {stat: saved[stat] for stat in FIGHTER_PRIMARY_STATS}
    cls_data = fighter_class_data(fighter_class)
    alloc = {}
    for stat, base_key in FIGHTER_PRIMARY_STATS.items():
        try:
            alloc[stat] = max(0, int(data.get(stat)) - cls_data[base_key])
        except (TypeError, ValueError, OverflowError):
            alloc[stat] = 0
    return alloc


def _saved_number(value, default):
    """A numeric field from the save, or `default` when it is corrupt.

    Saves are hand-editable and older builds never validated these fields,
    so null, a non-numeric string or NaN/inf must not abort the whole load
    (the master build loaded such saves). A numeric string ("10") is kept.
    """
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        return value if math.isfinite(value) else default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return int(number) if number.is_integer() else number


def _clamped(value, low, high):
    return max(low, min(high, value))


class _FighterSerializeMixin:
    def to_dict(self):
        return {
            "name": self.name,
            "fighter_class": self.fighter_class,
            "level": self.level,
            # The stored fact behind the primary stats and unused_points.
            "stat_alloc": dict(self.stat_alloc),
            # Legacy keys, written for builds from before stat_alloc (they
            # read these as stored state) and never read back by from_dict:
            # primary stats as base + alloc, free points with their sign
            # (0 instead of a debt would let an old build spend on credit),
            # and the effective points_per_level, which an old build prefers
            # over its own class data when it levels a fighter up.
            # crit_bonus/dodge_bonus/hp_mult are not written: without the
            # key an old build falls back to its own class data.
            "strength": int(self.strength),
            "agility": int(self.agility),
            "vitality": int(self.vitality),
            "unused_points": int(self.unused_points),
            "perk_points": int(self.perk_points),
            "points_per_level": int(self.points_per_level),
            "base_attack": self.base_attack,
            "base_defense": self.base_defense,
            "base_hp": self.base_hp,
            "hp": self.hp,
            "alive": self.alive,
            "injuries": [inj.copy() for inj in self.injuries],
            "kills": self.kills,
            # Copies, not references: save_async JSON-dumps this snapshot on
            # a worker thread — a shared list/dict mutated by the main
            # thread mid-dump (equip, perk unlock) kills the save with
            # "changed size during iteration".
            "unlocked_perks": list(self.unlocked_perks),
            "equipment": {k: (dict(v) if isinstance(v, dict) else v)
                          for k, v in self.equipment.items()},
            "on_expedition": self.on_expedition,
            "expedition_id": self.expedition_id,
            "expedition_end": self.expedition_end,
            "is_active": self.is_active,
            "stamina": self.stamina,
            "fatigue": self.fatigue,
            "auto_distribute_enabled": self.auto_distribute_enabled,
        }

    @classmethod
    def from_dict(cls, data):
        g = cls.__new__(cls)
        g.name = data.get("name", "Unknown")
        g.fighter_class = data.get("fighter_class", DEFAULT_FIGHTER_CLASS)
        try:
            g.level = max(1, int(data.get("level", 1)))
        except (TypeError, ValueError, OverflowError):
            g.level = 1
        # strength/agility/vitality, unused_points, perk_points and the
        # class modifiers are computed (see the mixins); their saved copies
        # are legacy output for older builds and are not read — except the
        # primary stats of a save without stat_alloc, which carry the fact.
        g.stat_alloc = _stat_alloc_from_save(data, g.fighter_class)
        g.base_attack = data.get("base_attack", 0)
        g.base_defense = data.get("base_defense", 0)
        g.base_hp = data.get("base_hp", 0)
        g.alive = data.get("alive", True)
        g.injuries = data.get("injuries", [])
        # Migration: ensure each injury dict carries auto-heal progress counter.
        for inj in g.injuries:
            inj.setdefault("heal_progress", 0)
        g.kills = data.get("kills", 0)
        g.unlocked_perks = data.get("unlocked_perks", [])
        equip = data.get("equipment", {"weapon": None, "armor": None, "accessory": None, "relic": None})
        # Back-compat: old saves didn't have a 'relic' slot.
        if "relic" not in equip:
            equip["relic"] = None
        g.equipment = equip
        g.on_expedition = data.get("on_expedition", False)
        g.expedition_id = data.get("expedition_id")
        g.expedition_end = data.get("expedition_end", 0.0)
        g.is_active = data.get("is_active", True)
        # Stored state with balance-defined bounds: kept, only clamped.
        g.stamina = _clamped(_saved_number(data.get("stamina"), STAMINA_MAX),
                             0, STAMINA_MAX)
        g.fatigue = _clamped(_saved_number(data.get("fatigue"), 0),
                             0, FATIGUE_MAX)
        g.auto_distribute_enabled = data.get("auto_distribute_enabled", False)
        # Last: max_hp reads most of the above. No (or a corrupt) hp means
        # full health. The upper bound is applied by the engine
        # (Fighter.cap_hp) once the equipment has been refreshed from its
        # templates.
        g.hp = _saved_number(data.get("hp"), None)
        if g.hp is None:
            g.hp = g.max_hp
        return g
