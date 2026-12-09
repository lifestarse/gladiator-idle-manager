# Build: 9
"""Fighter _FighterStatsMixin — derived atk/def/hp/crit/dodge from raw stats."""
from ._imports import *  # noqa: F401,F403
from ._helpers import *  # noqa: F401,F403
from ._scaling import DifficultyScaler
from ._combat import CombatUnit
from ._data import (FIGHTER_NAMES, FIGHTER_CLASSES, fighter_class_data,
                    class_points_per_level)


class _FighterStatsMixin:
    # Class modifiers are read live from the class definition rather than
    # copied onto the fighter: a copy (formerly written into every save) froze
    # them, so a rebalance of fighter_classes.json never reached existing
    # fighters while the class screen already showed the new numbers.
    @property
    def crit_bonus(self):
        return fighter_class_data(self.fighter_class)["crit_bonus"]

    @property
    def dodge_bonus(self):
        return fighter_class_data(self.fighter_class)["dodge_bonus"]

    @property
    def hp_mult(self):
        return fighter_class_data(self.fighter_class)["hp_mult"]

    @property
    def points_per_level(self):
        # Class base plus the class passive's bonus_points (mercenary
        # Versatile: 3 + 1), read live like the modifiers above.
        return class_points_per_level(self.fighter_class)

    # Primary stats and free stat points are functions of the stored facts
    # (fighter_class, level, stat_alloc) and the CURRENT balance data — never
    # stored, never read from a save. A rebalance of a class base or of
    # points-per-level therefore reaches every existing fighter on its own,
    # and no build can hand the same points out twice: the total budget
    #   sum(primary) + unused_points == sum(class bases) + stat_points_earned
    # holds by construction.
    def _primary_stat(self, stat):
        base = fighter_class_data(self.fighter_class)[FIGHTER_PRIMARY_STATS[stat]]
        return base + self.stat_alloc[stat]

    @property
    def strength(self):
        return self._primary_stat("strength")

    @property
    def agility(self):
        return self._primary_stat("agility")

    @property
    def vitality(self):
        return self._primary_stat("vitality")

    @property
    def stat_points_earned(self):
        """Stat points this fighter has earned so far at the current balance."""
        return (FIGHTER_STARTING_POINTS
                + (self.level - 1) * self.points_per_level)

    @property
    def unused_points(self):
        """Earned minus allocated. Negative after a nerf of points-per-level
        under an already-invested fighter: a debt — nothing can be spent,
        nothing is taken back, and later levels pay it off."""
        return self.stat_points_earned - sum(self.stat_alloc.values())

    @property
    def total_strength(self):
        return self.strength + self.equip_str

    @property
    def total_agility(self):
        return self.agility + self.equip_agi

    @property
    def total_vitality(self):
        return self.vitality + self.equip_vit

    def stat_pool(self, stat_names):
        """Sum total_<stat> for each stat in the tuple (uses total_* properties).

        Public: the forge upgrade screen shows the same pools it explains.
        """
        getters = {
            "str": lambda: self.total_strength,
            "agi": lambda: self.total_agility,
            "vit": lambda: self.total_vitality,
        }
        return sum(getters[s]() for s in stat_names)

    def _slot_upgrade_bonus(self, slot_id, target):
        """Generic per-target upgrade bonus driven by SLOTS registry.

        Formula: pool(slot, target) * lvl * 20% * mult(slot, target) / split_divisor.
        """
        item = self.equipment.get(slot_id)
        if not item:
            return 0
        return self.slot_upgrade_bonus_at(slot_id, target, item.get("upgrade_level", 0))

    def slot_upgrade_bonus_at(self, slot_id, target, level):
        """Upgrade bonus a +`level` item in `slot_id` gives this fighter on `target`.

        The one copy of the formula — _slot_upgrade_bonus applies it to the
        equipped item, the forge upgrade screen to the current and next level.
        """
        slot = SLOTS.get(slot_id)
        if slot is None or level <= 0:
            return 0
        pool_val = self.stat_pool(slot.pool_for(target))
        raw = pool_val * level * UPGRADE_BONUS_PER_LEVEL / 100 * slot.mult_for(target)
        return int(raw) // slot.split_divisor

    @property
    def weapon_upgrade_atk(self):
        return self._slot_upgrade_bonus("weapon", "atk")

    @property
    def armor_upgrade_def(self):
        return self._slot_upgrade_bonus("armor", "def")

    @property
    def accessory_upgrade_hp(self):
        return self._slot_upgrade_bonus("accessory", "hp")

    @property
    def relic_upgrade_atk(self):
        return self._slot_upgrade_bonus("relic", "atk")

    @property
    def relic_upgrade_def(self):
        return self._slot_upgrade_bonus("relic", "def")

    @property
    def relic_upgrade_hp(self):
        return self._slot_upgrade_bonus("relic", "hp")

    @property
    def attack(self):
        base = (self.total_strength * FIGHTER_ATK_PER_STR + self.base_attack
                + (self.level - 1) * FIGHTER_ATK_PER_LEVEL
                + self.weapon_upgrade_atk + self.relic_upgrade_atk)
        result = int(base * (1 + self.get_perk_effects("damage_bonus")))
        penalty = self._injury_stat_penalty("attack", "strength")
        return max(1, round(result * (1 - penalty) * self.fatigue_mult))

    @property
    def defense(self):
        base = self.total_vitality + self.base_defense + self.armor_upgrade_def + self.relic_upgrade_def
        penalty = self._injury_stat_penalty("defense")
        return max(0, round(base * (1 - penalty) * self.fatigue_mult))

    @property
    def max_hp(self):
        base = (FIGHTER_BASE_HP + self.total_vitality * FIGHTER_HP_PER_VIT
                + self.base_hp + (self.level - 1) * FIGHTER_HP_PER_LEVEL
                + self.accessory_upgrade_hp + self.relic_upgrade_hp)
        result = int(base * self.hp_mult * (1 + self.get_perk_effects("hp_bonus_pct")))
        penalty = self._injury_stat_penalty("max_hp", "vitality")
        return max(1, round(result * (1 - penalty) * self.fatigue_mult))

    @property
    def effective_agility(self):
        """Total AGI including perk bonuses (crit/dodge perks add AGI)."""
        perk_bonus = (self.get_perk_effects("crit_chance_bonus")
                      + self.get_perk_effects("dodge_chance_bonus"))
        # Convert % bonuses to AGI points (e.g. 0.05 = +5 AGI)
        return self.total_agility + int(perk_bonus * 100)

    @property
    def crit_chance(self):
        agi = self.effective_agility
        raw = agi / (agi + CRIT_K) + self.crit_bonus
        penalty = self._injury_stat_penalty("crit_chance")
        return min(FIGHTER_CRIT_CAP, max(0.0, raw * (1 - penalty) * self.fatigue_mult))

    @property
    def crit_mult(self):
        return CRIT_MULT_BASE + self.effective_agility * CRIT_MULT_PER_AGI + self.get_perk_effects("crit_damage_bonus")

    @property
    def dodge_chance(self):
        raw = self.effective_agility * DODGE_AGI_FACTOR + self.dodge_bonus
        base = 1.0 - 1.0 / (1.0 + raw * DODGE_DIMINISH_FACTOR)
        penalty = self._injury_stat_penalty("dodge_chance", "agility")
        return min(FIGHTER_DODGE_CAP, max(0.0, base * (1 - penalty) * self.fatigue_mult))

    @property
    def damage_reduction(self):
        return self.get_perk_effects("damage_reduction")

    @property
    def death_chance(self):
        from game.constants import SEVERITY_DEATH_CHANCE
        total = DEATH_CHANCE_BASE
        for inj in self.injuries:
            data = self._get_injury_data(inj["id"])
            severity = data.get("severity", "minor")
            total += SEVERITY_DEATH_CHANCE.get(severity, 0.06)
        return min(DEATH_CHANCE_CAP, total)
