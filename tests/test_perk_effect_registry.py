# Build: 2
"""Gate: no perk effect may be dead again.

Six effect types in data/fighter_classes.json (atk_per_kill,
def_per_hit_taken, crit_armor_pen, status_resist_pct,
damage_bonus_on_low_hp, bonus_points) and the extra fields they carry
(max_stacks, max_value, hp_threshold, enemy_dodge_reduction) used to be read
by no code at all: perks were bought and did nothing. The registry in
game/models/_perk_effects.py declares every effect type and field; this file
holds data, registry and code to each other:

1. every effect type in the data is registered (`*_upgrade` only for an
   upgradable type);
2. every field in the data is declared, required fields are present, and
   each value is a number inside its rails;
3. the registry has no orphans: it is exactly the data's types plus the
   effect types of static item passives;
4. static item passives map onto value-only types (static_effect carries
   `value` and nothing else), and a class_passive_only type appears
   neither in a perk_tree nor as a static item passive;
5. every registered type is read by name in game/ — and nothing else is;
6. every key of the battle stat snapshot is read somewhere in game/battle;
7. every (type, field) pair has a behaviour probe that changes a battle or
   level-up outcome when only that field changes.

The data is read from the RAW json on disk, not from FIGHTER_CLASSES (the
translation layer mutates that in place).
"""
import ast
import json
import os
from collections import namedtuple

import pytest

from game.models import Fighter, PERK_EFFECTS, PERK_UPGRADE_SUFFIX
from tests._perk_probe import (
    UNKILLABLE_HP, dummy_enemy, fix_rng, fresh_fighter, give_effect,
    start_arena, start_boss, swing,
)

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CLASSES_JSON = os.path.join(ROOT, "data", "fighter_classes.json")
# Call names that read an effect type by its string literal. The local
# aliases are the ones BattleManager._fighter_stats binds.
READER_NAMES = frozenset({"get_perk_effects", "get_perk_effect_entries",
                          "gpe", "gpe_entries"})


def _data_effects():
    """(where, effect dict) for every class passive and perk in the data."""
    with open(CLASSES_JSON, encoding="utf-8") as fh:
        classes = json.load(fh)["classes"]
    for cid, cls in classes.items():
        passive = cls.get("passive_ability")
        if passive:
            yield f"{cid}.passive_ability", passive["effect"]
        for perk in cls.get("perk_tree", []):
            yield f"{cid}.perk_tree.{perk['id']}", perk["effect"]


def _split_upgrade(effect_type):
    if effect_type.endswith(PERK_UPGRADE_SUFFIX):
        return effect_type[:-len(PERK_UPGRADE_SUFFIX)], True
    return effect_type, False


def _field_problems(effect, spec):
    """Why `effect` does not fit `spec` — empty when it does."""
    problems = []
    fields = set(effect) - {"type"}
    declared = set(spec.fields)
    undeclared = fields - declared
    if undeclared:
        problems.append(f"undeclared field(s) {sorted(undeclared)} — "
                        "no handler reads them")
    missing = (declared - spec.optional) - fields
    if missing:
        problems.append(f"missing required field(s) {sorted(missing)}")
    for name in sorted(fields & declared):
        value = effect[name]
        low, high = spec.fields[name]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            problems.append(f"{name}={value!r} is not a number")
        elif not low <= value <= high:
            problems.append(f"{name}={value!r} outside rails [{low}, {high}]")
    return problems


def _static_passive_effect_types():
    from game import passives
    return {kind.effect_type for kind in passives.PASSIVE_KINDS.values()
            if kind.category == passives.CATEGORY_STATIC}


# --- 1-4: data <-> registry ---------------------------------------------------

