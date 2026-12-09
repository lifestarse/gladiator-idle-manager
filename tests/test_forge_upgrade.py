# Build: 5
"""Forge upgrade + enchant tests.

Covers the previously-untested paths:
- upgrade_item: shard debit, level increment, HP recompute when equipped
- max-level guard, insufficient-shards guard
- enchant_weapon: gold+shard debit, enchantment key set, counter incremented
- enchant slot guard (armor can't be enchanted)
"""
import pytest

from game.engine import GameEngine
from game.constants import PLAYER_MAX_LEVEL
import game.models as _m
from tests._fighter_state import set_primary


# Raised on the owner so the accessory's per-level HP bonus (a percentage
# of the stat pool, truncated to int) is visibly above zero.
HIGH_VITALITY = 100


def _common_template(pool, what):
    """Pick a common item from a wired forge pool. The engine fixture always
    wires data, so an empty pool is a broken loader and must fail loudly,
    not turn into a skip."""
    assert pool, f"no {what} wired — data loading is broken"
    return next((it for it in pool if it.get("rarity") == "common"), pool[0])


@pytest.fixture
def engine(engine):
    """Upgrade/enchant are level-gated (FEATURE_UNLOCKS); the gate itself is
    covered in test_feature_gates_runtime.py. Here the mechanics run on an
    account where both are open."""
    engine.player_level = PLAYER_MAX_LEVEL
    return engine


def _find_weapon_template():
    return _common_template(_m.FORGE_WEAPONS, "weapons")


def _find_armor_template():
    return _common_template(_m.FORGE_ARMOR, "armor")


def _find_accessory_template():
    return _common_template(_m.FORGE_ACCESSORIES, "accessories")


def _first_enchantment():
    assert _m.ENCHANTMENT_TYPES, "no enchantments wired — data loading is broken"
    return next(iter(_m.ENCHANTMENT_TYPES.items()))


# ---- upgrade_item ---------------------------------------------------------


def test_upgrade_increments_level_and_debits_shards(engine):
    tmpl = _find_weapon_template()
    item = dict(tmpl)
    item["upgrade_level"] = 0
    engine.inventory.append(item)
    # Enough shards for level 1 (weapon shard_multiplier=1, tier 1, count 1)
    engine.shards = {1: 10, 2: 10, 3: 10, 4: 10, 5: 10}

    result = engine.upgrade_item(item)

    assert result.ok, f"upgrade failed: {result.message}"
    assert item["upgrade_level"] == 1
    assert engine.shards[1] == 9  # one tier-1 shard spent


def test_upgrade_rejects_at_max_level(engine):
    tmpl = _find_weapon_template()
    item = dict(tmpl)
    # Common rarity maxes out at +5
    item["upgrade_level"] = 5
    engine.inventory.append(item)
    engine.shards = {1: 99, 2: 99, 3: 99, 4: 99, 5: 99}

    result = engine.upgrade_item(item)

    assert not result.ok
    assert result.code == "max_level"
    assert item["upgrade_level"] == 5  # unchanged


def test_upgrade_rejects_without_shards(engine):
    tmpl = _find_weapon_template()
    item = dict(tmpl)
    item["upgrade_level"] = 0
    engine.inventory.append(item)
    engine.shards = {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}

    result = engine.upgrade_item(item)

    assert not result.ok
    assert result.code == "not_enough_shards"
    assert item["upgrade_level"] == 0


def test_relic_upgrade_costs_10x_shards(engine):
    """Relic slot has shard_multiplier=10 — upgrading +1 should cost 10 tier-1 shards."""
    assert _m.RELICS, "no relics wired — data loading is broken"
    # Pick first relic of any rarity
    relic_list = next(iter(_m.RELICS.values()))
    assert relic_list, "relic pool empty"
    item = dict(relic_list[0])
    item["upgrade_level"] = 0
    engine.inventory.append(item)
    engine.shards = {1: 20, 2: 0, 3: 0, 4: 0, 5: 0}

    result = engine.upgrade_item(item)

    assert result.ok, result.message
    assert item["upgrade_level"] == 1
    assert engine.shards[1] == 10  # 10 tier-1 shards spent (1 * multiplier 10)


