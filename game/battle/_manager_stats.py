# Build: 5
"""BattleManager _StatsMixin."""
from ._shared import *  # noqa: F401,F403
from ._shared import _fn
from ._types import (BattlePhase, BattleEvent, EnemyStatusTracker,
                      SkillState, BattleState, FighterFightStacks)
from ._enchantments import (_init_enemy_status, _trigger_enchantment,
                             _process_status_ticks)
from ._resolve import _resolve_attack
from ._boss_modifiers import BossModifierHandler


def _low_hp_ramp(hp_frac, hp_threshold):
    """Blood Fury ramp: 0.0 at full HP, rising linearly to 1.0 at
    hp_threshold and staying there below it.

    Branch order is what keeps the division safe: it is reached only for
    hp_threshold < hp_frac < 1.0, so the denominator is positive.
    """
    if hp_frac >= 1.0:
        return 0.0
    if hp_frac <= hp_threshold:
        return 1.0
    return (1.0 - hp_frac) / (1.0 - hp_threshold)


class _StatsMixin:
    def _init_mod_handler(self):
        from game.data_loader import data_loader
        self._mod_handler = BossModifierHandler(data_loader.boss_modifiers)

    def _fighter_stats(self, fighter):
        """Return (cached) combat-stat snapshot for a Fighter.

        All values come from the Fighter's property chain (attack, defense,
        crit_chance, dodge_chance, crit_mult, max_hp, damage_reduction) —
        each of which walks the equipment dict + perk tree + injuries list.
        Cached per battle; invalidated via `_invalidate_fighter_stats` when
        the fighter's injuries change (permadeath-survived hit).
        """
        cache = self.state.fighter_stat_cache
        key = id(fighter)
        stats = cache.get(key)
        if stats is None:
            # Also snapshot the per-attack perk lookups (lifesteal_pct,
            # on_kill_heal_pct). Previously those called get_perk_effects
            # on every single attack / kill — with 1000 fighters and 44
            # turns that's ~42k + ~1k calls through the perk iteration.
            #
            # Effect types whose handler needs more than the summed `value`
            # are read per source through get_perk_effect_entries. The local
            # names gpe / gpe_entries are load-bearing:
            # tests/test_perk_effect_registry.py finds the readers of every
            # registered effect type by them.
            gpe = getattr(fighter, 'get_perk_effects', lambda x: 0)
            gpe_entries = getattr(fighter, 'get_perk_effect_entries',
                                  lambda x: ())
            attack = fighter.attack
            defense = fighter.defense
            stats = {
                # attack / defense are what the attack code reads; they equal
                # base_* plus this fight's stacks (_apply_fight_stacks).
                'attack': attack,
                'defense': defense,
                'base_attack': attack,
                'base_defense': defense,
                'crit_chance': fighter.crit_chance,
                'crit_mult': fighter.crit_mult,
                'dodge_chance': fighter.dodge_chance,
                'max_hp': fighter.max_hp,
                'damage_reduction': getattr(fighter, 'damage_reduction', 0),
                'lifesteal_pct': gpe('lifesteal_pct'),
                'on_kill_heal_pct': gpe('on_kill_heal_pct'),
                'regen_per_turn_pct': gpe('regen_per_turn_pct'),
                # Counter on dodge — `get_perk_effects` upgrade-aware:
                # base passive value is replaced by the *_upgrade perk
                # value if the upgrade is unlocked.
                'on_dodge_counter_pct': gpe('on_dodge_counter'),
                'bonus_gold_pct': gpe('bonus_gold_pct'),
                # Stacking perks: flat +ATK per kill (no cap) and +DEF per
                # landed enemy hit, each source with its own max_stacks
                # (None = uncapped).
                'atk_per_kill': gpe('atk_per_kill'),
                'def_per_hit': tuple(
                    (eff.get('value', 0), eff.get('max_stacks'))
                    for eff in gpe_entries('def_per_hit_taken')),
                # Crits ignore this fraction of the target's DEF.
                'crit_armor_pen': min(CRIT_ARMOR_PEN_CAP,
                                      gpe('crit_armor_pen')),
                # Resistance to hostile boss modifiers aimed at this fighter
                # (thorns reflection, berserk / enrage ATK bonus).
                'status_resist_pct': min(STATUS_RESIST_CAP,
                                         gpe('status_resist_pct')),
                # Rider on status_resist_pct (Crippling Snare): percentage
                # points off the dodge chance of whoever this fighter hits.
                'enemy_dodge_reduction': sum(
                    eff.get('enemy_dodge_reduction', 0.0)
                    for eff in gpe_entries('status_resist_pct')),
                # Blood Fury: (max_value, hp_threshold) per source.
                'low_hp_damage': tuple(
                    (eff.get('max_value', 0.0), eff.get('hp_threshold', 0.0))
                    for eff in gpe_entries('damage_bonus_on_low_hp')),
            }
            self._apply_fight_stacks(fighter, stats)
            cache[key] = stats
        return stats

    # --- Per-fight stacks (atk_per_kill / def_per_hit_taken) ---------------

    def _apply_fight_stacks(self, fighter, stats):
        """The single writer of stats['attack'] / stats['defense'] beyond the
        snapshot: base value plus this fight's stacks. A fighter without
        stacking perks, or without stacks yet, keeps the snapshot values
        untouched (same int objects as Fighter.attack / .defense)."""
        per_kill = stats['atk_per_kill']
        def_rules = stats['def_per_hit']
        if not per_kill and not def_rules:
            return
        stacks = self.state.fighter_stacks.get(id(fighter))
        if stacks is None:
            return
        if per_kill:
            # int(): get_perk_effects sums floats (2.0); ATK stays an int.
            stats['attack'] = stats['base_attack'] + int(per_kill * stacks.kills)
        if def_rules:
            hits = stacks.hits_taken
            # int(): like ATK above — DEF stays an int even for float values.
            stats['defense'] = stats['base_defense'] + int(sum(
                value * (hits if cap is None else min(hits, cap))
                for value, cap in def_rules))

    def _fight_stacks(self, fighter):
        """This fight's FighterFightStacks for `fighter`, created on demand."""
        key = id(fighter)
        stacks = self.state.fighter_stacks.get(key)
        if stacks is None:
            stacks = self.state.fighter_stacks[key] = FighterFightStacks()
        return stacks

    def _reapply_fight_stacks(self, fighter):
        """Refresh the LIVE cached snapshot after a stack changed.

        Reads self.state.fighter_stat_cache directly rather than going
        through self._fighter_stats: the stacks belong on the cached dict
        every later read sees, and a missing entry needs nothing — the next
        snapshot applies the stacks when it is built."""
        live = self.state.fighter_stat_cache.get(id(fighter))
        if live is not None:
            self._apply_fight_stacks(fighter, live)

    def _note_kill(self, fighter, stats):
        """atk_per_kill: one stack per kill credited to `fighter`."""
        if not stats['atk_per_kill']:
            return
        self._fight_stacks(fighter).kills += 1
        self._reapply_fight_stacks(fighter)

    def _note_hit_taken(self, fighter, stats):
        """def_per_hit_taken: one stack per enemy hit that landed."""
        if not stats['def_per_hit']:
            return
        self._fight_stacks(fighter).hits_taken += 1
        self._reapply_fight_stacks(fighter)

    # --- Blood Fury (damage_bonus_on_low_hp) --------------------------------

    def _low_hp_damage_mult(self, fighter, stats):
        """Damage multiplier from HP lost, read at the moment of each swing:
        1 + sum(max_value * ramp) over the sources. Exactly 1.0 without one."""
        rules = stats['low_hp_damage']
        if not rules:
            return 1.0
        hp_frac = fighter.hp / stats['max_hp']
        bonus = 0.0
        for max_value, hp_threshold in rules:
            bonus += max_value * _low_hp_ramp(hp_frac, hp_threshold)
        return 1.0 + bonus

    def _invalidate_fighter_stats(self, fighter):
        """Drop the cached stat snapshot for a fighter (e.g. after injury).

        Per-fight stacks live in state.fighter_stacks, not in the snapshot,
        so they survive this; the rebuilt snapshot re-applies them."""
        self.state.fighter_stat_cache.pop(id(fighter), None)
