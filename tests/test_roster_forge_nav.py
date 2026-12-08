# Build: 1
"""Regression tests for the roster/forge audit fixes (2026-12).

Screens are built without their kv, so the ids a flow needs are attached by
hand; App.get_running_app() is replaced by a stub that owns a real engine on a
temp save path.

Covers:
* forge equipped_detail restored from nav history after the owner was
  dismissed — falls back to the list instead of IndexError; follows the
  owner when indexes shift.
* upgrade/enchant are snapshotted as the detail they came from.
* Unequip opens the removed item, not the first namesake in inventory.
* The empty-slot auto-equip target is a Fighter and dies with the forge visit.
* Roster sub-page markers are reset on every page entry.
* Roster/forge rebuild caches survive the per-tick top-bar update.
* The upgrade screen and the stat pipeline share one bonus formula.
* One shard-name lookup.
"""
import types

import pytest


@pytest.fixture
def app(engine, monkeypatch):
    from kivy.app import App
    engine.gold = 10 ** 9
    stub = types.SimpleNamespace(
        engine=engine, toasts=[], update_top_bar=lambda: None,
        _nav_history=[], _going_back=False,
    )
    stub.show_toast = stub.toasts.append
    monkeypatch.setattr(App, "get_running_app", staticmethod(lambda: stub))
    return stub


def _forge(app):
    """ForgeScreen without kv: the navigation/payload state is set before any
    render step looks for its grid, so the flows run without widgets."""
    from game.screens.forge import ForgeScreen
    return ForgeScreen(name="forge")


def _roster(app):
    from game.screens.roster import RosterScreen
    return RosterScreen(name="roster")


def _hire(engine, n):
    while len(engine.fighters) < n:
        assert engine.hire_gladiator().ok


def _forge_item(slot="weapon"):
    import game.models as _m
    return next(i for i in _m.ALL_FORGE_ITEMS if i["slot"] == slot)


def _equip_new(engine, fighter_idx, slot="weapon"):
    assert engine.buy_forge_item(_forge_item(slot)["id"]).ok
    assert engine.equip_from_inventory(fighter_idx, len(engine.inventory) - 1).ok
    return engine.fighters[fighter_idx].equipment[slot]


# ---------- forge: nav-state restore ----------

def test_equipped_detail_restore_after_owner_dismissed(app):
    engine = app.engine
    _hire(engine, 3)
    item = _equip_new(engine, 2)
    fs = _forge(app)
    fs._show_equipped_detail(2, item)
    state = fs.get_nav_state()
    assert engine.dismiss_fighter(2).ok
    fs.restore_nav_state(state)
    fs._apply_pending_state()          # used to raise IndexError
    assert fs.view_state == "inventory_list"
    assert fs.eq_detail_fighter == -1


def test_equipped_detail_follows_owner_when_indexes_shift(app):
    engine = app.engine
    _hire(engine, 3)
    owner = engine.fighters[2]
    item = _equip_new(engine, 2)
    fs = _forge(app)
    fs._show_equipped_detail(2, item)
    state = fs.get_nav_state()
    assert engine.dismiss_fighter(0).ok
    fs.restore_nav_state(state)
    fs._apply_pending_state()
    assert fs.view_state == "equipped_detail"
    assert engine.fighters[fs.eq_detail_fighter] is owner


def test_upgrade_snapshot_restores_parent_detail(app):
    engine = app.engine
    assert engine.buy_forge_item(_forge_item()["id"]).ok
    item = engine.inventory[-1]
    fs = _forge(app)
    fs._show_inv_detail(len(engine.inventory) - 1)
    fs._show_item_upgrade(item)
    assert fs.view_state == "upgrade"
    state = fs.get_nav_state()
    assert state["view_state"] == "inventory_detail"
    engine.inventory.insert(0, dict(_forge_item("armor")))  # shift indexes
    fs.restore_nav_state(state)
    fs._apply_pending_state()
    assert fs.view_state == "inventory_detail"
    assert engine.inventory[fs.inv_detail_idx] is item


def test_back_from_enchant_returns_to_source_detail(app):
    engine = app.engine
    assert engine.buy_forge_item(_forge_item()["id"]).ok
    item = engine.inventory[-1]
    fs = _forge(app)
    fs._show_inv_detail(len(engine.inventory) - 1)
    fs._show_enchant_view(item)
    assert fs.on_back_pressed() is True
    assert fs.view_state == "inventory_detail"
    assert engine.inventory[fs.inv_detail_idx] is item


# ---------- forge: unequip ----------

def test_unequip_opens_removed_item_not_namesake(app):
    engine = app.engine
    _hire(engine, 1)
    owner = engine.fighters[0]
    worn = _equip_new(engine, 0)
    worn["upgrade_level"] = 7
    assert engine.buy_forge_item(worn["id"]).ok      # +0 namesake
    namesake = engine.inventory[-1]
    fs = _forge(app)
    fs._show_equipped_detail(0, worn)
    fs._unequip_to_inventory(owner, "weapon")
    shown = engine.inventory[fs.inv_detail_idx]
    assert fs.view_state == "inventory_detail"
    assert shown is not namesake
    assert shown["upgrade_level"] == 7


# ---------- forge: empty-slot auto-equip target ----------

