# Build: 4
"""Regression tests for the scripting-core audit (2026-12).

Each test names the audit finding it pins.
"""
from __future__ import annotations
import json
import threading
from pathlib import Path

import pytest

from game.scripting import labels as L
from game.scripting.ast_nodes import (
    Program, Trigger, Action, Assign, BinOp, Const, ForEach, GlobalVar, If,
    LocalVar, While, EngineField, UnaryOp,
)
from game.scripting.builtins import BUILTIN_ACTIONS
from game.scripting.interpreter import Interpreter, ScriptError
from game.scripting.interpreterevalmixin import MAX_INT_BITS, MAX_STR_LEN
from game.scripting.manager import ScriptManager
from game.scripting.managerasyncmixin import _has_action_inside_loop
from game.scripting.managerpersistmixin import SEEDED_TEMPLATE_IDS
from game.scripting.templates import template_by_id

REPO_ROOT = Path(__file__).resolve().parents[1]


def _start_arena(engine):
    BUILTIN_ACTIONS["start_arena_battle"]["fn"](engine)


@pytest.fixture
def loaded_engine(engine):
    engine.load()
    return engine


# ---------- scripting-core#0: a beaten boss is not fought again ----------

def test_dead_staged_boss_is_not_refought_by_script(loaded_engine):
    e = loaded_engine
    e.spawn_boss_enemy()
    e.current_enemy.hp = 0  # what a scripted boss victory leaves behind
    tier, bosses = e.arena_tier, e.bosses_killed
    for _ in range(3):
        _start_arena(e)
    assert e.arena_tier == tier
    assert e.bosses_killed == bosses
    assert not any(entry["boss"] for entry in e.battle_log)


def test_has_staged_boss_requires_live_boss(loaded_engine):
    e = loaded_engine
    e.spawn_boss_enemy()
    assert e.has_staged_boss()
    e.current_enemy.hp = 0
    assert not e.has_staged_boss()


def test_start_boss_fight_restages_a_beaten_boss(loaded_engine):
    e = loaded_engine
    e.spawn_boss_enemy()
    dead = e.current_enemy
    dead.hp = 0
    e.start_boss_fight()
    boss = e.battle_mgr.state.enemies[0]
    assert boss is not dead
    assert boss.is_boss and boss.hp > 0


# ---------- scripting-core#1: no fighters -> no replay of the last battle ----------

def test_start_arena_battle_without_fighters_does_not_replay(loaded_engine):
    e = loaded_engine
    _start_arena(e)  # one real battle
    log_len, kills, xp = len(e.battle_log), e.run_kills, e.player_xp
    for f in e.fighters:
        f.is_active = False
    for _ in range(3):
        _start_arena(e)
    assert len(e.battle_log) == log_len
    assert e.run_kills == kills
    assert e.player_xp == xp


def test_battle_skip_on_finished_battle_is_noop(loaded_engine):
    e = loaded_engine
    _start_arena(e)
    log_len = len(e.battle_log)
    assert e.battle_skip() == []
    assert e.battle_next_turn() == []
    assert len(e.battle_log) == log_len


# ---------- scripting-core#2: value size caps + global types ----------

def _run(body, engine=None, g_vars=None):
    prog = Program(name="t", trigger=Trigger.ON_DEMAND, body=body)
    Interpreter(engine or object(), prog, g_vars).run()


def test_repeated_squaring_hits_int_cap():
    g = {}
    body = [
        Assign("global", "x", Const(2)),
        While(Const(True), body=[
            Assign("global", "x", BinOp("*", GlobalVar("x"), GlobalVar("x"))),
        ]),
    ]
    with pytest.raises(ScriptError, match="too large"):
        _run(body, g_vars=g)
    assert g["x"].bit_length() <= MAX_INT_BITS
    json.dumps(g)  # whatever was stored is still saveable


def test_string_repeat_is_checked_before_allocating():
    with pytest.raises(ScriptError, match="too long"):
        _run([Assign("local", "s", BinOp("*", Const("a"), Const(10 ** 9)))])
    _run([Assign("local", "s", BinOp("*", Const("a"), Const(MAX_STR_LEN)))])


def test_global_rejects_non_scalar_value():
    class _F:
        name = "f"
    class _Eng:
        fighters = [_F()]
    g = {}
    body = [ForEach("f", "fighters", body=[Assign("global", "best", LocalVar("f"))])]
    with pytest.raises(ScriptError, match="global 'best'"):
        _run(body, engine=_Eng(), g_vars=g)
    assert "best" not in g


# ---------- scripting-core#12: is_active is coerced to bool ----------

def test_fighter_is_active_assignment_is_bool():
    class _F:
        is_active = True
    class _Eng:
        fighters = [_F()]
    eng = _Eng()
    _run([ForEach("f", "fighters", body=[
        Assign("fighter_field", "is_active", LocalVar("f"), fighter=LocalVar("f")),
    ])], engine=eng)
    assert eng.fighters[0].is_active is True
    _run([ForEach("f", "fighters", body=[
        Assign("fighter_field", "is_active", Const(0), fighter=LocalVar("f")),
    ])], engine=eng)
    assert eng.fighters[0].is_active is False


