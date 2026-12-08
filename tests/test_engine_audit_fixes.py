# Build: 3
"""Regression tests for the 2026-12 engine audit fixes (engine#0..#10 and
related findings): save write serialization, phantom battle results,
permadeath across reloads, transient state on load, healing charges,
deferred on_battle_end scripts, lore unlocks, migration and load fallback.
"""
import json
import os
import threading

import pytest

from game.constants import FATIGUE_MAX, PLAYER_MAX_LEVEL, STARTING_GOLD


def _loaded(engine):
    engine.load()          # fresh game: one starter fighter, enemy spawned
    return engine


def _win_one_battle(engine):
    """Resolve one arena battle the player is guaranteed to win."""
    for f in engine.fighters:
        f.base_attack = 100_000
        f.base_hp = 100_000
        f.hp = f.max_hp
    engine._spawn_enemy()
    engine.start_auto_battle()
    engine.battle_skip()
    assert engine.battle_mgr.state.phase.name == "VICTORY"


# ---------- engine#1: no phantom battle results ----------

def test_battle_skip_without_active_battle_awards_nothing(engine):
    _loaded(engine)
    _win_one_battle(engine)
    xp, kills, logs = engine.player_xp, engine.run_kills, len(engine.battle_log)
    for f in engine.fighters:
        f.fatigue = FATIGUE_MAX            # nobody available any more
    for _ in range(3):
        engine.start_auto_battle()         # "No fighters available"
        assert engine.battle_skip() == []
        assert engine.battle_next_turn() == []
    assert (engine.player_xp, engine.run_kills, len(engine.battle_log)) == (xp, kills, logs)


# ---------- engine#2 / lens-state-save-threads#1: permadeath survives reload ----------

def _lost_run_save(engine):
    _loaded(engine)
    engine.gold = 5000
    engine.arena_tier = 5
    engine.inventory.append({"id": "junk", "name": "Junk"})
    for f in engine.fighters:
        f.alive = False
    engine._pending_reset = True
    engine.save()


def _reload(engine):
    from game.engine import GameEngine
    eng = GameEngine(save_path=engine.SAVE_PATH)
    eng.load()
    return eng


def test_reload_on_defeat_screen_completes_the_reset(engine):
    _lost_run_save(engine)
    eng = _reload(engine)
    assert eng.gold == STARTING_GOLD
    assert eng.arena_tier == 1
    assert eng.inventory == []
    assert eng.total_runs == 1
    assert eng.run_number == 2
    assert eng.best_record_tier == 5
    assert [f.alive for f in eng.fighters] == [True]
    assert eng.pending_reset is False


def test_all_dead_roster_without_flag_is_reset_too(engine):
    _lost_run_save(engine)
    with open(engine.SAVE_PATH, encoding="utf-8") as f:
        data = json.load(f)
    data.pop("pending_reset")              # save from an older build
    with open(engine.SAVE_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f)
    eng = _reload(engine)
    assert eng.gold == STARTING_GOLD and eng.total_runs == 1


def test_free_hire_during_pending_reset_does_not_dodge_it(engine):
    _lost_run_save(engine)
    engine.hire_gladiator()                # free while the roster is dead
    engine.save()
    eng = _reload(engine)
    assert eng.gold == STARTING_GOLD and eng.arena_tier == 1


# ---------- engine#3 / lens-state-save-threads#7: stale transient state ----------

def test_diamond_revive_clears_pending_reset(engine):
    _loaded(engine)
    engine.fighters[0].alive = False
    engine._pending_reset = True
    engine.diamonds = 1000
    assert engine.buy_diamond_item("revive_token").ok
    assert engine.pending_reset is False


def test_external_load_drops_revenge_and_pending_reset(engine):
    _loaded(engine)
    engine.arena_tier = 25
    engine._spawn_enemy()
    stale = list(engine.preview_enemies)
    engine._revenge_common = stale
    engine._pending_reset = True
    cloud = dict(engine._build_save_data(), arena_tier=2)
    engine.load(data=cloud)
    assert engine.pending_reset is False
    assert engine._revenge_common == []
    assert not any(e in stale for e in engine.preview_enemies)


# ---------- engine#5: expedition vs. running battle ----------

def test_battle_participant_cannot_leave_on_expedition(engine):
    from game.engine._shared import _m
    _loaded(engine)
    engine._spawn_enemy()
    engine.start_auto_battle()
    assert engine.battle_active
    exp = min(_m.EXPEDITIONS, key=lambda e: e["min_level"])
    res = engine.send_on_expedition(0, exp["id"])
    assert not res.ok and res.code == "in_battle"
    assert engine.fighters[0].on_expedition is False


