# Build: 1
"""Regression tests for the models-data audit fixes (2026-12).

One test (or a small group) per defect: each pins the behaviour the fix
restored, so the old bug shows up as a failure here rather than in play.
"""
import pytest

from game.data_loader import data_loader
from game.engine import GameEngine


@pytest.fixture
def eng(tmp_save_path):
    return GameEngine(save_path=tmp_save_path)


# ------------------------------------------------- *_upgrade perk + item passive

def _item_with_static(effect_type):
    """(slot, item dict at max upgrade) whose passive grants `effect_type`."""
    from game import passives
    from game.engine.wiringmixin import _WiringMixin
    for item_id, specs in passives.COMPILED_PASSIVES.items():
        for spec in specs:
            eff = spec.static_effect
            if eff and eff.get("type") == effect_type:
                template = _WiringMixin._find_template({"id": item_id})
                if template and template.get("slot"):
                    item = dict(template, upgrade_level=99)
                    if passives.is_unlocked(spec, item):
                        return template["slot"], item
    pytest.skip(f"no item passive grants {effect_type}")


@pytest.mark.parametrize("cls, upgrade_perk, effect_type", [
    ("medicus", "med_resurgence", "regen_per_turn_pct"),
    ("retiarius", "ret_riposte", "on_dodge_counter"),
])
def test_upgrade_perk_keeps_item_passive_bonus(eng, cls, upgrade_perk, effect_type):
    """The upgrade replaces the CLASS passive only: gear of the same effect
    type still adds on top, so buying the perk can never lower the total."""
    from game.models import Fighter
    slot, item = _item_with_static(effect_type)
    f = Fighter(name="T", fighter_class=cls)
    f.equipment[slot] = item
    before = f.get_perk_effects(effect_type)
    f.unlocked_perks.append(upgrade_perk)
    after = f.get_perk_effects(effect_type)

    bare = Fighter(name="B", fighter_class=cls)
    bare.unlocked_perks.append(upgrade_perk)
    item_part = before - Fighter(name="C", fighter_class=cls).get_perk_effects(effect_type)

    assert item_part > 0
    assert after == pytest.approx(bare.get_perk_effects(effect_type) + item_part)
    assert after > before


# ------------------------------------------------------------- lore unlocking

def test_lore_unlocks_from_conditions_and_feeds_achievements(eng):
    eng.arena_tier = 1
    eng.check_achievements()
    tier1 = {e["id"] for e in data_loader.lore
             if e["unlock_condition"] == {"type": "tier_gte", "value": 1}}
    assert tier1 and tier1 <= set(eng.lore_unlocked)

    eng.arena_tier = 999
    eng.total_wins = eng.wins = 10 ** 6
    eng.bosses_killed = 10 ** 6
    eng.check_achievements()
    assert len(eng.lore_unlocked) == len(data_loader.lore)
    assert {"lore_10", "lore_all"} <= set(eng.achievements_unlocked)


# ----------------------------------------------------- injuries: permanence

def _injury_by_severity(severity):
    return next(i for i in data_loader.injuries if i["severity"] == severity)


def test_permanence_follows_severity_not_price(eng, monkeypatch):
    """heal_cost_multiplier is a price a remote patch may retune: it must not
    flip whether an injury is permanent."""
    from game.models import Fighter, is_permanent_injury
    minor = _injury_by_severity("minor")
    perm = _injury_by_severity("permanent")
    monkeypatch.setitem(minor, "heal_cost_multiplier", 0)
    monkeypatch.setitem(perm, "heal_cost_multiplier", 2.0)
    assert not is_permanent_injury(minor)
    assert is_permanent_injury(perm)

    f = Fighter(name="T")
    f.injuries = [{"id": perm["id"]}, {"id": minor["id"]}]
    assert f.has_permanent_injury
    assert f.get_injury_heal_cost(0) == -1
    assert f.get_injury_heal_cost(1) >= 1  # zero price still counts as healable
    assert f.cheapest_healable_injury_idx() == 1
    assert f.remove_healable_injuries() == 1
    assert f.injuries == [{"id": perm["id"]}]


