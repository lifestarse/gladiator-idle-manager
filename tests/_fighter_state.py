# Build: 1
"""Test helpers that put a Fighter into a given state.

Primary stats, unused_points and perk_points are computed from the fighter's
facts (class, level, stat_alloc, unlocked_perks) and the balance data, so a
test cannot assign them. These helpers arrange the facts — or, for a point
budget no level produces, the balance constant — instead of adding setters
to production code.
"""
import game.models.fighterstatsmixin as _stats_mod
from game.constants import FIGHTER_PRIMARY_STATS, PERK_POINT_EVERY_N_LEVELS


def set_primary(fighter, **values):
    """Make strength/agility/vitality read exactly the given values by
    writing the allocation behind them (outside the points budget)."""
    for stat, value in values.items():
        assert stat in FIGHTER_PRIMARY_STATS, stat
        base = getattr(fighter, stat) - fighter.stat_alloc[stat]
        fighter.stat_alloc[stat] = value - base
    return fighter


def add_primary(fighter, **deltas):
    """Raise primary stats by the given amounts (outside the points budget)."""
    for stat, delta in deltas.items():
        fighter.stat_alloc[stat] += delta
    return fighter


def set_starting_points(monkeypatch, points):
    """A level-1 fighter with nothing allocated has exactly `points` unused
    stat points for the rest of the test (patches FIGHTER_STARTING_POINTS
    where the formula reads it)."""
    monkeypatch.setattr(_stats_mod, "FIGHTER_STARTING_POINTS", points)


def set_perk_points(fighter, points):
    """Give a fighter with no perks exactly `points` perk points by setting
    the level that earns them."""
    assert not fighter.unlocked_perks
    fighter.level = max(1, points * PERK_POINT_EVERY_N_LEVELS)
    return fighter