# ---------- engine#6: T15 record in the first run ----------

def test_first_run_has_a_start_time(engine):
    _loaded(engine)
    assert engine.run_start_time > 0
    engine.arena_tier = 15
    engine.check_t15_clear()
    assert engine.pending_notifications, "new T15 record toast expected"


# ---------- engine#7 / lens-duplication#4: healing never eats gold for nothing ----------

def test_partial_heal_that_buys_no_hp_charges_nothing(engine):
    _loaded(engine)
    f = engine.fighters[0]
    engine.arena_tier = 40
    f.hp = 1
    engine.gold = 3
    assert engine.heal_all_hp() == (0, 0)
    assert engine.gold == 3 and f.hp == 1


def test_partial_heal_charges_only_the_hp_it_restores(engine):
    _loaded(engine)
    f = engine.fighters[0]
    engine.arena_tier = 10
    f.hp = 1
    engine.gold = engine.get_hp_heal_cost() - 1
    healed, spent = engine.heal_all_hp()
    assert healed == 1 and 1 < f.hp < f.max_hp
    assert spent == engine._gold_for_hp(f.hp - 1)
    assert engine.gold >= 0


# ---------- engine#10: expedition deaths go through handle_fighter_death ----------

def test_expedition_death_uses_the_shared_death_path(engine, monkeypatch):
    from game.engine._shared import _m
    _loaded(engine)
    f = engine.fighters[0]
    seen = []
    real = engine.handle_fighter_death
    monkeypatch.setattr(engine, "handle_fighter_death",
                        lambda fi: seen.append(fi) or real(fi))
    exp = max(_m.EXPEDITIONS, key=lambda e: e["danger"])
    f.on_expedition, f.expedition_id, f.expedition_end = True, exp["id"], 0.0
    monkeypatch.setattr("random.random", lambda: 0.0)   # danger roll hits
    engine.check_expeditions()
    assert seen == [f]


# ---------- lens-duplication#5: diamond injury cure counts ----------

def test_diamond_injury_cure_counts_toward_achievements(engine):
    from game.data_loader import data_loader
    _loaded(engine)
    f = engine.fighters[0]
    f.injuries = [{"id": data_loader.pick_random_injury(set())}]
    engine.diamonds = 1000
    before = engine.total_injuries_healed
    assert engine.buy_diamond_item("heal_all_injuries_diamond").ok
    assert engine.total_injuries_healed == before + 1
    assert engine._ach_dirty


def test_diamond_shop_quotes_what_purchase_charges(engine):
    _loaded(engine)
    engine.fighters[0].alive = False
    engine.diamonds = 10_000
    quoted = next(i for i in engine.get_diamond_shop() if i["id"] == "revive_token")["cost"]
    engine.buy_diamond_item("revive_token")
    assert engine.diamonds == 10_000 - quoted


# ---------- lens-cycles#1: on_battle_end scripts leave the battle call stack ----------

def test_battle_end_scripts_run_on_next_tick_not_inside_the_battle(engine):
    from game.scripting import Program, Trigger, Assign, BinOp, Const, GlobalVar
    _loaded(engine)
    engine.player_level = PLAYER_MAX_LEVEL  # scripts are level-gated
    engine.scripts.programs.clear()
    engine.scripts.add_program(Program(
        name="count", trigger=Trigger.ON_BATTLE_END,
        body=[Assign("global", "n", BinOp("+", GlobalVar("n"), Const(1)))],
        g_var_init={"n": 0},
    ))
    _win_one_battle(engine)
    assert engine.scripts.g_vars.get("n", 0) == 0
    engine.idle_tick(0.0)
    assert engine.scripts.g_vars["n"] == 1
    engine.idle_tick(0.0)
    assert engine.scripts.g_vars["n"] == 1


def test_battle_started_by_on_battle_end_script_does_not_requeue(engine):
    """farm to 500k: one UI battle buys exactly one scripted battle, not a
    self-sustaining chain of one battle per idle_tick."""
    from game.scripting import templates
    _loaded(engine)
    engine.player_level = PLAYER_MAX_LEVEL  # scripts are level-gated
    engine.scripts.programs.clear()
    prog = templates._t_farm_to_500k()
    prog.enabled = True
    engine.scripts.add_program(prog)
    _win_one_battle(engine)
    battles_after_ui = len(engine.battle_log)
    for _ in range(6):
        for f in engine.fighters:
            f.fatigue = 0
            f.hp = f.max_hp
        engine.idle_tick(0.0)
    assert len(engine.battle_log) == battles_after_ui + 1
    assert engine._battle_end_scripts_pending is False


