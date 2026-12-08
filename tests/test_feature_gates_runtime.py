# Build: 1
"""FEATURE_UNLOCKS gates enforced at runtime, not just listed in the table.

test_player_level.py guards the table and engine.is_unlocked(); this module
guards the places that must actually consult it: script triggers, forge
upgrade/enchant and the tutorial step that points at expeditions.
"""
import pytest

import game.models as _m
from game.constants import FEATURE_UNLOCKS
from game.scripting import Action, Const, Program, Trigger
from game.story import get_pending_tutorial


def _common_weapon():
    for w in _m.FORGE_WEAPONS:
        if w.get("rarity") == "common":
            return dict(w, upgrade_level=0)
    pytest.skip("no weapons wired")


class _Result:
    def __init__(self, fighters):
        self.player_fighters = fighters


def _add_marker_program(engine, trigger, **kw):
    engine.scripts.add_program(Program(
        name="marker", trigger=trigger,
        body=[Action("log", [Const("fired")])], **kw))
    return engine.scripts.programs[-1]


# --- scripts ---------------------------------------------------------------

def test_seeded_examples_do_not_touch_a_low_level_squad(engine):
    """The seeded 'activate' example must not undo a manual bench below the
    scripts unlock — the player cannot even open the tab to switch it off."""
    engine.gold = 10**9
    while len(engine.fighters) < 2:
        engine.hire_gladiator("mercenary")
    benched, fighting = engine.fighters
    benched.is_active = False
    assert not engine.is_unlocked("scripts")

    engine._emit_battle_end(_Result([fighting]))

    assert benched.is_active is False


def test_battle_end_scripts_wait_for_the_unlock(engine):
    prog = _add_marker_program(engine, Trigger.ON_BATTLE_END)
    engine._emit_battle_end(_Result([]))
    assert engine.scripts.last_run_for(prog) is None

    engine.player_level = FEATURE_UNLOCKS["scripts"]
    engine._emit_battle_end(_Result([]))
    assert engine.scripts.last_run_for(prog) is not None


def test_tick_scripts_wait_for_the_unlock(engine):
    prog = _add_marker_program(engine, Trigger.ON_TICK, tick_interval=1)
    engine.idle_tick(5.0)
    assert engine.scripts.last_run_for(prog) is None

    engine.player_level = FEATURE_UNLOCKS["scripts"]
    engine.idle_tick(5.0)
    assert engine.scripts.last_run_for(prog) is not None


# --- forge -----------------------------------------------------------------

def test_upgrade_is_refused_below_its_unlock(engine):
    item = _common_weapon()
    engine.inventory.append(item)
    engine.shards = {tier: 99 for tier in engine.shards}
    engine.player_level = FEATURE_UNLOCKS["forge_upgrade"] - 1

    result = engine.upgrade_item(item)

    assert not result.ok and result.code == "locked"
    assert item["upgrade_level"] == 0
    assert engine.shards[1] == 99, "a refused upgrade must not spend shards"

    engine.player_level = FEATURE_UNLOCKS["forge_upgrade"]
    assert engine.upgrade_item(item).ok


def test_enchant_is_refused_below_its_unlock(engine):
    item = _common_weapon()
    engine.inventory.append(item)
    ench_id, ench = next(iter(_m.ENCHANTMENT_TYPES.items()))
    engine.gold = ench["cost_gold"] * 2
    engine.shards[ench["cost_shard_tier"]] = ench["cost_shard_count"]
    engine.player_level = FEATURE_UNLOCKS["forge_enchant"] - 1
    gold_before = engine.gold

    result = engine.enchant_weapon(item, ench_id)

    assert not result.ok and result.code == "locked"
    assert "enchantment" not in item or not item["enchantment"]
    assert engine.gold == gold_before

    engine.player_level = FEATURE_UNLOCKS["forge_enchant"]
    assert engine.enchant_weapon(item, ench_id).ok


# --- tutorial --------------------------------------------------------------

def _pending_id(engine):
    step = get_pending_tutorial(engine)
    return step["id"] if step else None


def test_hunts_tutorial_waits_for_the_expeditions_unlock(engine):
    """Ten wins used to fire 'send fighters on HUNTS' at ~level 2, pointing
    the player at a tab that answers 'Unlocks at level 5'."""
    engine.tutorial_shown = ["welcome", "first_win", "hire_fighter",
                             "discover_forge"]
    engine.wins = 10
    engine.player_level = FEATURE_UNLOCKS["expeditions"] - 1
    assert _pending_id(engine) != "discover_hunts"

    engine.player_level = FEATURE_UNLOCKS["expeditions"]
    assert _pending_id(engine) == "discover_hunts"
