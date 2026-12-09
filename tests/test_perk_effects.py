# Build: 5
"""Perk effect plumbing — covers the previously-dead types brought online:
reduce_injury_severity, bonus_gold_pct, on_dodge_counter (incl. *_upgrade),
plus the generic upgrade-replaces-base mechanism; and the second wave:
bonus_points, damage_bonus_on_low_hp (Blood Fury), atk_per_kill,
def_per_hit_taken, crit_armor_pen, status_resist_pct (+ its
enemy_dodge_reduction rider). tests/test_perk_effect_registry.py is the gate
that keeps every registered type wired; this file pins the exact numbers.

Each was silently doing nothing before: the type either wasn't read by
any code path (severity / gold / counter) or carried an `_upgrade` suffix
that the old `get_perk_effects` lookup didn't recognize.
"""
import random

import pytest

from game.engine import GameEngine
from game.models import Fighter
from game.data_loader import data_loader
from tests import _perk_probe as probe
from tests._fighter_state import set_primary


@pytest.fixture(autouse=True)
def _engine_for_data(tmp_save_path):
    """FIGHTER_CLASSES / injuries / etc. are populated by GameEngine's
    data wiring. Constructing one engine per test is enough to keep
    these globals warm; no need to thread it through each test.
    """
    GameEngine(save_path=tmp_save_path)


# ---------------------------------------------------------------------------
# get_perk_effects: upgrade replaces base
# ---------------------------------------------------------------------------

def test_passive_alone_returns_base_value():
    """Medicus passive Field Surgery = 3% regen."""
    f = Fighter(fighter_class="medicus")
    assert f.get_perk_effects("regen_per_turn_pct") == pytest.approx(0.03)


def test_upgrade_perk_replaces_base():
    """Resurgence (regen_per_turn_pct_upgrade=0.05) overrides the
    passive Field Surgery (regen_per_turn_pct=0.03), not stacks."""
    f = Fighter(fighter_class="medicus")
    f.unlocked_perks.append("med_resurgence")
    val = f.get_perk_effects("regen_per_turn_pct")
    assert val == pytest.approx(0.05), f"upgrade should replace base, got {val}"


def test_retiarius_riposte_replaces_net_mastery():
    """Riposte (on_dodge_counter_upgrade=0.75) overrides Net Mastery
    passive (on_dodge_counter=0.50)."""
    f = Fighter(fighter_class="retiarius")
    base = f.get_perk_effects("on_dodge_counter")
    assert base == pytest.approx(0.50)
    f.unlocked_perks.append("ret_riposte")
    upgraded = f.get_perk_effects("on_dodge_counter")
    assert upgraded == pytest.approx(0.75)


def test_unrelated_upgrade_doesnt_leak_into_other_lookups():
    """Resurgence is a regen upgrade — it must not affect crit lookups."""
    f = Fighter(fighter_class="medicus")
    f.unlocked_perks.append("med_resurgence")
    assert f.get_perk_effects("crit_chance_bonus") == 0


# ---------------------------------------------------------------------------
# reduce_injury_severity
# ---------------------------------------------------------------------------

def test_pick_random_injury_no_reduction_returns_normal():
    """Without reduction chance, picker behaves as before."""
    random.seed(42)
    inj_id = data_loader.pick_random_injury()
    assert inj_id  # got something
    assert any(inj["id"] == inj_id for inj in data_loader.injuries)


def test_pick_random_injury_severity_downgrade_with_chance_one():
    """With 100% reduction chance, a non-minor injury must be downgraded
    (assuming the JSON pool has lesser-tier injuries — true for our data).
    """
    random.seed(0)
    # Run many iterations; since chance=1.0 every roll downgrades when
    # possible. If the original happens to roll 'minor' the result stays
    # minor (no lesser tier), so we sample many to verify the rule.
    severities_seen = []
    for seed in range(200):
        random.seed(seed)
        inj_id = data_loader.pick_random_injury(severity_reduction_chance=1.0)
        sev = data_loader.injuries_by_id[inj_id]["severity"]
        severities_seen.append(sev)
    # With chance=1 across 200 rolls, the distribution must be heavily
    # minor-skewed compared to a no-reduction baseline.
    minor_count = sum(1 for s in severities_seen if s == "minor")
    assert minor_count >= 150, (
        f"reduction chance=1.0 should land mostly on minor; got {minor_count}/200 minor"
    )