def test_every_data_effect_type_is_registered():
    bad = []
    for where, effect in _data_effects():
        base, is_upgrade = _split_upgrade(effect["type"])
        spec = PERK_EFFECTS.get(base)
        if spec is None:
            bad.append(f"{where}: effect type {effect['type']!r} is not in "
                       "PERK_EFFECTS — register it and give it a handler")
        elif is_upgrade and not spec.upgradable:
            bad.append(f"{where}: {effect['type']!r} upgrades {base!r}, "
                       "which is not declared upgradable")
    assert not bad, "\n".join(bad)


def test_every_data_field_is_declared_and_in_rails():
    bad = []
    for where, effect in _data_effects():
        base, _ = _split_upgrade(effect["type"])
        spec = PERK_EFFECTS.get(base)
        if spec is None:
            continue  # reported by the test above
        bad.extend(f"{where} ({effect['type']}): {p}"
                   for p in _field_problems(effect, spec))
    assert not bad, "\n".join(bad)


def test_registry_has_no_orphans():
    used = {_split_upgrade(effect["type"])[0] for _, effect in _data_effects()}
    used |= _static_passive_effect_types()
    assert set(PERK_EFFECTS) == used, (
        f"registered but unused: {sorted(set(PERK_EFFECTS) - used)}; "
        f"used but unregistered: {sorted(used - set(PERK_EFFECTS))}")


def test_static_item_passives_map_onto_value_only_types():
    for effect_type in _static_passive_effect_types():
        spec = PERK_EFFECTS.get(effect_type)
        assert spec is not None, f"static passive feeds unregistered {effect_type!r}"
        assert set(spec.fields) == {"value"}, (
            f"{effect_type!r}: a static item passive carries only 'value', "
            f"but the handler also reads {sorted(set(spec.fields) - {'value'})}")


def test_class_passive_only_types_stay_on_class_passives():
    """bonus_points is read per class (class_points_per_level): on a perk or
    an item it would do nothing, and wiring it there would pay every past
    level at once when taken."""
    only = {t for t, spec in PERK_EFFECTS.items() if spec.class_passive_only}
    assert only, "the flag guards at least bonus_points"
    bad = [f"{where}: {effect['type']!r} is class-passive-only"
           for where, effect in _data_effects()
           if ".perk_tree." in where
           and _split_upgrade(effect["type"])[0] in only]
    bad += [f"static item passive feeds class-passive-only {t!r}"
            for t in sorted(only & _static_passive_effect_types())]
    assert not bad, "\n".join(bad)
    for effect_type in only:
        assert not PERK_EFFECTS[effect_type].upgradable, (
            f"{effect_type!r}: an upgrade perk is a perk")


# --- 5-6: code reads what is registered ----------------------------------------

def _game_sources(subdir="game"):
    for dirpath, _dirs, files in os.walk(os.path.join(ROOT, subdir)):
        for name in files:
            if name.endswith(".py"):
                path = os.path.join(dirpath, name)
                with open(path, encoding="utf-8") as fh:
                    yield os.path.relpath(path, ROOT), ast.parse(fh.read())


def _call_name(func):
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def test_every_registered_type_is_read_by_name():
    read = {}
    # Class-passive-only types are not summed over a fighter's sources; their
    # reader compares the class passive's effect type against the literal.
    compared = set()
    for rel, tree in _game_sources():
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and node.args
                    and _call_name(node.func) in READER_NAMES
                    and isinstance(node.args[0], ast.Constant)
                    and isinstance(node.args[0].value, str)):
                read.setdefault(node.args[0].value, set()).add(rel)
            elif isinstance(node, ast.Compare):
                compared.update(
                    c.value for c in node.comparators
                    if isinstance(c, ast.Constant) and isinstance(c.value, str))
    class_only = {t for t, spec in PERK_EFFECTS.items()
                  if spec.class_passive_only}
    unread = (set(PERK_EFFECTS) - class_only - set(read)) | (class_only - compared)
    unknown = {k: sorted(v) for k, v in read.items() if k not in PERK_EFFECTS}
    assert not unread, f"registered effect types no code reads: {sorted(unread)}"
    assert not unknown, f"code reads unregistered effect types: {unknown}"


