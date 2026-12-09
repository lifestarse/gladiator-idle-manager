# Build: 3
"""Regression tests for the battle / passives / progress audit fixes.

* enemy ATK/DEF modifiers (berserk, weaken, corruption) are derived in one
  place and undone when a fight ends without a victory, so revenge enemies
  don't carry this fight's stacks or debuffs into the next one;
* boss shield counts turns, not hits (handler and a real do_turn fight);
* Frenzy bonus swings go through the same post-hit tail as the main swing;
* wins / total_wins count battles, total_kills counts enemies;
* skip-mode stalemate guard;
* *_upgrade perks don't swallow item passives;
* achievements: chapter thresholds, relic slot, fallback built from data.
"""
import pytest

from game.battle import BattleState, BossModifierHandler, EnemyStatusTracker
from game.battle._enchantments import _init_enemy_status, _trigger_enchantment
from game.models import Enemy, Fighter
from tests._fighter_state import add_primary


def _modifier_defs():
    from game.data_loader import data_loader
    return data_loader.boss_modifiers


def _boss(engine, modifiers):
    engine.spawn_boss_enemy()
    boss = engine.current_enemy
    boss.modifiers = list(modifiers)
    return boss


# --- enemy stat modifiers ---------------------------------------------------

def test_berserk_keeps_an_active_weaken_applied(engine):
    boss = _boss(engine, ["berserk"])
    state = BattleState()
    state.enemies = [boss]
    _init_enemy_status(state, boss)
    tracker = state.enemy_status[id(boss)]
    base = tracker.original_attack

    _trigger_enchantment(state, boss, "weaken",
                         {"effect": "atk_reduction", "reduction_pct": 0.25,
                          "debuff_turns": 4})
    handler = BossModifierHandler(_modifier_defs())
    handler.on_turn_start(boss, tracker, 2)

    bonus_pct = _modifier_defs()["berserk"]["params"]["atk_bonus_per_turn_pct"]
    expected = int((base + int(base * bonus_pct)) * (1 - 0.25))
    assert boss.attack == expected
    assert boss.attack < base + int(base * bonus_pct)


def test_tracker_restore_returns_battle_start_stats():
    enemy = Enemy(tier=3)
    atk, dfn = enemy.attack, enemy.defense
    tracker = EnemyStatusTracker(atk, dfn)
    tracker.atk_bonus_pct = 0.5
    tracker.def_debuff_pct = 0.3
    tracker.apply_stats(enemy)
    assert enemy.attack != atk and enemy.defense != dfn
    tracker.restore_stats(enemy)
    assert (enemy.attack, enemy.defense) == (atk, dfn)


def test_cancelled_fight_returns_boss_base_attack(engine):
    engine.fighters.append(Fighter(fighter_class="mercenary"))
    boss = _boss(engine, ["berserk"])
    base_atk, base_def = boss.attack, boss.defense
    engine.start_boss_fight()
    for _ in range(4):
        engine.battle_next_turn()
        if not engine.battle_active:
            break
    if engine.battle_active:
        assert engine.stop_auto_battle()
    assert (boss.attack, boss.defense) == (base_atk, base_def)


def test_lost_fight_sends_boss_to_revenge_with_base_attack(engine):
    weakling = Fighter(fighter_class="mercenary")
    engine.fighters.append(weakling)
    engine.arena_tier = 15
    boss = _boss(engine, ["berserk"])
    base_atk = boss.attack
    engine.start_boss_fight()
    weakling.hp = 1
    engine.battle_skip()
    assert engine.battle_mgr.state.phase.name == "DEFEAT"
    assert boss in engine._revenge_boss
    assert boss.attack == base_atk


# --- shield -----------------------------------------------------------------

def test_shield_covers_every_hit_of_its_turns():
    defs = _modifier_defs()
    turns = defs["shield"]["params"]["duration_turns"]
    handler = BossModifierHandler(defs)
    boss = Enemy(tier=12)
    boss.modifiers = ["shield"]
    tracker = EnemyStatusTracker(boss.attack, boss.defense)
    hits_per_turn = 20

    def turn_hits():
        absorbed = 0
        for _ in range(hits_per_turn):
            boss.hp = boss.max_hp // 2
            handler.on_boss_hit(boss, tracker, None, 100)
            absorbed += boss.hp > boss.max_hp // 2
        return absorbed

    for turn in range(1, turns + 1):
        handler.on_turn_start(boss, tracker, turn)
        assert turn_hits() == hits_per_turn, f"turn {turn} not fully shielded"
    handler.on_turn_start(boss, tracker, turns + 1)
    assert turn_hits() == 0