def _spy_on_injury_picker(monkeypatch):
    """Record the kwargs check_permadeath hands to pick_random_injury, with
    the death roll forced off so only the injury path runs."""
    calls = []
    real_pick = data_loader.pick_random_injury

    def spy(*args, **kwargs):
        calls.append(kwargs)
        return real_pick(*args, **kwargs)

    monkeypatch.setattr(data_loader, "pick_random_injury", spy)
    monkeypatch.setattr(Fighter, "death_chance", property(lambda self: 0.0))
    return calls


def test_check_permadeath_reads_perk(monkeypatch):
    """Bone Setter (medicus, T3, 30%) must feed into pick_random_injury.

    The severity skew itself is covered by the picker test above; this one
    holds the wiring: check_permadeath has to hand the perk value to the
    picker, or the perk silently does nothing again.
    """
    f = Fighter(fighter_class="medicus")
    f.unlocked_perks.append("med_bone_setter")
    assert f.get_perk_effects("reduce_injury_severity") == pytest.approx(0.30)

    calls = _spy_on_injury_picker(monkeypatch)

    died, inj_id = f.check_permadeath()

    assert not died
    assert inj_id is not None
    assert len(calls) == 1
    assert calls[0].get("severity_reduction_chance") == pytest.approx(0.30)


def test_check_permadeath_without_perk_passes_no_reduction(monkeypatch):
    """Control: a fighter without the perk must not get a reduction chance."""
    f = Fighter(fighter_class="mercenary")
    calls = _spy_on_injury_picker(monkeypatch)

    f.check_permadeath()

    assert calls and not calls[0].get("severity_reduction_chance")


# ---------------------------------------------------------------------------
# bonus_gold_pct
# ---------------------------------------------------------------------------

@pytest.fixture
def gold_fight_engine(tmp_save_path):
    random.seed(1)
    eng = GameEngine(save_path=tmp_save_path)
    eng.gold = 0
    eng.fighters = []
    return eng


def test_bonus_gold_pct_lifts_kill_reward(gold_fight_engine):
    """A retiarius with Crowd Favorite (+20%) must earn 20% more gold
    on kill than one without."""
    eng = gold_fight_engine
    f = Fighter(fighter_class="retiarius")
    f.unlocked_perks.append("ret_crowd_favorite")
    eng.fighters.append(f)
    # Need to arrange a guaranteed kill. Spawn arena fight.
    eng.start_auto_battle()
    eng.battle_next_turn()  # consume STARTING

    mgr = eng.battle_mgr
    enemy = mgr.state.enemies[0]
    base_reward = enemy.gold_reward
    # Set fighter attack absurdly high so the next attack one-shots.
    set_primary(f, strength=10_000)
    eng.gold_before = eng.gold
    eng.battle_next_turn()
    earned = eng.gold - eng.gold_before
    expected_min = int(base_reward * 1.20)
    assert earned >= expected_min, (
        f"gold {earned} should be >= {expected_min} (base {base_reward} +20%)"
    )


def test_no_bonus_perk_means_base_gold(gold_fight_engine):
    """Sanity: without the perk, the kill awards the base reward."""
    eng = gold_fight_engine
    f = Fighter(fighter_class="mercenary")
    eng.fighters.append(f)
    eng.start_auto_battle()
    eng.battle_next_turn()

    mgr = eng.battle_mgr
    enemy = mgr.state.enemies[0]
    base_reward = enemy.gold_reward
    set_primary(f, strength=10_000)
    eng.gold_before = eng.gold
    eng.battle_next_turn()
    earned = eng.gold - eng.gold_before
    assert earned == base_reward


