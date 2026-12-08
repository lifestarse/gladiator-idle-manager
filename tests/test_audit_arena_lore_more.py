# Build: 1
"""Regression tests for the arena / lore / more-screen audit (engine side,
no Kivy window needed).

- boss fight on a non-boss / dead staged enemy re-stages a real boss
- a killed boss never leaks into the next (scripted) arena battle
- attack events carry unit identities (names repeat within a wave)
- leaderboard auto-submit by win interval, not `wins % 10`
- load(data=...) reports failure; a good external load clears _load_failed
- cloud upload refuses an empty snapshot; sync status is localized
- an older save snapshot never lands over a newer one
- rename limits + Identity Scroll refused without diamonds
"""
import json
import os
import random

import pytest

from game.constants import (FIGHTER_NAME_MAX_LEN, RENAME_COST_DIAMONDS,
                            SCORE_SUBMIT_WIN_INTERVAL)
from game.models import Fighter


def _squad(engine, n=3):
    engine.fighters = [Fighter(fighter_class="mercenary") for _ in range(n)]


# ---------- boss mode -------------------------------------------------------

def test_boss_fight_restages_boss_when_common_wave_is_staged(engine):
    """Boss mode survives a permadeath reset / load on the screen, but those
    re-spawn a common wave. Fighting it must not count as a boss fight."""
    _squad(engine, 1)
    engine._spawn_enemy()
    assert not getattr(engine.current_enemy, "is_boss", False)
    engine.start_boss_fight()
    state = engine.battle_mgr.state
    assert state.is_boss_fight
    assert all(getattr(e, "is_boss", False) for e in state.enemies)


def test_boss_fight_restages_boss_when_staged_boss_is_dead(engine):
    _squad(engine, 1)
    engine.spawn_boss_enemy()
    dead = engine.current_enemy
    dead.hp = 0
    engine.start_boss_fight()
    boss = engine.battle_mgr.state.enemies[0]
    assert boss is not dead and boss.hp > 0 and boss.is_boss


def test_killed_boss_does_not_leak_into_scripted_battle(engine):
    """ON_BATTLE_END → start_arena_battle runs before the arena re-spawns
    the preview; the dead boss must not make that a second boss win."""
    from game.scripting import builtins
    random.seed(3)
    _squad(engine, 3)
    engine.spawn_boss_enemy()
    engine.current_enemy.hp = 1
    engine.start_boss_fight()
    outer = engine.battle_mgr.state
    engine.battle_skip()
    assert outer.is_boss_fight and outer.phase.name == "VICTORY"
    tier_after_boss = engine.arena_tier
    assert not engine.preview_is_stage_owned()

    builtins._start_arena_battle(engine)
    inner = engine.battle_mgr.state
    assert inner is not outer
    assert not inner.is_boss_fight
    assert all(e.hp > 0 or not getattr(e, "is_boss", False)
               for e in inner.enemies)
    assert engine.arena_tier == tier_after_boss


def test_auto_battle_drops_dead_preview_enemies(engine):
    _squad(engine, 2)
    engine.spawn_boss_enemy()
    engine.current_enemy.hp = 0
    engine.start_auto_battle()
    state = engine.battle_mgr.state
    assert not state.is_boss_fight
    assert all(e.hp > 0 for e in state.enemies)


# ---------- unit identity on events -----------------------------------------

def test_attack_events_carry_unit_identity():
    from game.battle._resolve import _resolve_attack
    from game.models import Enemy
    random.seed(1)
    attacker = Fighter(fighter_class="mercenary")
    defender = Enemy(tier=1)
    ev, _actual, _crit = _resolve_attack(attacker, defender)
    assert ev.attacker_uid == id(attacker)
    assert ev.defender_uid == id(defender)


# ---------- leaderboard cadence ---------------------------------------------