def test_tiny_heal_multiplier_still_costs_gold(eng, monkeypatch):
    """int(base * 0.001) == 0 used to hide the injury from every cost > 0
    filter while heal-all still removed it."""
    from game.models import Fighter
    minor = _injury_by_severity("minor")
    monkeypatch.setitem(minor, "heal_cost_multiplier", 0.001)
    f = Fighter(name="T")
    f.injuries = [{"id": minor["id"]}]
    eng.fighters = [f]
    assert eng.heal_fighter_all_injuries_cost(0) >= 1


def test_stale_injury_index_spends_no_gold(eng):
    from game.models import Fighter
    minor = _injury_by_severity("minor")
    f = Fighter(name="T")
    f.injuries = [{"id": minor["id"]}, {"id": minor["id"]}]
    eng.fighters = [f]
    eng.gold = 10 ** 6
    assert f.get_injury_heal_cost(5) == 0
    result = eng.heal_fighter_injury(0, 5)
    assert not result.ok and result.code == "invalid_injury"
    assert eng.gold == 10 ** 6
    assert len(f.injuries) == 2


# ------------------------------------------------- class modifiers not frozen

def test_class_modifiers_come_from_class_data_not_the_save(eng, monkeypatch):
    import game.models as m
    from game.models import Fighter
    saved = Fighter(name="T", fighter_class="tank").to_dict()
    assert "hp_mult" not in saved
    saved.update(hp_mult=0.1, crit_bonus=0.9, dodge_bonus=0.9, points_per_level=99)
    monkeypatch.setitem(m.FIGHTER_CLASSES["tank"], "hp_mult", 1.7)
    f = Fighter.from_dict(saved)
    assert f.hp_mult == 1.7
    assert f.crit_bonus == m.FIGHTER_CLASSES["tank"]["crit_bonus"]
    assert f.points_per_level == m.FIGHTER_CLASSES["tank"]["points_per_level"]


def test_missing_class_data_is_an_explicit_error(eng, monkeypatch):
    import game.models._data as data_mod
    from game.models import Fighter, MissingGameDataError
    monkeypatch.setattr(data_mod, "FIGHTER_CLASSES", {})
    with pytest.raises(MissingGameDataError):
        Fighter(name="T")


# ------------------------------------------------------------------ fmt_num

@pytest.mark.parametrize("value, text", [
    (999_950, "1M"), (999_999, "1M"), (999.5, "1K"), (9_999, "10K"),
    (10_000, "10K"), (-999.6, "-1K"), (999_960_000, "1B"), (1_500, "1.5K"),
    (999.4, "999"), (0, "0"), (None, "0"), (123_456_789, "123.5M"),
])
def test_fmt_num_picks_suffix_after_rounding(value, text):
    from game.models import fmt_num
    assert fmt_num(value) == text


# ---------------------------------------------- data language follows the save

def test_loading_an_english_save_over_translated_data_restores_english(eng):
    import game.achievements as A
    from game.localization import get_language, set_language
    original = get_language()
    english = A.ACHIEVEMENTS[0]["name"]
    try:
        set_language("ru")
        eng.load({"language": "ru", "fighters": []})
        translated = A.ACHIEVEMENTS[0]["name"]
        if translated == english:
            pytest.skip("ru data pack not available")
        eng.load({"language": "en", "fighters": []})
        assert A.ACHIEVEMENTS[0]["name"] == english
    finally:
        set_language(original)
        data_loader.switch_language("en")
        GameEngine._wire_data()


# ------------------------------------------------------- constants are live

def test_slot_registry_reads_the_named_constants():
    from game.constants import ACCESSORY_HP_MULT, RELIC_STAT_SPLIT
    from game.slots import SLOTS
    assert SLOTS["accessory"].mult_for("hp") == ACCESSORY_HP_MULT
    assert SLOTS["relic"].mult_for("hp") == ACCESSORY_HP_MULT
    assert SLOTS["relic"].split_divisor == RELIC_STAT_SPLIT


# ----------------------------------------------------- diamond bundles: one table

def test_every_store_bundle_grants_diamonds(eng):
    from game.iap import PRODUCTS
    consumables = {k for k, p in PRODUCTS.items() if p["consumable"]}
    assert consumables
    for key in consumables:
        before = eng.diamonds
        assert eng.purchase_diamonds(key).ok, key
        assert eng.diamonds > before