def _template_matcher(key, *placeholders):
    """True for messages rendered from `key`, in whatever language is set."""
    from game.localization import t
    sentinel = "\x00"
    frags = [frag for frag in
             t(key, **{p: sentinel for p in placeholders}).split(sentinel)
             if frag.strip()]
    assert frags, f"template {key!r} has no literal text to match on"
    return lambda message: all(frag in message for frag in frags)


def test_shield_lasts_duration_turns_of_a_real_fight(engine):
    """Through BattleManager.do_turn, not the handler alone: the shield must
    absorb every landed hit of the first duration_turns COMBAT turns,
    shatter at the start of the next one and absorb nothing after — the
    phase order of a real turn (status tick before attacks) included."""
    import random

    turns = _modifier_defs()["shield"]["params"]["duration_turns"]
    random.seed(1)
    engine.arena_tier = 6
    squad = []
    for _ in range(3):
        f = Fighter(fighter_class="mercenary")
        add_primary(f, strength=30, vitality=30)
        f.hp = f.max_hp
        squad.append(f)
    engine.fighters[:] = squad
    boss = _boss(engine, ["shield"])
    boss.hp = boss.max_hp = 10 ** 9  # no killing blow: it would skip on_boss_hit
    engine.preview_enemies[:] = [boss]
    mgr = engine.battle_mgr
    mgr.start_boss_fight()

    is_absorb = _template_matcher("boss_shield_absorb", "dmg", "left")
    is_shatter = _template_matcher("boss_shield_shatter", "dmg")
    combat_turns = []   # (landed hits on the boss, absorbs, shatters)
    for _ in range(turns + 4):
        events, _result = mgr.do_turn()
        landed = sum(1 for e in events if e.event_type == "attack"
                     and e.defender == boss.name and e.damage > 0)
        if not landed:
            continue  # the boss-intro step: no swings yet
        combat_turns.append((
            landed,
            sum(1 for e in events if is_absorb(e.message)),
            sum(1 for e in events if is_shatter(e.message)),
        ))

    assert len(combat_turns) >= turns + 2
    for n, (landed, absorbs, shatters) in enumerate(combat_turns[:turns], 1):
        assert absorbs == landed, f"combat turn {n}: {absorbs}/{landed} absorbed"
        assert shatters == 0
    _landed, absorbs, shatters = combat_turns[turns]
    assert (absorbs, shatters) == (0, 1), "shield must shatter on turn N+1"
    assert all(a == s == 0 for _l, a, s in combat_turns[turns + 1:])


# --- frenzy -----------------------------------------------------------------

def test_frenzy_swings_trigger_boss_on_hit(engine, monkeypatch):
    from game.battle import _manager_player_attack as pa
    from game.battle import SkillState

    fighter = Fighter(fighter_class="mercenary")
    fighter.hp = fighter.max_hp
    engine.fighters.append(fighter)
    boss = _boss(engine, ["thorns"])
    boss.hp = boss.max_hp = 10_000_000
    engine.start_boss_fight()
    mgr = engine.battle_mgr

    def fixed_hit(attacker, defender, **_kw):
        defender.hp -= 10
        return pa.BattleEvent("attack", damage=10), 10, False
    monkeypatch.setattr(pa, "_resolve_attack", fixed_hit)

    ss = SkillState({"cooldown": 1})
    ss.extra_attacks = 3
    events = []
    mgr._pa_frenzy_attacks(mgr.state, fighter, ss, 1.0,
                           mgr._fighter_stats(fighter), events)
    thorns = [e for e in events if e.event_type == "status"
              and e.defender == fighter.name]
    assert len(thorns) == 3
    assert ss.extra_attacks == 0


# --- wins / kills -----------------------------------------------------------

