# Build: 2
"""Item migration tests — _migrate_item pulls fresh data from JSON
templates by id (or name fallback). Legacy saves with stale item names
should refresh after load.
"""
import game.models as _m


def _forge_items():
    """Wired forge templates. The engine fixture always wires data, so an
    empty list is a broken loader — exactly when migration would strip
    players' items — and must fail, not pass quietly."""
    assert _m.ALL_FORGE_ITEMS, "forge items not wired — data loading is broken"
    return _m.ALL_FORGE_ITEMS


def _stale_copy(template, **player_data):
    stale = dict(template)
    stale["name"] = "Stale Name"
    stale.update(player_data)
    return stale


def test_migrate_by_id_refreshes_name(engine):
    """An item stored with id but stale name should refresh from JSON template."""
    template = _forge_items()[0]
    migrated = engine._migrate_item(_stale_copy(template))
    assert migrated["name"] == template["name"]
    assert migrated["id"] == template["id"]


def test_migrate_preserves_upgrade_level(engine):
    """Upgrade level on a saved item must not be reset by migration."""
    template = _forge_items()[0]
    migrated = engine._migrate_item(
        _stale_copy(template, upgrade_level=5, enchantment="bleeding"))
    assert migrated.get("upgrade_level") == 5
    assert migrated.get("enchantment") == "bleeding"


def test_migrate_all_items_refreshes_inventory_and_equipment(engine):
    """_migrate_all_items walks both the inventory and every fighter's
    equipment, keeps player data, and is idempotent."""
    template = _forge_items()[0]
    slot = template["slot"]
    engine.gold = 10**9
    engine.hire_gladiator("mercenary")
    fighter = engine.fighters[0]
    engine.inventory = [_stale_copy(template, upgrade_level=2)]
    fighter.equipment[slot] = _stale_copy(template, upgrade_level=3)

    engine._migrate_all_items()

    assert engine.inventory[0]["name"] == template["name"]
    assert engine.inventory[0]["upgrade_level"] == 2
    assert fighter.equipment[slot]["name"] == template["name"]
    assert fighter.equipment[slot]["upgrade_level"] == 3

    once = ([dict(i) for i in engine.inventory], dict(fighter.equipment[slot]))
    engine._migrate_all_items()
    assert ([dict(i) for i in engine.inventory],
            dict(fighter.equipment[slot])) == once
