# Build: 4
"""GameEngine _HealingMixin — extracted from monolithic engine.py."""
from game.engine._shared import *  # noqa: F401,F403
from game.engine._shared import _m, _log, _ach_module


class _HealingMixin:
    # HP price curve — the ONE place it is defined. hp → gold and its
    # inverse gold → hp; every heal quote and charge goes through these.

    def _hp_heal_tier_mult(self):
        return HP_HEAL_TIER_MULT ** (self.arena_tier - 1)

    def _gold_for_hp(self, hp):
        """Gold that restores `hp` HP at the current tier (rounded up)."""
        if hp <= 0:
            return 0
        return math.ceil(hp / HP_HEAL_DIVISOR * self._hp_heal_tier_mult())

    def _hp_for_gold(self, gold):
        """Whole HP that `gold` pays for at the current tier (rounded down)."""
        if gold <= 0:
            return 0
        return int(gold * HP_HEAL_DIVISOR / self._hp_heal_tier_mult())

    def get_hp_heal_cost(self, fighters=None):
        """Total cost to heal HP of all fighters, scaling with arena tier."""
        if fighters is None:
            fighters = [f for f in self.fighters if f.available]
        total_missing = sum(max(0, f.max_hp - f.hp) for f in fighters if f.alive and f.hp > 0)
        return self._gold_for_hp(total_missing)

    def get_single_heal_cost(self, fighter):
        """Gold cost to fully heal one fighter's HP, scaling with arena tier.

        Takes the Fighter object rather than a roster index so callers can
        pass a combatant straight out of battle_mgr.state.player_fighters.
        Returns 0 when the fighter needs no healing (full HP, dead, or
        downed at 0 HP — those need a revive, not a heal).
        """
        return self.get_hp_heal_cost([fighter])

    def heal_one_hp(self, fighter):
        """Heal one fighter's HP; when gold does not cover the full cost,
        heal as much as it pays for.

        Returns (healed_count, gold_spent) — the same shape as heal_all_hp,
        so both healing entry points report results identically.
        """
        return self.heal_all_hp([fighter])

    def heal_all_hp(self, fighters=None):
        """Heal all fighters to full HP. If gold falls short, heal as much HP
        as it pays for and charge only that — never gold that bought no HP.
        Returns (healed_count, gold_spent); (0, 0) when nothing was healed."""
        if fighters is None:
            fighters = [f for f in self.fighters if f.available]
        damaged = [f for f in fighters if f.alive and f.hp > 0 and f.hp < f.max_hp]
        if not damaged:
            return 0, 0
        total_missing = sum(f.max_hp - f.hp for f in damaged)
        full_cost = self._gold_for_hp(total_missing)
        if self.gold >= full_cost:
            self.gold -= full_cost
            for f in damaged:
                f.hp = f.max_hp
            self.save()
            return len(damaged), full_cost
        # Partial heal: as much HP as the gold pays for.
        available_hp = self._hp_for_gold(self.gold)
        if available_hp <= 0:
            return 0, 0
        healed = 0
        restored_hp = 0
        # Heal most damaged first
        damaged.sort(key=lambda f: f.max_hp - f.hp, reverse=True)
        for f in damaged:
            if available_hp <= 0:
                break
            missing = f.max_hp - f.hp
            heal_amount = min(missing, available_hp)
            f.hp += heal_amount
            available_hp -= heal_amount
            restored_hp += heal_amount
            healed += 1
        # Round-up of the restored HP's price can exceed fractional gold.
        spent = min(self._gold_for_hp(restored_hp), self.gold)
        self.gold -= spent
        self.save()
        return healed, spent

    def heal_fighter_injury(self, fighter_idx, injury_idx=None):
        """Heal one injury from fighter. Heals cheapest non-permanent by default."""
        if 0 <= fighter_idx < len(self.fighters):
            f = self.fighters[fighter_idx]
            if not f.alive:
                return Result(False, t("fighter_dead", name=f.name), "fighter_dead")
            if not f.injuries:
                return Result(False, t("no_injuries"), "no_injuries")
            if injury_idx is None:
                injury_idx = f.cheapest_healable_injury_idx()
            if injury_idx < 0:
                return Result(False, t("no_healable_injuries"), "permanent_only")
            cost = f.get_injury_heal_cost(injury_idx)
            if cost < 0:
                return Result(False, t("no_healable_injuries"), "permanent_injury")
            if self.gold < cost:
                return Result(False, t("not_enough_gold", need=fmt_num(cost - self.gold)), "not_enough_gold")
            self.gold -= cost
            removed = f.injuries.pop(injury_idx)
            self.total_injuries_healed += 1
            if f.hp > f.max_hp:
                f.hp = f.max_hp
            inj_name = data_loader.injuries_by_id.get(removed["id"], {}).get("name", "?")
            self._log_event("heal", fighter=f.name, injury=inj_name, gold=cost)
            self.save()
            self._mark_dirty()
            return Result(True, t("healed_injury_msg", name=f.name, injury=inj_name, cost=fmt_num(cost)))
        return Result(False, t("invalid_fighter_err"), "invalid_fighter")

    def heal_fighter_all_injuries_cost(self, fighter_idx):
        """Total gold cost to heal all non-permanent injuries of one fighter."""
        if not (0 <= fighter_idx < len(self.fighters)):
            return 0
        f = self.fighters[fighter_idx]
        total = 0
        for i in range(len(f.injuries)):
            cost = f.get_injury_heal_cost(i)
            if cost > 0:
                total += cost
        return total

    def heal_fighter_all_injuries(self, fighter_idx):
        """Heal all non-permanent injuries of one fighter. Returns Result."""
        if not (0 <= fighter_idx < len(self.fighters)):
            return Result(False, t("invalid_fighter_err"), "invalid_fighter")
        f = self.fighters[fighter_idx]
        if not f.alive:
            return Result(False, t("fighter_dead", name=f.name), "fighter_dead")
        cost = self.heal_fighter_all_injuries_cost(fighter_idx)
        if cost <= 0:
            return Result(False, t("no_injuries"), "no_injuries")
        if self.gold < cost:
            return Result(False, t("not_enough_gold", need=fmt_num(cost - self.gold)), "not_enough_gold")
        self.gold -= cost
        keep = []
        healed = 0
        for inj in f.injuries:
            data = f._get_injury_data(inj["id"])
            if data.get("heal_cost_multiplier", 1) == 0:
                keep.append(inj)
            else:
                healed += 1
        f.injuries = keep
        self.total_injuries_healed += healed
        if f.hp > f.max_hp:
            f.hp = f.max_hp
        self.save()
        self._mark_dirty()
        return Result(True, t("healed_all_injuries_msg", n=healed, cost=fmt_num(cost)))

    def heal_all_injuries_cost(self):
        """Total gold cost to heal ALL non-permanent injuries from ALL fighters."""
        total = 0
        for f in self.fighters:
            if f.alive:
                for i in range(len(f.injuries)):
                    cost = f.get_injury_heal_cost(i)
                    if cost > 0:
                        total += cost
        return total

    def heal_all_injuries(self):
        """Heal all non-permanent injuries from all fighters. Returns Result."""
        cost = self.heal_all_injuries_cost()
        if cost <= 0:
            return Result(False, t("no_injuries"), "no_injuries")
        if self.gold < cost:
            return Result(False, t("not_enough_gold", need=fmt_num(cost - self.gold)), "not_enough_gold")
        self.gold -= cost
        healed = 0
        for f in self.fighters:
            if f.alive:
                keep = []
                for inj in f.injuries:
                    data = f._get_injury_data(inj["id"])
                    if data.get("heal_cost_multiplier", 1) == 0:
                        keep.append(inj)  # permanent stays
                    else:
                        healed += 1
                f.injuries = keep
                if f.hp > f.max_hp:
                    f.hp = f.max_hp
        self.total_injuries_healed += healed
        self.save()
        self._mark_dirty()
        return Result(True, t("healed_all_injuries_msg", n=healed, cost=fmt_num(cost)))