def test_every_snapshot_key_is_read_in_battle_code(engine):
    fighter = fresh_fighter()
    mgr = start_arena(engine, [fighter], [dummy_enemy()])
    keys = set(mgr._fighter_stats(fighter))
    read = set()
    for _rel, tree in _game_sources(os.path.join("game", "battle")):
        for node in ast.walk(tree):
            if (isinstance(node, ast.Subscript)
                    and isinstance(node.ctx, ast.Load)
                    and isinstance(node.slice, ast.Constant)
                    and isinstance(node.slice.value, str)):
                read.add(node.slice.value)
    assert keys <= read, (
        f"snapshot keys nothing in game/battle reads: {sorted(keys - read)}")


# --- 7: behaviour probes ---------------------------------------------------------
#
# Each probe builds a fresh fighter with ONE synthetic perk and returns an
# observable outcome. The parametrized test below runs it with the field at
# `low` and at `high` (all other fields from `others`) and requires the
# outcomes to differ. No probe replaces _fighter_stats with a copy, so the
# per-fight stacks are exercised through the real cache.

Probe = namedtuple("Probe", "observe low high others")


def _fighter_with(monkeypatch, effect, **stats):
    stats.setdefault("strength", 100)
    return give_effect(monkeypatch, fresh_fighter(**stats), effect)


def _property(name):
    def observe(engine, monkeypatch, effect):
        return getattr(_fighter_with(monkeypatch, effect), name)
    return observe


def _damage_taken(engine, monkeypatch, effect, hits=1):
    """Damage of the last of `hits` identical enemy hits."""
    fighter = _fighter_with(monkeypatch, effect)
    enemy = dummy_enemy(tier=10)
    mgr = start_arena(engine, [fighter], [enemy])
    fighter.hp = UNKILLABLE_HP
    fix_rng(monkeypatch, 0.99)
    dealt = 0
    for _ in range(hits):
        dealt = mgr._enemy_attack_strike(enemy, fighter, [])
    return dealt


def _obs_damage_reduction(engine, monkeypatch, effect):
    return _damage_taken(engine, monkeypatch, effect)


def _obs_def_per_hit_value(engine, monkeypatch, effect):
    return _damage_taken(engine, monkeypatch, effect, hits=2)


def _obs_def_per_hit_cap(engine, monkeypatch, effect):
    return _damage_taken(engine, monkeypatch, effect, hits=6)


def _obs_injury_reduction(engine, monkeypatch, effect):
    from game.data_loader import data_loader
    fighter = _fighter_with(monkeypatch, effect)
    calls = []
    real_pick = data_loader.pick_random_injury

    def spy(*args, **kwargs):
        calls.append(kwargs)
        return real_pick(*args, **kwargs)

    monkeypatch.setattr(data_loader, "pick_random_injury", spy)
    monkeypatch.setattr(Fighter, "death_chance", property(lambda self: 0.0))
    fighter.check_permadeath()
    return calls[0].get("severity_reduction_chance")


def _obs_lifesteal(engine, monkeypatch, effect):
    fighter = _fighter_with(monkeypatch, effect)
    enemy = dummy_enemy()
    mgr = start_arena(engine, [fighter], [enemy])
    fighter.hp = 1
    fix_rng(monkeypatch, 0.99)
    swing(mgr, enemy)
    return fighter.hp


def _kill_one(engine, monkeypatch, effect):
    """Fighter one-shots a 1-HP enemy; a second, unkillable one keeps the
    fight going (victory would heal the squad and pay its own gold)."""
    fighter = _fighter_with(monkeypatch, effect)
    victim, survivor = dummy_enemy(tier=10, hp=1), dummy_enemy()
    mgr = start_arena(engine, [fighter], [victim, survivor])
    fix_rng(monkeypatch, 0.99)
    return fighter, mgr, victim, survivor