# ---------------------------------------------------------------------------
# on_dodge_counter
# ---------------------------------------------------------------------------

def _setup_battle(tmp_save_path, fighter, seed=7):
    random.seed(seed)
    eng = GameEngine(save_path=tmp_save_path)
    eng.fighters = [fighter]
    eng.spawn_boss_enemy()
    eng.start_boss_fight()
    eng.battle_next_turn()  # consume BOSS_INTRO, seed turn 1
    return eng


def test_apply_dodge_counter_retiarius_default(tmp_save_path):
    """Retiarius w/o extra perks: Net Mastery (0.50) must deal damage."""
    f = Fighter(fighter_class="retiarius")
    set_primary(f, strength=100)
    eng = _setup_battle(tmp_save_path, f)
    mgr = eng.battle_mgr
    boss = mgr.state.enemies[0]
    boss.hp = 10**9
    events = []
    mgr._apply_dodge_counter(f, boss, events)
    assert events, "Net Mastery counter must emit an event"
    assert boss.hp < 10**9, "boss must take counter damage"


def test_apply_dodge_counter_riposte_scales_damage(tmp_save_path):
    """Riposte (0.75) deals more damage per swing than Net Mastery (0.50)."""
    f_base = Fighter(fighter_class="retiarius")
    set_primary(f_base, strength=100)
    eng_b = _setup_battle(tmp_save_path, f_base)
    boss_b = eng_b.battle_mgr.state.enemies[0]
    boss_b.hp = 10**9
    eng_b.battle_mgr._apply_dodge_counter(f_base, boss_b, [])
    base_dmg = 10**9 - boss_b.hp

    f_up = Fighter(fighter_class="retiarius")
    set_primary(f_up, strength=100)
    f_up.unlocked_perks.append("ret_riposte")
    eng_u = _setup_battle(tmp_save_path + ".u", f_up)
    boss_u = eng_u.battle_mgr.state.enemies[0]
    boss_u.hp = 10**9
    eng_u.battle_mgr._apply_dodge_counter(f_up, boss_u, [])
    upgrade_dmg = 10**9 - boss_u.hp

    # Riposte = 0.75, base = 0.50 → upgrade ~50% more damage. Allow some
    # slack for int rounding / cached attack value differences.
    assert upgrade_dmg > base_dmg, (
        f"Riposte should out-damage Net Mastery (got {upgrade_dmg} vs {base_dmg})"
    )


def test_no_counter_for_class_without_perk(tmp_save_path):
    """Mercenary has no counter perk — calling the helper is a no-op."""
    f = Fighter(fighter_class="mercenary")
    set_primary(f, strength=100)
    eng = _setup_battle(tmp_save_path, f)
    mgr = eng.battle_mgr
    boss = mgr.state.enemies[0]
    boss.hp = 10**9
    events = []
    mgr._apply_dodge_counter(f, boss, events)
    assert events == [], "no perk → no counter event"
    assert boss.hp == 10**9, "no perk → no damage"


# ---------------------------------------------------------------------------
# bonus_points (mercenary passive Versatile)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("cls,expected", [
    ("mercenary", 4),   # 3 + Versatile 1
    ("medicus", 4),
    ("tank", 3),
])
def test_level_up_pays_class_points_plus_bonus_points(cls, expected):
    f = Fighter(fighter_class=cls)
    before = f.unused_points
    f.level_up()
    assert f.unused_points - before == expected
    assert f.points_per_level == expected
    assert isinstance(f.points_per_level, int)


def test_class_points_per_level_is_base_plus_class_passive():
    import game.models as m
    assert m.FIGHTER_CLASSES["mercenary"]["points_per_level"] == 3
    expected = {cid: 3 for cid in m.FIGHTER_CLASSES}
    expected.update(mercenary=4, medicus=4)
    assert {cid: m.class_points_per_level(cid)
            for cid in m.FIGHTER_CLASSES} == expected
    # An unknown class borrows the default class's base, not its passive.
    assert m.class_points_per_level("no_such_class") == 3


