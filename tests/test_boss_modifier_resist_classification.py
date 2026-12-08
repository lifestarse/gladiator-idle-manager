# Build: 1
"""Every implemented boss modifier must be classified as either resisted by
status_resist_pct (it harms a fighter) or acting on the boss itself.

The resistance perks promise to resist N% of boss effects. A new harmful
modifier added to IMPLEMENTED_MODIFIERS without a resist branch would make
those perks silently partial — this gate fails until someone classifies it.
"""
from game.battle import IMPLEMENTED_MODIFIERS

# Harm a fighter and scale with (1 - resist) in game/battle/_boss_modifiers.py
# and the enemy-attack phase.
RESISTED = frozenset({"thorns", "enrage", "berserk"})
# Act on the boss only — nothing for a fighter to resist.
BOSS_SELF = frozenset({"regeneration", "shield"})


def test_classes_are_disjoint():
    assert not (RESISTED & BOSS_SELF)


def test_every_implemented_modifier_is_classified():
    unclassified = set(IMPLEMENTED_MODIFIERS) - (RESISTED | BOSS_SELF)
    assert not unclassified, (
        f"classify {sorted(unclassified)}: add a status_resist_pct branch and "
        f"put it in RESISTED, or put it in BOSS_SELF if it only affects the boss")


def test_no_stale_classification():
    stale = (RESISTED | BOSS_SELF) - set(IMPLEMENTED_MODIFIERS)
    assert not stale, f"no longer implemented: {sorted(stale)}"
