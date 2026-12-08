# Build: 5
"""models._combat — CombatUnit: shared take_damage."""
from ._imports import *  # noqa: F401,F403
from ._helpers import *  # noqa: F401,F403

class CombatUnit:
    """Shared combat methods for Fighter and Enemy."""

    def take_damage(self, raw_dmg, armor_pen=0.0, dodge_reduction=0.0):
        """Dodge roll, then DEF mitigation. Returns damage dealt (0 = dodged).

        dodge_reduction: percentage points off this unit's dodge chance
                         (attacker's enemy_dodge_reduction perk), floored at 0.
        armor_pen:       fraction of this unit's DEF the hit ignores
                         (attacker's crit_armor_pen, on crits only).
        The dodge roll is drawn either way, so neither changes how much
        randomness a hit consumes.
        """
        dodge = self.dodge_chance
        if dodge_reduction:
            dodge = max(0.0, dodge - dodge_reduction)
        if random.random() < dodge:
            return 0
        defense = self.defense
        if armor_pen:
            # Kept as float: rounding here would bias the mitigation curve.
            defense = defense * (1 - armor_pen)
        reduced = max(1, int(raw_dmg * (1 - defense_mitigation(defense))))
        self.hp = max(0, self.hp - reduced)
        return reduced
