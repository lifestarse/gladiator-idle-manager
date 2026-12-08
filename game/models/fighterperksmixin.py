# Build: 9
"""Fighter _FighterPerksMixin — perk effect aggregation + active skill lookup."""
from ._imports import *  # noqa: F401,F403
from ._helpers import *  # noqa: F401,F403
from ._scaling import DifficultyScaler
from ._combat import CombatUnit
from ._data import FIGHTER_NAMES, FIGHTER_CLASSES

# Imported here rather than in _imports.py: this is the only consumer in the
# package, so the dependency stays visible where it is used. Safe direction —
# game.passives reaches only game.constants, game.slots and game.localization,
# none of which import game.models. Captured by reference and mutated in place
# by GameEngine._wire_data, so this binding never goes stale.
from game.passives import COMPILED_PASSIVES, is_unlocked
from ._perk_effects import PERK_UPGRADE_SUFFIX


class _FighterPerksMixin:
    def _class_passive_effect(self):
        """The effect dict of this fighter's class passive, or {}."""
        passive = FIGHTER_CLASSES.get(self.fighter_class, {}).get("passive_ability")
        return passive.get("effect", {}) if passive else {}

    def _each_perk_effect(self, consume):
        """Call consume(effect) for every effect besides the class passive:
        unlocked perks in unlocked_perks order, then the unlocked static
        passives of equipped items in EQUIPMENT_SLOTS order.

        The one traversal both get_perk_effects and get_perk_effect_entries
        go through, so a new source added here reaches every reader.
        """
        all_perks = self._get_all_perks_map()
        for pid in self.unlocked_perks:
            perk = all_perks.get(pid)
            if perk:
                consume(perk.get("effect", {}))

        # Equipped-item passives. Guarded by the emptiness check because this
        # method is called from every stat property, and stat properties are
        # read at UI rate across the whole roster: with no passives compiled
        # (a data file that failed to load) the cost stays a single dict test.
        # Slot order is EQUIPMENT_SLOTS, which is list(SLOTS.keys()) and so
        # deterministic — required, since a sum of floats is order-sensitive.
        # is_unlocked gates each spec on THIS item instance's upgrade_level:
        # slot #n activates only from +(n+1)*PASSIVE_SLOT_UNLOCK_STEP, and a
        # locked slot must contribute nothing. Battle is covered through the
        # same gate — BattleManager._fighter_stats snapshots via this method.
        if COMPILED_PASSIVES:
            for slot in EQUIPMENT_SLOTS:
                item = self.equipment.get(slot)
                if not item:
                    continue
                for spec in COMPILED_PASSIVES.get(item.get("id", ""), ()):
                    if (spec.static_effect is not None
                            and is_unlocked(spec, item)):
                        consume(spec.static_effect)

    def get_perk_effects(self, effect_type):
        """Sum effect values of given type from every source the fighter has:
        the class passive ability, unlocked perks, and equipped-item passives.

        Override semantic: if any source declares `{effect_type}_upgrade`,
        its value REPLACES the class passive's contribution — and only that
        one. Used by perks that upgrade a passive (Resurgence: Field Surgery
        3% → 5%; Riposte: Net Mastery 50% → 75%) — without this, the upgrade
        variant was a type mismatch and silently did nothing. Perks and
        equipped-item passives of the base type still add on top: replacing
        the whole sum made a bought upgrade LOWER the total for a fighter
        whose gear carried the same effect. Multiple upgrades in the same
        chain pick the largest value.

        Equipment is the third source and it is intentionally routed through
        the same `_consume`. Static item passives name an existing effect type,
        so folding them in here makes every downstream consumer item-aware at
        once — the derived stats in fighterstatsmixin, `reduce_injury_severity`
        in _fighter.py, and the perk-derived keys snapshotted by
        BattleManager._fighter_stats — with no per-consumer wiring and no new
        code in the battle loop.

        Only `value` is summed. Effects whose handler needs further fields
        (max_stacks, hp_threshold, ...) are read through
        get_perk_effect_entries; every type and field is declared in
        game/models/_perk_effects.py.
        """
        base = 0.0
        upgrade = None
        upgrade_type = effect_type + PERK_UPGRADE_SUFFIX

        def _consume(eff):
            nonlocal base, upgrade
            t = eff.get("type")
            if t == effect_type:
                base += eff.get("value", 0)
            elif t == upgrade_type:
                v = eff.get("value", 0)
                if upgrade is None or v > upgrade:
                    upgrade = v

        # The class passive is the one contribution an upgrade replaces, so
        # it is kept apart from the running sum of everything else.
        class_base = 0.0
        eff = self._class_passive_effect()
        if eff.get("type") == effect_type:
            class_base = eff.get("value", 0)
        self._each_perk_effect(_consume)

        class_part = upgrade if upgrade is not None else class_base
        return class_part + base

    def get_perk_effect_entries(self, effect_type):
        """Every effect dict of `effect_type` the fighter has, as a tuple:
        the class passive first, then perks, then equipped-item passives.

        For effects that carry more than `value` (def_per_hit_taken's
        per-source max_stacks, Blood Fury's max_value / hp_threshold, the
        enemy_dodge_reduction rider on status_resist_pct): each source keeps
        its own fields instead of being folded into one sum. `*_upgrade`
        types are not resolved here — upgradable types carry only `value`
        and are read through get_perk_effects.
        """
        found = []

        def _collect(eff):
            if eff.get("type") == effect_type:
                found.append(eff)

        _collect(self._class_passive_effect())
        self._each_perk_effect(_collect)
        return tuple(found)

    def get_active_skill(self):
        """Return the active skill definition dict for this fighter's class, or None."""
        cls_data = FIGHTER_CLASSES.get(self.fighter_class, {})
        return cls_data.get("active_skill")

    @classmethod
    def invalidate_perks_map_cache(cls):
        """Call after reloading FIGHTER_CLASSES (e.g. language switch)."""
        cls._cached_all_perks_map = None

    @property
    def perk_tree_maxed(self):
        """True if all perks of own class are unlocked."""
        cls_data = FIGHTER_CLASSES.get(self.fighter_class, {})
        tree = cls_data.get("perk_tree", [])
        if not tree:
            return False
        own_ids = {p["id"] for p in tree}
        return own_ids.issubset(set(self.unlocked_perks))