def _obs_on_kill_heal(engine, monkeypatch, effect):
    fighter, mgr, victim, _ = _kill_one(engine, monkeypatch, effect)
    fighter.hp = 1
    swing(mgr, victim)
    assert victim.hp <= 0
    return fighter.hp


def _obs_bonus_gold(engine, monkeypatch, effect):
    _, mgr, victim, _ = _kill_one(engine, monkeypatch, effect)
    before = engine.gold
    swing(mgr, victim)
    assert victim.hp <= 0
    return engine.gold - before


def _obs_atk_per_kill(engine, monkeypatch, effect):
    _, mgr, victim, survivor = _kill_one(engine, monkeypatch, effect)
    swing(mgr, victim)
    assert victim.hp <= 0
    return swing(mgr, survivor)


def _obs_regen(engine, monkeypatch, effect):
    fighter = _fighter_with(monkeypatch, effect)
    mgr = start_arena(engine, [fighter], [dummy_enemy()])
    fighter.hp = 1
    mgr._status_tick_phase([])
    return fighter.hp


def _obs_dodge_counter(engine, monkeypatch, effect):
    fighter = _fighter_with(monkeypatch, effect)
    enemy = dummy_enemy()
    mgr = start_arena(engine, [fighter], [enemy])
    before = enemy.hp
    mgr._apply_dodge_counter(fighter, enemy, [])
    return before - enemy.hp


def _obs_bonus_points(engine, monkeypatch, effect):
    # Class-passive-only: the effect goes onto the class passive, not a perk.
    import game.models as m
    fighter = fresh_fighter("tank")
    monkeypatch.setitem(m.FIGHTER_CLASSES["tank"], "passive_ability",
                        {"id": PROBE_PASSIVE_ID, "effect": dict(effect)})
    before = fighter.unused_points
    fighter.level_up()
    return fighter.unused_points - before


def _obs_crit_damage(engine, monkeypatch, effect):
    fighter = _fighter_with(monkeypatch, effect)
    enemy = dummy_enemy(defense=200)
    mgr = start_arena(engine, [fighter], [enemy])
    fix_rng(monkeypatch, 0.0)  # every swing crits; dodge 0 never procs
    return swing(mgr, enemy)


def _obs_thorns_taken(engine, monkeypatch, effect):
    fighter = _fighter_with(monkeypatch, effect)
    mgr, boss = start_boss(engine, [fighter], ["thorns"])
    fighter.hp = UNKILLABLE_HP
    fix_rng(monkeypatch, 0.99)
    swing(mgr, boss)
    return UNKILLABLE_HP - fighter.hp


# Below the tier-20 dodge cap: a 0.15 roll is a dodge against 0.20 and a
# hit once the perk takes 0.20 off.
_DODGE_CHANCE = 0.20
_DODGE_ROLL = 0.15


def _obs_hit_lands(engine, monkeypatch, effect):
    fighter = _fighter_with(monkeypatch, effect)
    enemy = dummy_enemy(dodge=_DODGE_CHANCE)
    mgr = start_arena(engine, [fighter], [enemy])
    fix_rng(monkeypatch, _DODGE_ROLL)
    return swing(mgr, enemy) > 0


def _damage_at_hp(hp_frac):
    def observe(engine, monkeypatch, effect):
        fighter = _fighter_with(monkeypatch, effect)
        enemy = dummy_enemy()
        mgr = start_arena(engine, [fighter], [enemy])
        fighter.hp = max(1, int(mgr._fighter_stats(fighter)["max_hp"] * hp_frac))
        fix_rng(monkeypatch, 0.99)
        return swing(mgr, enemy)
    return observe


PROBE_PASSIVE_ID = "__probe_passive__"