# ---------- scripting-core#3: rest once per fighter per battle ----------

def test_rest_applies_once_per_battle(loaded_engine):
    e = loaded_engine
    f = e.fighters[0]
    f.fatigue = 90
    for _ in range(5):
        BUILTIN_ACTIONS["rest"]["fn"](e, f)
    after_rests = f.fatigue
    assert 0 < 90 - after_rests < 90  # exactly one rest's recovery
    BUILTIN_ACTIONS["rest"]["fn"](e, f)
    assert f.fatigue == after_rests
    f.fatigue = 0
    f.stamina = 100
    _start_arena(e)  # a battle ends -> rest available again
    f.fatigue = 90
    BUILTIN_ACTIONS["rest"]["fn"](e, f)
    assert f.fatigue < 90


# ---------- scripting-core#5 / lens-cycles#4: unique names on every entry ----------

def test_import_program_twice_dedupes_name():
    m = ScriptManager()
    m.add_program(Program("Farm", trigger=Trigger.ON_TICK))
    text = m.export_program_json(0)
    assert m.import_program_json(text) is None
    assert [p.name for p in m.programs] == ["Farm", "Farm (2)"]


def test_import_bundle_dedupes_in_both_modes():
    src = ScriptManager()
    src.add_program(Program("a"))
    bundle = src.export_all_json()
    m = ScriptManager()
    m.add_program(Program("a"))
    assert m.import_all_json(bundle, replace=False) is None
    assert [p.name for p in m.programs] == ["a", "a (2)"]
    dup = json.loads(bundle)
    dup["programs"] = dup["programs"] * 2
    assert m.import_all_json(json.dumps(dup), replace=True) is None
    assert [p.name for p in m.programs] == ["a", "a (2)"]


def test_from_dict_dedupes_legacy_duplicate_names():
    raw = Program("x").to_dict()
    m = ScriptManager.from_dict({"programs": [raw, raw], "g_vars": {}})
    assert [p.name for p in m.programs] == ["x", "x (2)"]


# ---------- scripting-core#11: seeding uses the templates ----------

def test_seeded_examples_are_the_templates():
    m = ScriptManager()
    assert m.seed_examples_if_needed()
    expected = [template_by_id(tid).factory().to_dict() for tid in SEEDED_TEMPLATE_IDS]
    assert [p.to_dict() for p in m.programs] == expected


def test_class_options_match_fighter_classes_data():
    data = json.loads((REPO_ROOT / "data" / "fighter_classes.json").read_text(encoding="utf-8"))
    assert set(L.CLASS_OPTIONS) == set(data["classes"])


# ---------- scripting-core#8 / lens-complexity#2: unparsed programs survive ----------

def test_unparsed_program_is_kept_and_written_back():
    future = {"name": "future", "trigger": "on_demand",
              "body": [{"_kind": "Log2", "text": "hi"}]}
    ok = Program("ok").to_dict()
    m = ScriptManager.from_dict({"programs": [ok, future], "g_vars": {"k": 1}})
    assert [p.name for p in m.programs] == ["ok"]
    out = m.to_dict()
    assert future in out["programs"]
    assert out["g_vars"] == {"k": 1}


def test_null_g_vars_does_not_drop_programs():
    m = ScriptManager.from_dict({"programs": [Program("ok").to_dict()], "g_vars": None})
    assert [p.name for p in m.programs] == ["ok"]
    assert m.g_vars == {}


# ---------- scripting-core#9: deeply nested JSON ----------

@pytest.mark.parametrize("method", ["import_program_json", "import_all_json"])
def test_deeply_nested_import_returns_error(method):
    text = "[" * 100_000 + "]" * 100_000
    err = getattr(ScriptManager(), method)(text)
    assert err and "invalid JSON" in err


# ---------- review: JSON Infinity must not escape the builders ----------

def _inf_program_text() -> str:
    d = Program("bad").to_dict()
    d["tick_interval"] = "@INF@"
    return json.dumps(d).replace('"@INF@"', "Infinity")


def test_infinity_tick_interval_import_returns_error():
    text = _inf_program_text()
    assert ScriptManager().import_program_json(text)
    assert ScriptManager().import_all_json("[" + text + "]")


def test_infinity_tick_interval_is_kept_unparsed_and_others_load():
    bad = json.loads(_inf_program_text())
    m = ScriptManager.from_dict({"programs": [Program("ok").to_dict(), bad]})
    assert [p.name for p in m.programs] == ["ok"]
    assert bad in m._unparsed_programs


# ---------- review: a non-string program name must not escape the builders ----------

_BAD_NAMES = [[1], {"x": 1}, None]