# ---------------------------------------------------------------------------
# damage_bonus_on_low_hp (berserker passive Blood Fury)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("hp_frac,ramp", [
    (1.0, 0.0), (0.55, 0.5), (0.10, 1.0), (0.01, 1.0),
])
def test_low_hp_ramp(hp_frac, ramp):
    from game.battle._manager_stats import _low_hp_ramp
    assert _low_hp_ramp(hp_frac, 0.1) == pytest.approx(ramp)


def _blood_fury_rig(engine, monkeypatch, *extra_effects):
    berserker = probe.fresh_fighter("berserker", strength=100)
    for effect in extra_effects:
        probe.give_effect(monkeypatch, berserker, effect)
    enemy = probe.dummy_enemy()
    mgr = probe.start_arena(engine, [berserker], [enemy])
    probe.fix_rng(monkeypatch, 0.99)
    return berserker, enemy, mgr, mgr._fighter_stats(berserker)


def test_blood_fury_multiplier_tops_out_at_threshold(engine, monkeypatch):
    berserker, _enemy, mgr, stats = _blood_fury_rig(engine, monkeypatch)
    assert stats['low_hp_damage'] == ((0.5, 0.1),)
    berserker.hp = stats['max_hp']
    assert mgr._low_hp_damage_mult(berserker, stats) == 1.0
    berserker.hp = max(1, stats['max_hp'] // 100)
    assert mgr._low_hp_damage_mult(berserker, stats) == pytest.approx(1.5)

    merc = probe.fresh_fighter()
    mgr = probe.start_arena(engine, [merc], [probe.dummy_enemy()])
    merc.hp = 1
    assert mgr._low_hp_damage_mult(merc, mgr._fighter_stats(merc)) == 1.0


def test_blood_fury_raises_main_swing_damage(engine, monkeypatch):
    berserker, enemy, mgr, stats = _blood_fury_rig(engine, monkeypatch)
    full = probe.swing(mgr, enemy)
    berserker.hp = max(1, int(stats['max_hp'] * 0.05))
    low = probe.swing(mgr, enemy)
    assert low > full
    assert low == pytest.approx(full * 1.5, rel=0.02)


def test_blood_fury_raises_dodge_counter(engine, monkeypatch):
    berserker, enemy, mgr, stats = _blood_fury_rig(
        engine, monkeypatch, {"type": "on_dodge_counter", "value": 0.5})

    def counter():
        before = enemy.hp
        mgr._apply_dodge_counter(berserker, enemy, [])
        return before - enemy.hp

    full = counter()
    berserker.hp = 1
    assert counter() == int(stats['attack'] * 0.5 * 1.5) > full


def test_blood_fury_is_reread_for_every_frenzy_swing(engine, monkeypatch):
    from game.battle import SkillState
    from game.battle import _manager_player_attack as pa

    berserker, _enemy, mgr, stats = _blood_fury_rig(engine, monkeypatch)
    seen = []

    def spy(attacker, defender, damage_mult=1.0, **_kw):
        seen.append(damage_mult)
        attacker.hp = max(1, attacker.hp // 2)  # thorns-like HP loss per swing
        return pa.BattleEvent("attack", damage=1), 1, False

    monkeypatch.setattr(pa, "_resolve_attack", spy)
    ss = SkillState({"cooldown": 1})
    ss.extra_attacks = 3
    berserker.hp = stats['max_hp']
    mgr._pa_frenzy_attacks(mgr.state, berserker, ss, 1.0, stats, [])
    assert seen[0] == 1.0
    assert seen == sorted(seen) and seen[-1] > seen[0]


# ---------------------------------------------------------------------------
# atk_per_kill (Expose Weakness +2, Gore Stacks +3)
# ---------------------------------------------------------------------------

def _stacking_killer(engine, monkeypatch, n_victims=3):
    f = probe.fresh_fighter("berserker", strength=100)
    f.unlocked_perks += ["berserk_gore_stacks", "assa_expose_weakness"]
    victims = [probe.dummy_enemy(tier=5, hp=1) for _ in range(n_victims)]
    survivor = probe.dummy_enemy()
    mgr = probe.start_arena(engine, [f], victims + [survivor])
    probe.fix_rng(monkeypatch, 0.99)
    return f, victims, survivor, mgr


def test_atk_per_kill_stacks_per_credited_kill(engine, monkeypatch):
    f, victims, _survivor, mgr = _stacking_killer(engine, monkeypatch)
    base = mgr._fighter_stats(f)['attack']
    assert base == f.attack
    for kills, victim in enumerate(victims, start=1):
        probe.swing(mgr, victim)
        assert victim.hp <= 0
        attack = mgr._fighter_stats(f)['attack']
        assert attack == base + 5 * kills
        assert isinstance(attack, int)
    # Derived stat on the fighter is untouched — stacks are battle-only.
    assert f.attack == base


def test_atk_per_kill_survives_injury_invalidation_and_resets_next_fight(
        engine, monkeypatch):
    f, victims, _survivor, mgr = _stacking_killer(engine, monkeypatch, 1)
    base = mgr._fighter_stats(f)['attack']
    probe.swing(mgr, victims[0])
    mgr._invalidate_fighter_stats(f)
    assert mgr._fighter_stats(f)['attack'] == base + 5
    mgr = probe.start_arena(engine, [f], [probe.dummy_enemy()])
    assert mgr._fighter_stats(f)['attack'] == base


def test_atk_per_kill_counts_counter_kills_not_status_kills(engine, monkeypatch):
    f, victims, _survivor, mgr = _stacking_killer(engine, monkeypatch, 2)
    probe.give_effect(monkeypatch, f, {"type": "on_dodge_counter", "value": 0.5})
    mgr._invalidate_fighter_stats(f)
    base = mgr._fighter_stats(f)['attack']
    mgr._apply_dodge_counter(f, victims[0], [])
    assert victims[0].hp <= 0
    assert mgr._fighter_stats(f)['attack'] == base + 5
    # A DOT / chain-splash death has no killer: paid, but stacks nothing.
    victims[1].hp = 0
    mgr._award_unpaid_kills([])
    assert victims[1]._kill_awarded
    assert mgr._fighter_stats(f)['attack'] == base + 5


# ---------------------------------------------------------------------------
# def_per_hit_taken (Fortified +1/15, Adaptive Combat +1/10)
# ---------------------------------------------------------------------------

def test_def_per_hit_taken_caps_per_source(engine):
    f = probe.fresh_fighter("tank")
    f.unlocked_perks += ["tank_fortified", "merc_adaptive_combat"]
    mgr = probe.start_arena(engine, [f], [probe.dummy_enemy()])
    stats = mgr._fighter_stats(f)
    base = stats['defense']
    gained = []
    for _ in range(30):
        mgr._note_hit_taken(f, stats)
        gained.append(mgr._fighter_stats(f)['defense'] - base)
    assert gained[:10] == [2 * n for n in range(1, 11)]
    assert gained[10:15] == [21, 22, 23, 24, 25]
    assert set(gained[15:]) == {25}
    assert f.defense == base
    mgr._invalidate_fighter_stats(f)
    assert mgr._fighter_stats(f)['defense'] == base + 25


def test_def_per_hit_taken_needs_the_perk(engine):
    f = probe.fresh_fighter()
    mgr = probe.start_arena(engine, [f], [probe.dummy_enemy()])
    stats = mgr._fighter_stats(f)
    mgr._note_hit_taken(f, stats)
    assert mgr._fighter_stats(f)['defense'] == f.defense
    assert not mgr.state.fighter_stacks


def test_only_landed_enemy_hits_stack_defense(engine, monkeypatch):
    f = probe.fresh_fighter("tank")
    f.unlocked_perks.append("tank_fortified")
    enemy = probe.dummy_enemy(tier=10)
    mgr = probe.start_arena(engine, [f], [enemy])
    f.hp = probe.UNKILLABLE_HP
    base = mgr._fighter_stats(f)['defense']
    monkeypatch.setattr(f.__class__, "dodge_chance",
                        property(lambda self: 0.5))
    mgr._invalidate_fighter_stats(f)
    probe.fix_rng(monkeypatch, 0.0)  # every roll under 0.5: dodged
    assert mgr._enemy_attack_strike(enemy, f, []) == 0
    assert mgr._fighter_stats(f)['defense'] == base
    probe.fix_rng(monkeypatch, 0.99)
    first = mgr._enemy_attack_strike(enemy, f, [])
    second = mgr._enemy_attack_strike(enemy, f, [])
    assert mgr._fighter_stats(f)['defense'] == base + 2
    assert 0 < second < first


# ---------------------------------------------------------------------------
# crit_armor_pen (Death Mark 20%)
# ---------------------------------------------------------------------------

def test_crit_armor_pen_applies_to_crits_only(engine, monkeypatch):
    plain = probe.fresh_fighter("assassin", strength=300)
    marked = probe.fresh_fighter("assassin", strength=300)
    marked.unlocked_perks.append("assa_death_mark")
    enemy = probe.dummy_enemy(tier=20, defense=127)
    mgr = probe.start_arena(engine, [plain, marked], [enemy])
    assert mgr._fighter_stats(marked)['crit_armor_pen'] == pytest.approx(0.20)
    from game.battle._resolve import _resolve_attack

    def hit(fighter, crit):
        target = probe.dummy_enemy(tier=20, defense=127)
        probe.fix_rng(monkeypatch, 0.99)
        return _resolve_attack(fighter, target, force_crit=crit,
                               atk_cache=mgr._fighter_stats(fighter))[1]

    assert hit(plain, False) == hit(marked, False)
    assert hit(marked, True) > hit(plain, True)


# ---------------------------------------------------------------------------
# enemy_dodge_reduction (Crippling Snare -10 points of enemy dodge)
# ---------------------------------------------------------------------------

def test_crippling_snare_turns_a_dodge_into_a_hit(engine, monkeypatch):
    snare = probe.fresh_fighter("retiarius", strength=100)
    snare.unlocked_perks.append("ret_crippling_snare")
    plain = probe.fresh_fighter("retiarius", strength=100)
    from game.models import Enemy
    assert Enemy(tier=20).dodge_chance == pytest.approx(0.20)
    for fighter, lands in ((plain, False), (snare, True)):
        enemy = Enemy(tier=20)
        enemy.hp = enemy.max_hp = probe.UNKILLABLE_HP
        mgr = probe.start_arena(engine, [fighter], [enemy], tier=20)
        probe.fix_rng(monkeypatch, 0.15)
        assert (probe.swing(mgr, enemy) > 0) is lands
    assert mgr._fighter_stats(snare)['enemy_dodge_reduction'] == pytest.approx(0.10)


def test_dodge_reduction_floors_at_zero(monkeypatch):
    target = probe.dummy_enemy(dodge=0.05)
    probe.fix_rng(monkeypatch, 0.0)
    assert target.take_damage(100) == 0
    assert target.take_damage(100, dodge_reduction=0.10) > 0


# ---------------------------------------------------------------------------
# status_resist_pct — resistance to hostile boss modifiers
# ---------------------------------------------------------------------------

def _resist_fight(engine, modifiers):
    tank = probe.fresh_fighter("tank")
    tank.unlocked_perks.append("tank_last_stand")
    plain = probe.fresh_fighter("tank")
    stacked = probe.fresh_fighter("tank")
    stacked.unlocked_perks += ["tank_last_stand", "assa_vanish",
                               "ret_crippling_snare", "med_venom_knowledge"]
    mgr, boss = probe.start_boss(engine, [tank, plain, stacked], modifiers)
    return mgr, boss, tank, plain, stacked


def test_status_resist_sums_and_caps(engine):
    from game.constants import STATUS_RESIST_CAP
    mgr, _boss, tank, plain, stacked = _resist_fight(engine, ["thorns"])
    assert mgr._fighter_stats(tank)['status_resist_pct'] == pytest.approx(0.5)
    assert mgr._fighter_stats(plain)['status_resist_pct'] == 0.0
    assert mgr._fighter_stats(stacked)['status_resist_pct'] == STATUS_RESIST_CAP


def test_status_resist_halves_thorns(engine):
    mgr, boss, tank, plain, _ = _resist_fight(engine, ["thorns"])
    tracker = mgr.state.enemy_status[id(boss)]
    reflect = data_loader.boss_modifiers["thorns"]["params"]["reflect_pct"]
    for fighter in (tank, plain):
        fighter.hp = probe.UNKILLABLE_HP
        mgr._mod_handler.on_boss_hit(
            boss, tracker, fighter, 1000,
            resist=mgr._fighter_stats(fighter)['status_resist_pct'])
    assert probe.UNKILLABLE_HP - plain.hp == int(1000 * reflect) == 150
    assert probe.UNKILLABLE_HP - tank.hp == int(1000 * reflect * 0.5) == 75


def test_status_resist_scales_berserk_and_enrage(engine):
    mgr, boss, *_ = _resist_fight(engine, ["berserk", "enrage"])
    handler = mgr._mod_handler
    tracker = mgr.state.enemy_status[id(boss)]
    params = {m: data_loader.boss_modifiers[m]["params"]
              for m in ("berserk", "enrage")}
    per_turn = params["berserk"]["atk_bonus_per_turn_pct"]
    enrage = params["enrage"]["atk_bonus_pct"]
    base = tracker.original_attack

    # Enrage not active (full HP): only the resisted berserk bonus remains.
    assert handler.on_boss_attack_pre(boss, tracker) == {}
    assert handler.on_boss_attack_pre(boss, tracker, resist=0.5) == {}
    for turn in range(1, 5):
        handler.on_turn_start(boss, tracker, turn)
    bonus = per_turn * 4
    assert boss.attack == base + int(base * bonus)
    assert handler.on_boss_attack_pre(boss, tracker) == {}
    assert handler.on_boss_attack_pre(boss, tracker, resist=0.5) == {
        "attack": base + int(base * bonus * 0.5)}

    # Enrage active: built on top of the (resisted) berserk ATK.
    boss.hp = boss.max_hp // 4
    assert handler.on_boss_attack_pre(boss, tracker)["attack"] == \
        int(boss.attack * (1 + enrage))
    assert handler.on_boss_attack_pre(boss, tracker, resist=0.5)["attack"] == \
        int((base + int(base * bonus * 0.5)) * (1 + enrage * 0.5))


def test_resisting_target_takes_less_and_boss_attack_is_restored(
        engine, monkeypatch):
    mgr, boss, tank, plain, _ = _resist_fight(engine, ["enrage"])
    # Last Stand carries no DEF or damage reduction of its own, so the
    # resistance is the only difference between the two tanks.
    for key in ('defense', 'damage_reduction', 'dodge_chance'):
        assert mgr._fighter_stats(tank)[key] == mgr._fighter_stats(plain)[key]
    boss.hp = boss.max_hp // 4
    base_attack = boss.attack
    probe.fix_rng(monkeypatch, 0.99)
    taken = {}
    for fighter in (tank, plain):
        fighter.hp = probe.UNKILLABLE_HP
        taken[id(fighter)] = mgr._enemy_attack_strike(boss, fighter, [])
        assert boss.attack == base_attack
    assert 0 < taken[id(tank)] < taken[id(plain)]
