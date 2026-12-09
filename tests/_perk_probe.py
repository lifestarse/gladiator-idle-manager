# Build: 2
"""Shared rig for perk-effect battle tests.

Used by tests/test_perk_effects.py and tests/test_perk_effect_registry.py:
a deterministic RNG for the attack resolution, a synthetic perk that gives a
fighter one arbitrary effect dict, and arena / boss fights started through
the real BattleManager entry points so every hook under test is the one a
game battle runs.
"""
import game.battle._resolve as _resolve_mod
import game.models._combat as _combat_mod
from game.models import Boss, Enemy, Fighter
from tests._fighter_state import set_primary

PROBE_PERK_ID = "__probe__"
# Large enough that no probe hit kills it by accident.
UNKILLABLE_HP = 10 ** 9


class FixedRandom:
    """random() always returns `roll`; damage variance is pinned to 1.0.

    roll 0.99 -> no crit, no dodge; roll 0.0 -> always crit, and no dodge
    against a target whose dodge chance is exactly 0."""

    def __init__(self, roll):
        self.roll = roll

    def random(self):
        return self.roll

    def uniform(self, low, high):
        return 1.0


def fix_rng(monkeypatch, roll):
    """Pin every roll an attack makes: _resolve_attack and take_damage."""
    rng = FixedRandom(roll)
    monkeypatch.setattr(_resolve_mod, "random", rng)
    monkeypatch.setattr(_combat_mod, "random", rng)


def give_effect(monkeypatch, fighter, effect):
    """Unlock a synthetic perk carrying `effect` on `fighter`.

    Goes into the cached perk index, so it is read exactly like a real
    perk; monkeypatch removes it after the test. Call after the GameEngine
    exists — engine wiring may rebuild that index. Free and owned by the
    fighter's class, so it does not touch the perk_points balance."""
    monkeypatch.setitem(
        Fighter.perk_index(), PROBE_PERK_ID,
        ({"id": PROBE_PERK_ID, "cost": 0, "effect": dict(effect)},
         fighter.fighter_class))
    fighter.unlocked_perks.append(PROBE_PERK_ID)
    return fighter


def fresh_fighter(fighter_class="mercenary", **stats):
    f = set_primary(Fighter(fighter_class=fighter_class), **stats)
    f.hp = f.max_hp
    return f


def dummy_enemy(tier=1, hp=UNKILLABLE_HP, dodge=0.0, defense=None):
    enemy = Enemy(tier=tier)
    enemy.hp = enemy.max_hp = hp
    enemy.dodge_chance = dodge
    if defense is not None:
        enemy.defense = defense
    return enemy


def start_arena(engine, fighters, enemies, tier=1):
    engine.arena_tier = tier
    engine.fighters[:] = fighters
    engine.preview_enemies[:] = enemies
    engine.battle_mgr.start_auto_battle()
    return engine.battle_mgr


def start_boss(engine, fighters, modifiers, tier=8, hp=UNKILLABLE_HP):
    engine.arena_tier = tier
    engine.fighters[:] = fighters
    boss = Boss(tier)
    boss.modifiers = list(modifiers)
    boss.hp = boss.max_hp = hp
    engine.current_enemy = boss
    engine.preview_enemies[:] = [boss]
    engine.battle_mgr.start_boss_fight()
    return engine.battle_mgr, boss


def swing(mgr, target):
    """One player attack phase; returns the HP `target` lost."""
    before = target.hp
    mgr._player_attack_phase([])
    return before - target.hp