def test_victory_counts_one_battle_and_every_kill(engine):
    mgr = engine.battle_mgr
    mgr.state = BattleState()
    enemies = [Enemy(tier=1) for _ in range(3)]
    for e in enemies:
        e.hp = 0
        e._kill_awarded = True
    mgr.state.enemies = enemies
    engine.wins = engine.total_wins = engine.total_kills = 0
    mgr._declare_victory([])
    assert (engine.wins, engine.total_wins, engine.total_kills) == (1, 1, 3)


def test_legacy_save_seeds_total_kills_from_total_wins(engine):
    engine._applysave_run_state({"total_wins": 40})
    assert engine.total_kills == 40
    engine._applysave_run_state({"total_wins": 40, "total_kills": 90})
    assert engine.total_kills == 90


# --- skip-mode stalemate ----------------------------------------------------

def test_skip_stalemate_is_forced_to_defeat(engine, monkeypatch):
    from game.battle._manager import BattleManager
    from game.constants import SKIP_BATTLE_STALEMATE_TURNS

    engine.fighters.append(Fighter(fighter_class="mercenary"))
    engine._spawn_enemy()
    engine.start_auto_battle()

    def no_progress_turn(self):
        self.state.turn_number += 1
        return []
    monkeypatch.setattr(BattleManager, "_do_turn_events", no_progress_turn)

    _events, result = engine.battle_mgr.do_full_battle()
    assert result.outcome == "defeat"
    assert result.turn_number <= SKIP_BATTLE_STALEMATE_TURNS + 2


# --- perk upgrades vs item passives ------------------------------------------

def _item_with_static(kind):
    from game.passives import COMPILED_PASSIVES
    import game.models as m
    by_id = {i["id"]: i for i in m.ALL_FORGE_ITEMS}
    for item_id, specs in COMPILED_PASSIVES.items():
        for spec in specs:
            if spec.kind == kind and spec.index == 0 and item_id in by_id:
                item = dict(by_id[item_id])
                item["upgrade_level"] = 10
                return item, spec.params["value"]
    pytest.skip(f"no forge item carries {kind}#0")


def test_upgrade_perk_keeps_item_passive(engine):
    item, value = _item_with_static("on_dodge_counter")
    f = Fighter(fighter_class="retiarius")
    f.equipment[item["slot"]] = item
    assert f.get_perk_effects("on_dodge_counter") == pytest.approx(0.50 + value)
    f.unlocked_perks.append("ret_riposte")
    assert f.get_perk_effects("on_dodge_counter") == pytest.approx(0.75 + value)


def test_compiled_spec_index_matches_key(engine):
    from game.passives import COMPILED_PASSIVES
    from game.constants import PASSIVE_KEY_SEPARATOR
    specs = [s for group in COMPILED_PASSIVES.values() for s in group]
    assert specs
    for spec in specs:
        assert spec.index == int(spec.key.rpartition(PASSIVE_KEY_SEPARATOR)[2])


# --- achievements -------------------------------------------------------------

def _ach(achievements, ach_id):
    return next(a for a in achievements if a["id"] == ach_id)


def test_chapter_achievements_fire_on_their_own_chapter(engine):
    import game.achievements as am
    engine.story_chapter = 1  # chapter I completed
    assert _ach(am.ACHIEVEMENTS, "ch1_complete")["check"](engine)
    assert not _ach(am.ACHIEVEMENTS, "ch3_complete")["check"](engine)
    engine.story_chapter = 3
    assert _ach(am.ACHIEVEMENTS, "ch3_complete")["check"](engine)


def test_legendary_relic_counts_for_legendary_wielder(engine):
    import game.achievements as am
    from game.data_loader import data_loader
    relic = next(r for r in data_loader.relics if r.get("rarity") == "legendary")
    f = Fighter(fighter_class="mercenary")
    f.equipment["relic"] = dict(relic)
    engine.fighters.append(f)
    assert _ach(am.ACHIEVEMENTS, "legendary_equip")["check"](engine)


def test_fallback_achievements_use_the_json_rules(engine):
    import game.achievements as am
    fallback = am.build_achievements_from_json(am._FALLBACK_ACHIEVEMENTS_DATA)
    assert len(fallback) == len(am._FALLBACK_ACHIEVEMENTS_DATA)
    engine.wins = 0          # per-run counter reset by a roguelike reset
    engine.total_wins = 1    # lifetime counter survives it
    assert _ach(fallback, "first_blood")["check"](engine)