def test_pending_equip_target_cleared_on_leave(app):
    engine = app.engine
    _hire(engine, 2)
    app.pending_equip_target = engine.fighters[1]
    fs = _forge(app)
    fs.on_leave()
    assert app.pending_equip_target is None


def test_pending_equip_target_is_resolved_by_identity(app, monkeypatch):
    engine = app.engine
    _hire(engine, 3)
    target = engine.fighters[2]
    assert engine.buy_forge_item(_forge_item()["id"]).ok
    item = engine.inventory[-1]
    app.pending_equip_target = target
    assert engine.dismiss_fighter(0).ok             # target is now index 1
    fs = _forge(app)
    calls = []
    monkeypatch.setattr(fs, "_equip_and_return_to_roster",
                        lambda fi, it: calls.append((fi, it)))
    fs._show_equip_fighter_popup(item)
    assert calls == [(1, item)]
    assert app.pending_equip_target is None


def test_empty_relic_slot_does_not_open_empty_shop(app):
    import game.models as _m
    from game.screens.roster import RosterScreen
    engine = app.engine
    _hire(engine, 1)
    assert not any(i["slot"] == "relic" for i in _m.ALL_FORGE_ITEMS)
    assert not any(i.get("slot") == "relic" for i in engine.inventory)
    opened = []
    app.open_inventory_tab = lambda tab, equip_filter="all": opened.append(("inv", tab))
    app.open_forge_tab = lambda tab: opened.append(("shop", tab))
    RosterScreen._open_empty_slot(engine.fighters[0], "relic")
    assert opened == [("inv", "relic")]
    assert getattr(app, "pending_equip_target", None) is None
    RosterScreen._open_empty_slot(engine.fighters[0], "weapon")
    assert opened[-1] == ("shop", "weapon")
    assert app.pending_equip_target is engine.fighters[0]


# ---------- roster: sub-page markers ----------

def test_show_fighter_detail_drops_stale_perk_view(app):
    engine = app.engine
    _hire(engine, 2)
    rs = _roster(app)
    rs._show_perk_tree(0)
    assert rs.perk_view
    rs.close_detail()                                # e.g. NavBar away + back
    rs.perk_view = True                              # worst case: leaked flag
    rs.show_fighter_detail(1)
    assert rs.perk_view is False


def test_heal_all_leaves_injuries_page_marker_clear(app):
    engine = app.engine
    _hire(engine, 1)
    rs = _roster(app)
    rs._show_injuries_view(0)
    assert rs._injuries_list_idx == 0
    rs.show_fighter_detail(0)                        # what heal-all does
    assert rs._injuries_list_idx == -1
    assert rs.on_back_pressed() is True              # detail → list
    assert rs.roster_view == "list"


def test_class_detail_marker_cleared_on_enter(app):
    rs = _roster(app)
    rs._show_class_detail(next(iter(__import__("game.models", fromlist=["x"]).FIGHTER_CLASSES)))
    assert rs._class_detail_id
    rs.on_enter()                                    # NavBar re-entry
    assert rs._class_detail_id is None
    assert rs.on_back_pressed() is False


# ---------- caches survive the per-tick top-bar update ----------

def test_roster_fast_path_skips_unchanged_tick(app, monkeypatch):
    engine = app.engine
    _hire(engine, 2)
    rs = _roster(app)
    rebuilds = []
    import game.screens.roster._core as roster_core
    monkeypatch.setattr(roster_core, "refresh_roster_grid", lambda s: rebuilds.append(1))
    rs.refresh_roster()
    rs.refresh_roster()
    assert rebuilds == [1]
    engine.fighters[0].unused_points += 1            # shown as the "+" badge
    rs.refresh_roster()
    assert rebuilds == [1, 1]


def test_forge_tab_row_not_rebuilt_every_tick(app, monkeypatch):
    import game.screens.forge._core as forge_core

    class _Box:
        def __init__(self):
            self.clears = 0

        def clear_widgets(self):
            self.clears += 1

        def add_widget(self, w):
            pass

    class _Btn:
        def __init__(self, **kw):
            pass

        def bind(self, **kw):
            pass

    monkeypatch.setattr(forge_core, "build_tab_row", lambda *a, **k: None)
    monkeypatch.setattr(forge_core, "MinimalButton", _Btn)
    fs = _forge(app)
    box = _Box()
    fs.ids["inv_tabs_box"] = box
    fs._apply_pending_state()
    assert box.clears == 1
    fs.refresh()
    fs.refresh()
    assert box.clears == 1
    fs.set_shop_rarity_filter("rare")
    assert box.clears == 2


# ---------- upgrade formula ----------

def test_slot_upgrade_bonus_at_matches_equipped_bonus(app):
    engine = app.engine
    _hire(engine, 1)
    f = engine.fighters[0]
    item = _equip_new(engine, 0)
    item["upgrade_level"] = 3
    assert f.slot_upgrade_bonus_at("weapon", "atk", 3) == f.weapon_upgrade_atk


# ---------- shard names ----------

def test_shard_display_name_single_key_family():
    from game.constants import SHARD_TIER_COUNT
    from game.localization import t
    from game.models import shard_display_name
    for tier in range(1, SHARD_TIER_COUNT + 1):
        assert shard_display_name(tier) == t(f"shard_tier_{tier}_name")
    assert shard_display_name(SHARD_TIER_COUNT + 1) == t(
        "shard_name_fallback", tier=SHARD_TIER_COUNT + 1)