def test_scores_submit_after_interval_regardless_of_wave_size(engine, monkeypatch):
    calls = []
    monkeypatch.setattr(type(engine), "submit_scores",
                        lambda self: (calls.append(self.total_wins),
                                      setattr(self, "_scores_submitted_at_wins",
                                              self.total_wins)))
    engine.total_wins = 0
    engine._scores_submitted_at_wins = 0
    # Waves of 3 never land on a multiple of 10 until 30 — the old check
    # would have skipped 9, 12, ... entirely.
    for _ in range(4):
        engine.total_wins += 3
        engine.maybe_submit_scores()
    assert calls == [12]
    assert SCORE_SUBMIT_WIN_INTERVAL == 10


# ---------- load / cloud safety ---------------------------------------------

def test_external_load_reports_failure_and_success(engine):
    assert engine.load(data={"fighters": "not-a-list"}) is False
    assert engine._load_failed is True
    assert engine.save() == {}
    good = {"gold": 777, "fighters": [Fighter(fighter_class="mercenary").to_dict()]}
    assert engine.load(data=good) is True
    # A fully applied external save is the state now — saving resumes.
    assert engine._load_failed is False
    assert engine.save().get("gold") == 777


def test_cloud_upload_refuses_empty_snapshot(monkeypatch):
    from game.cloud_save._core import CloudSaveManager
    mgr = CloudSaveManager()
    mgr._initialized = True
    mgr._token = "tok"
    started = []
    import game.cloud_save.cloudiomixin as io_mod
    monkeypatch.setattr(io_mod.threading, "Thread",
                        lambda *a, **k: started.append(k) or pytest.fail("uploaded"))
    results = []
    mgr.upload_save({}, lambda ok, msg: results.append(ok))
    assert results == [False]
    assert not started


def test_cloud_status_is_a_localized_key():
    from game.cloud_save._core import CloudSaveManager
    from game.localization import t
    mgr = CloudSaveManager()
    assert mgr.status_text() == ""
    mgr._set_status("cloud_failed", reason="x")
    assert mgr.status_text() == t("cloud_failed", reason="x")


# ---------- save ordering ---------------------------------------------------

def test_stale_snapshot_never_overwrites_newer(engine):
    old = {"gold": 1}
    new = {"gold": 2}
    old_seq = engine._next_save_seq()
    new_seq = engine._next_save_seq()
    assert engine._persist_snapshot(new, new_seq) is True
    assert engine._persist_snapshot(old, old_seq) is False
    with open(engine.SAVE_PATH, encoding="utf-8") as fh:
        assert json.load(fh)["gold"] == 2


def test_sync_save_wins_over_older_pending_async(engine):
    """save_async snapshot taken first, sync save() after: the async worker
    must not publish its older snapshot over the newer one."""
    engine.gold = 10
    data_old = engine._build_save_data()
    seq_old = engine._next_save_seq()
    engine.gold = 20
    engine.save()
    assert engine._persist_snapshot(data_old, seq_old) is False
    with open(engine.SAVE_PATH, encoding="utf-8") as fh:
        assert json.load(fh)["gold"] == 20
    assert not os.path.exists(engine.SAVE_PATH + ".tmp")


# ---------- rename ----------------------------------------------------------

def test_rename_rejects_overlong_name(engine):
    _squad(engine, 1)
    engine.diamonds = RENAME_COST_DIAMONDS
    res = engine.rename_fighter(0, "x" * (FIGHTER_NAME_MAX_LEN + 1))
    assert not res.ok and res.code == "invalid"
    assert engine.diamonds == RENAME_COST_DIAMONDS
    assert engine.rename_fighter(0, "x" * FIGHTER_NAME_MAX_LEN).ok


def test_identity_scroll_refused_without_diamonds(engine):
    engine.diamonds = RENAME_COST_DIAMONDS - 1
    res = engine.buy_diamond_item("name_change")
    assert not res.ok and res.code == "not_enough_diamonds" and res.message
    engine.diamonds = RENAME_COST_DIAMONDS
    assert engine.buy_diamond_item("name_change").code == "name_change"