def test_upgrade_equipped_weapon_keeps_owner_hp_consistent(engine):
    """Upgrading a weapon shouldn't break owner's HP (weapon grants no HP,
    but the owner-lookup branch in upgrade_item must not crash or reduce hp).

    Engine fixture starts with no fighters (load() is what seeds 'Vorn'),
    so hire one explicitly to give the upgrade an equipment owner to find.
    """
    tmpl = _find_weapon_template()
    engine.gold = 10**9
    engine.hire_gladiator("mercenary")
    fighter = engine.fighters[0]
    item = dict(tmpl)
    item["upgrade_level"] = 0
    fighter.equip_item(item)
    hp_before = fighter.hp
    engine.shards = {1: 10, 2: 10, 3: 10, 4: 10, 5: 10}

    result = engine.upgrade_item(fighter.equipment["weapon"])

    assert result.ok, result.message
    assert fighter.hp >= hp_before  # never regressed
    assert fighter.hp <= fighter.max_hp


def test_upgrade_equipped_accessory_raises_owner_hp_by_the_gain(engine):
    """Accessory upgrades add max HP; upgrade_item must hand the owner the
    same amount of current HP (the hp_gain branch), never past max_hp."""
    tmpl = _find_accessory_template()
    engine.gold = 10**9
    engine.hire_gladiator("mercenary")
    fighter = engine.fighters[0]
    set_primary(fighter, vitality=HIGH_VITALITY)
    item = dict(tmpl)
    item["upgrade_level"] = 0
    fighter.equip_item(item)
    fighter.hp = fighter.max_hp // 2
    hp_before, max_before = fighter.hp, fighter.max_hp
    engine.shards = {1: 10, 2: 10, 3: 10, 4: 10, 5: 10}

    result = engine.upgrade_item(fighter.equipment["accessory"])

    assert result.ok, result.message
    gain = fighter.max_hp - max_before
    assert gain > 0, "accessory upgrade should raise max HP"
    assert fighter.hp == hp_before + gain
    assert fighter.hp <= fighter.max_hp


# ---- enchant_weapon -------------------------------------------------------


def test_enchant_sets_key_and_debits_resources(engine):
    tmpl = _find_weapon_template()
    # Pick any enchantment; we'll pay whatever it costs
    ench_id, ench_def = _first_enchantment()
    item = dict(tmpl)
    engine.inventory.append(item)
    engine.gold = ench_def["cost_gold"] + 1000
    tier = ench_def["cost_shard_tier"]
    count = ench_def["cost_shard_count"]
    engine.shards = {1: 0, 2: 0, 3: 0, 4: 0, 5: 0}
    engine.shards[tier] = count + 5

    gold_before = engine.gold
    before_counter = engine.total_enchantments_applied

    result = engine.enchant_weapon(item, ench_id)

    assert result.ok, result.message
    assert item["enchantment"] == ench_id
    assert engine.gold == gold_before - ench_def["cost_gold"]
    assert engine.shards[tier] == 5
    assert engine.total_enchantments_applied == before_counter + 1


def test_enchant_rejects_non_weapon_slot(engine):
    """Armor can't be enchanted — slot guard must kick in before charging anything."""
    armor_tmpl = _find_armor_template()
    ench_id, _ench_def = _first_enchantment()
    item = dict(armor_tmpl)
    engine.inventory.append(item)
    engine.gold = 10**9
    engine.shards = {1: 999, 2: 999, 3: 999, 4: 999, 5: 999}

    gold_before = engine.gold
    result = engine.enchant_weapon(item, ench_id)

    assert not result.ok
    assert result.code == "wrong_slot"
    assert "enchantment" not in item
    assert engine.gold == gold_before  # no charge


def test_enchant_rejects_unknown_enchantment(engine):
    tmpl = _find_weapon_template()
    item = dict(tmpl)
    engine.inventory.append(item)
    engine.gold = 10**9

    result = engine.enchant_weapon(item, "nonsense_ench_id")

    assert not result.ok
    assert result.code == "invalid_enchantment"


def test_enchant_rejects_without_gold(engine):
    tmpl = _find_weapon_template()
    ench_id, ench_def = _first_enchantment()
    item = dict(tmpl)
    engine.inventory.append(item)
    engine.gold = ench_def["cost_gold"] // 2  # definitely not enough
    engine.shards[ench_def["cost_shard_tier"]] = ench_def["cost_shard_count"] + 100

    result = engine.enchant_weapon(item, ench_id)

    assert not result.ok
    assert result.code == "not_enough_gold"
    assert item.get("enchantment") is None