@pytest.mark.parametrize("bad_name", _BAD_NAMES)
def test_non_string_name_import_returns_error(bad_name):
    raw = dict(Program("bad").to_dict(), name=bad_name)
    m = ScriptManager()
    m.add_program(Program("keep"))
    assert m.import_program_json(json.dumps(raw))
    bundle = {"kind": ScriptManager.EXPORT_KIND_BUNDLE,
              "programs": [Program("new").to_dict(), raw], "g_vars": {}}
    for replace in (True, False):
        assert m.import_all_json(json.dumps(bundle), replace=replace)
    assert [p.name for p in m.programs] == ["keep"]


@pytest.mark.parametrize("bad_name", _BAD_NAMES)
def test_non_string_name_is_kept_unparsed_and_others_load(bad_name):
    bad = dict(Program("bad").to_dict(), name=bad_name)
    m = ScriptManager.from_dict({"programs": [Program("ok").to_dict(), bad]})
    assert [p.name for p in m.programs] == ["ok"]
    assert bad in m.to_dict()["programs"]


# ---------- scripting-core#10: vocabulary labels ----------

def test_vocab_label_for_buyable_slots():
    assert L.vocab_label_for("buy_item", 0, "weapon") == L.SLOT_LABELS["weapon"]
    assert L.vocab_label_for("hire", 0, "tank") == L.CLASS_LABELS["tank"]
    assert L.vocab_label_map(L.BUYABLE_SLOT_OPTIONS) == {
        s: L.SLOT_LABELS[s] for s in L.BUYABLE_SLOT_OPTIONS}


# ---------- scripting-core#6: off-main-thread save() goes to the worker ----------

def test_save_off_main_thread_is_queued_not_written(engine, monkeypatch):
    writes = []
    queued = []
    monkeypatch.setattr(engine, "_write_save_to_disk",
                        lambda data, generation=None:
                        writes.append(threading.current_thread()))
    monkeypatch.setattr(engine, "_queue_async_write",
                        lambda data, on_done=None, generation=None:
                        queued.append(data))
    th = threading.Thread(target=engine.save)
    th.start()
    th.join(5)
    assert queued and not writes
    engine.save()  # main thread: synchronous write
    assert writes == [threading.main_thread()]


# ---------- review: an older snapshot never overwrites a newer one ----------

def _disk_gold(engine):
    with open(engine.SAVE_PATH, encoding="utf-8") as f:
        return json.load(f)["gold"]


def test_stale_snapshot_write_is_skipped(loaded_engine):
    loaded_engine.gold = 111
    old, old_gen = loaded_engine._snapshot_for_write()
    loaded_engine.gold = 222
    new, new_gen = loaded_engine._snapshot_for_write()
    loaded_engine._write_save_to_disk(new, new_gen)
    loaded_engine._write_save_to_disk(old, old_gen)  # worker late with S1
    assert _disk_gold(loaded_engine) == 222


def test_coalescing_keeps_newer_pending_snapshot(loaded_engine, monkeypatch):
    # Park the worker so the pending slot is observable.
    monkeypatch.setattr(loaded_engine, "_save_async_loop", lambda: None)
    loaded_engine.gold = 111
    old, old_gen = loaded_engine._snapshot_for_write()
    loaded_engine.gold = 222
    new, new_gen = loaded_engine._snapshot_for_write()
    loaded_engine._queue_async_write(new, generation=new_gen)
    loaded_engine._queue_async_write(old, generation=old_gen)
    data, _cb, gen = loaded_engine._save_async_pending
    assert (data["gold"], gen) == (222, new_gen)


# ---------- scripting-core#7: stale _finish keeps a newer run's slot ----------

def test_stale_finish_does_not_clear_newer_run(monkeypatch):
    from kivy.clock import Clock
    finishes = []
    monkeypatch.setattr(Clock, "schedule_once", lambda cb, t=0: finishes.append(cb))

    class _Eng:
        fighters = []
        event_log = []

    m = ScriptManager()
    p = Program("p", trigger=Trigger.ON_DEMAND, body=[Action("log", [Const("x")])])
    m.add_program(p)
    assert m.run_on_demand_async(_Eng(), "p", program=p) is None
    m._async_thread.join(5)
    newer = threading.Thread(target=lambda: None)
    m._async_thread = newer
    newer_prog = Program("newer", trigger=Trigger.ON_DEMAND, body=[])
    m._async_program = newer_prog
    finishes[0](0)
    assert m._async_thread is newer
    assert m._async_program is newer_prog


# ---------- lens-complexity#7: empty-loop guard only without actions in loops ----------

def test_action_inside_loop_detection():
    wait_then_buy = [While(Const(True), body=[
        If(BinOp(">=", EngineField("gold"), Const(10)),
           then_body=[Action("buy_item", [Const("weapon")])]),
    ])]
    action_next_to_loop = [
        While(UnaryOp("not", EngineField("battle_active")), body=[]),
        Action("start_arena_battle", []),
    ]
    assert _has_action_inside_loop(wait_then_buy)
    assert not _has_action_inside_loop(action_next_to_loop)