# ---------- lens-cycles#3: load stops the background script ----------

def test_load_cancels_and_waits_for_background_script(engine, monkeypatch):
    calls = []
    _loaded(engine)
    running = engine.scripts
    monkeypatch.setattr(running, "cancel_async",
                        lambda: calls.append("cancel") or True)
    monkeypatch.setattr(running, "join_async",
                        lambda timeout: calls.append(("join", timeout)) or True)
    engine.load(data=engine._build_save_data())
    assert calls[0] == "cancel" and calls[1][0] == "join"
    assert engine.scripts is not running


# ---------- engine#4 / lens-dead-code#2: lore unlocks ----------

def test_lore_entries_unlock_from_their_conditions(engine):
    _loaded(engine)
    assert engine.lore_unlocked == []
    engine.arena_tier = 10
    engine.check_achievements()
    assert engine.lore_unlocked, "tier_gte lore entries must unlock"
    count = len(engine.lore_unlocked)
    engine.check_achievements()
    assert len(engine.lore_unlocked) == count


# ---------- lens-duplication#2: quest toast name ----------

def test_quest_display_name_prefers_ui_string_and_falls_back():
    from game.localization import t
    from game.story import STORY_CHAPTERS, quest_display_name
    quest = STORY_CHAPTERS[0]["quests"][0]
    assert quest_display_name(quest) == t(f"qst_{quest['id']}_name")
    assert quest_display_name({"id": "no_such_quest", "name": "Literal"}) == "Literal"


# ---------- lens-state-save-threads#11: snapshot owns its collections ----------

def test_snapshot_copies_mutable_collections(engine):
    _loaded(engine)
    data = engine._build_save_data()
    for key in ("achievements_unlocked", "quests_completed", "tutorial_shown",
                "completed_expedition_ids", "lore_unlocked"):
        assert data[key] is not getattr(engine, key), key
    assert data["shards"] is not engine.shards


# ---------- engine#0: one writer at a time ----------

def test_concurrent_writers_never_publish_a_torn_save(engine):
    _loaded(engine)
    big = engine._build_save_data()
    big["battle_log"] = [{"log": ["x" * 200] * 200} for _ in range(20)]
    errors = []

    def writer():
        for _ in range(10):
            try:
                engine._write_save_to_disk(big)
            except OSError as e:        # FileNotFoundError on a lost tmp race
                errors.append(e)

    threads = [threading.Thread(target=writer) for _ in range(3)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert errors == []
    with open(engine.SAVE_PATH, encoding="utf-8") as f:
        assert json.load(f)["gold"] == big["gold"]
    with open(engine.SAVE_PATH + ".bak", encoding="utf-8") as f:
        json.load(f)


# ---------- tests-quality#1 / lens-complexity#1: no half-applied load ----------

def test_unapplicable_primary_falls_back_to_bak(tmp_save_path):
    from game.engine import GameEngine
    with open(tmp_save_path, "w", encoding="utf-8") as f:
        json.dump({"gold": 777, "arena_tier": 9, "fighters": "not-a-list"}, f)
    with open(tmp_save_path + ".bak", "w", encoding="utf-8") as f:
        json.dump({"gold": 555, "arena_tier": 3}, f)
    eng = GameEngine(save_path=tmp_save_path)
    eng.load()
    assert (eng.gold, eng.arena_tier) == (555, 3)
    assert os.path.exists(tmp_save_path + ".corrupt")
    assert eng._load_failed is False


def test_unapplicable_save_without_backup_starts_truly_fresh(tmp_save_path):
    from game.engine import GameEngine
    with open(tmp_save_path, "w", encoding="utf-8") as f:
        json.dump({"gold": 777, "arena_tier": 9, "active_fighter_idx": 5,
                   "fighters": "not-a-list"}, f)
    eng = GameEngine(save_path=tmp_save_path)
    eng.load()
    assert eng.gold == STARTING_GOLD
    assert eng.arena_tier == 1
    assert eng.active_fighter_idx == 0
    assert [f.name for f in eng.fighters] == ["Vorn"]
    assert eng._load_failed is False


def test_failed_external_load_rolls_back_to_previous_state(engine):
    _loaded(engine)
    engine.gold = 4242
    engine.arena_tier = 7
    engine.last_saved_at = 123.0
    engine.load(data={"gold": 1, "arena_tier": 30, "fighters": "not-a-list"})
    assert (engine.gold, engine.arena_tier) == (4242, 7)
    assert engine.last_saved_at == 123.0
    assert engine._load_failed is True