PROBES = {
    ("damage_bonus", "value"): Probe(_property("attack"), 0.01, 0.5, {}),
    ("hp_bonus_pct", "value"): Probe(_property("max_hp"), 0.01, 0.5, {}),
    ("crit_chance_bonus", "value"): Probe(_property("crit_chance"), 0.01, 0.1, {}),
    ("dodge_chance_bonus", "value"): Probe(_property("dodge_chance"), 0.01, 0.05, {}),
    ("crit_damage_bonus", "value"): Probe(_property("crit_mult"), 0.01, 0.5, {}),
    ("damage_reduction", "value"): Probe(_obs_damage_reduction, 0.01, 0.5, {}),
    ("reduce_injury_severity", "value"): Probe(_obs_injury_reduction, 0.01, 0.5, {}),
    ("lifesteal_pct", "value"): Probe(_obs_lifesteal, 0.01, 0.5, {}),
    ("on_kill_heal_pct", "value"): Probe(_obs_on_kill_heal, 0.01, 0.5, {}),
    ("bonus_gold_pct", "value"): Probe(_obs_bonus_gold, 0.01, 0.5, {}),
    ("regen_per_turn_pct", "value"): Probe(_obs_regen, 0.01, 0.5, {}),
    ("on_dodge_counter", "value"): Probe(_obs_dodge_counter, 0.01, 0.5, {}),
    ("bonus_points", "value"): Probe(_obs_bonus_points, 1, 3, {}),
    ("atk_per_kill", "value"): Probe(_obs_atk_per_kill, 1, 50, {}),
    ("crit_armor_pen", "value"): Probe(_obs_crit_damage, 0.01, 1.0, {}),
    ("def_per_hit_taken", "value"): Probe(_obs_def_per_hit_value, 1, 50,
                                          {"max_stacks": 100}),
    ("def_per_hit_taken", "max_stacks"): Probe(_obs_def_per_hit_cap, 1, 5,
                                               {"value": 10}),
    ("status_resist_pct", "value"): Probe(_obs_thorns_taken, 0.01, 0.9, {}),
    ("status_resist_pct", "enemy_dodge_reduction"): Probe(
        _obs_hit_lands, 0.01, _DODGE_CHANCE, {"value": 0.1}),
    ("damage_bonus_on_low_hp", "max_value"): Probe(
        _damage_at_hp(0.10), 0.01, 2.0, {"hp_threshold": 0.1}),
    ("damage_bonus_on_low_hp", "hp_threshold"): Probe(
        _damage_at_hp(0.30), 0.0, 0.5, {"max_value": 1.0}),
}


def test_every_registered_field_has_a_probe():
    declared = {(etype, field) for etype, spec in PERK_EFFECTS.items()
                for field in spec.fields}
    assert set(PROBES) == declared, (
        f"fields without a behaviour probe: {sorted(declared - set(PROBES))}; "
        f"probes for undeclared fields: {sorted(set(PROBES) - declared)}")


def _probe_effect(effect_type, field, value):
    probe = PROBES[(effect_type, field)]
    return {"type": effect_type, **probe.others, field: value}


@pytest.mark.parametrize("effect_type,field", sorted(PROBES))
def test_probe_effects_fit_the_registry(effect_type, field):
    """A probe outside the rails would prove nothing about real data."""
    spec = PERK_EFFECTS[effect_type]
    probe = PROBES[(effect_type, field)]
    for value in (probe.low, probe.high):
        assert not _field_problems(_probe_effect(effect_type, field, value), spec)


@pytest.mark.parametrize("effect_type,field", sorted(PROBES))
def test_field_changes_the_outcome(engine, monkeypatch, effect_type, field):
    probe = PROBES[(effect_type, field)]
    outcomes = []
    for value in (probe.low, probe.high):
        with monkeypatch.context() as mp:
            outcomes.append(probe.observe(
                engine, mp, _probe_effect(effect_type, field, value)))
    assert outcomes[0] != outcomes[1], (
        f"{effect_type}.{field}: {probe.low} and {probe.high} gave the same "
        f"outcome {outcomes[0]!r} — the field is not wired to any handler")
