# Build: 2
"""A save holds facts; everything computed from balance data is recomputed.

Fighter facts: class, level, stat_alloc (points the player put into each
primary stat), unlocked_perks, equipment as id / upgrade_level / enchantment,
plus plain state (hp, stamina, injuries, ...). Computed on every read from
those facts and the CURRENT data/*.json + constants: primary stats,
unused_points, perk_points, class modifiers, item stats.

The save still carries the old keys (strength, unused_points, perk_points,
points_per_level, ...) for builds from before stat_alloc — those read them
as stored state — but this build never reads them back, with one exception:
a fighter dict WITHOUT stat_alloc was last written by such a build, and its
legacy primary stats are then the only record of what the player allocated.

Sections: A formulas, B balance changes, C legacy keys are not a source of
truth, D old saves, E idempotency, F round trip through an old build,
G what is written for old builds, H gates.
"""
import copy
import json
import os
import re

import pytest

import game.models as m
import game.models.fighterperksmixin as perks_mod
import game.models.fighterserializemixin as serialize_mod
import game.models.fighterstatsmixin as stats_mod
import game.engine._progression as progression_mod
from game.constants import (
    FATIGUE_MAX, FIGHTER_PRIMARY_STATS, FIGHTER_STARTING_POINTS,
    PERK_CROSS_CLASS_COST_MULT, PERK_POINT_EVERY_N_LEVELS, PLAYER_MAX_LEVEL,
    STAMINA_MAX,
)
from game.engine import GameEngine
from game.models import Fighter

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
CLASSES = ("mercenary", "assassin", "tank", "berserker", "retiarius", "medicus")
EXPECTED_POINTS_PER_LEVEL = {"mercenary": 4, "medicus": 4, "assassin": 3,
                             "tank": 3, "berserker": 3, "retiarius": 3}
STATS = tuple(FIGHTER_PRIMARY_STATS)

# Frozen: the keys master@4117891 (1.9.49) writes for a fighter and reads
# back, with the type it expects. That build rebuilds the dict from exactly
# these keys on save, so anything else in a fighter dict is dropped by it.
MASTER_FIGHTER_KEYS = {
    "name": str, "fighter_class": str, "level": int,
    "strength": int, "agility": int, "vitality": int, "unused_points": int,
    "crit_bonus": float, "dodge_bonus": float, "hp_mult": float,
    "points_per_level": int,
    "base_attack": int, "base_defense": int, "base_hp": int, "hp": int,
    "alive": bool, "injuries": list, "kills": int, "perk_points": int,
    "unlocked_perks": list, "equipment": dict, "on_expedition": bool,
    "expedition_id": type(None), "expedition_end": float, "is_active": bool,
    "stamina": int, "fatigue": int, "auto_distribute_enabled": bool,
}
# Class modifiers master reads with a fallback to its own class data.
MASTER_CLASS_FALLBACK_KEYS = ("crit_bonus", "dodge_bonus", "hp_mult")
# Top-level keys master does not know and drops when it re-saves.
MASTER_DROPPED_TOP_LEVEL_KEYS = ("total_kills", "pending_reset")


# --------------------------------------------------------------------- rig

@pytest.fixture(autouse=True)
def _wired(engine):
    """Game data wired for bare Fighter() tests."""
    return engine


def _base(cls, stat):
    return m.FIGHTER_CLASSES[cls][FIGHTER_PRIMARY_STATS[stat]]


def _earned(f):
    return (FIGHTER_STARTING_POINTS
            + (f.level - 1) * m.class_points_per_level(f.fighter_class))


def _assert_budget(f):
    """The invariant that makes a dupe impossible."""
    assert f.unused_points + sum(f.stat_alloc.values()) == _earned(f)
    for stat in STATS:
        assert getattr(f, stat) == _base(f.fighter_class, stat) + f.stat_alloc[stat]
    assert f.perk_points + sum(f.perk_unlock_cost(p) for p in f.unlocked_perks) \
        == f.level // PERK_POINT_EVERY_N_LEVELS


def _view(f):
    """Facts and computed values of one fighter, for before/after checks."""
    return {
        "name": f.name, "class": f.fighter_class, "level": f.level,
        "alloc": dict(f.stat_alloc), "perks": list(f.unlocked_perks),
        "unused": f.unused_points, "perk_points": f.perk_points,
        "primary": {s: getattr(f, s) for s in STATS}, "hp": f.hp,
    }


def _views(engine):
    return [_view(f) for f in engine.fighters]


def _load(path, data):
    """A new engine that loaded data from disk; fails on a refused save."""
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    eng = GameEngine(save_path=path)
    assert eng.load()
    assert not eng._load_failed
    return eng


def _saved(engine):
    """What engine.save() wrote, without the timestamp."""
    engine.save()
    with open(engine.SAVE_PATH, encoding="utf-8") as fh:
        data = json.load(fh)
    data.pop("saved_at")
    return data


def _cycle(path, data):
    """load -> save: the file a load of data turns into."""
    return _saved(_load(path, data))


def _build_roster(engine):
    """One fighter per class with levels, allocations (some points kept),
    own-class and cross-class perks and gear — all through the public API."""
    engine.fighters = []
    engine.player_level = PLAYER_MAX_LEVEL
    for i, cls in enumerate(CLASSES):
        engine.gold = 10 ** 12
        assert engine.hire_gladiator(cls).ok
        f = engine.fighters[i]
        f.name = f"F_{cls}"
        for _ in range(4 + 3 * i):
            engine.gold = 10 ** 12
            assert engine.upgrade_gladiator(i).ok
        k = 0
        while f.unused_points > i:
            assert engine.distribute_stat(i, STATS[k % 3]).ok
            k += 1
        if i % 2 == 0:
            engine._auto_unlock_perks(f)
    medicus = CLASSES.index("medicus")
    cross = m.FIGHTER_CLASSES["tank"]["perk_tree"][0]["id"]
    assert engine.unlock_perk(medicus, cross).ok
    for i, f in enumerate(engine.fighters):
        item = dict(m.ALL_FORGE_ITEMS[i * 7])
        item["upgrade_level"] = i % 3
        f.equip_item(item)
    engine.inventory = [dict(m.ALL_FORGE_ITEMS[3], upgrade_level=1)]
    engine.gold = 4321
    return engine


@pytest.fixture
def new_save(engine):
    """A save written by this build, as a dict."""
    return _saved(_build_roster(engine))


def _master_fixture():
    with open(os.path.join(DATA_DIR, "save_master_1_9_49.json"),
              encoding="utf-8") as fh:
        return json.load(fh)


def _master_fighter(cls, levels, spend, perks=(), ppl=None, all_spent=False):
    """A fighter dict as master's own arithmetic leaves it: points
    accumulate on level_up (points_per_level per level, a perk point on
    every PERK_POINT_EVERY_N_LEVELS-th level) and are subtracted on spend."""
    cls_data = m.FIGHTER_CLASSES[cls]
    ppl = EXPECTED_POINTS_PER_LEVEL[cls] if ppl is None else ppl
    stats = {s: _base(cls, s) for s in STATS}
    unused, perk_points, level = FIGHTER_STARTING_POINTS, 0, 1
    for _ in range(levels):
        level += 1
        unused += ppl
        if level % PERK_POINT_EVERY_N_LEVELS == 0:
            perk_points += 1
    k = 0
    while unused > 0 and (all_spent or k < spend):
        stats[STATS[k % 3]] += 1
        unused -= 1
        k += 1
    unlocked = []
    for pid in perks:
        perk, owner = Fighter.perk_index()[pid]
        cost = perk["cost"]
        if owner != cls:
            cost = int(cost * PERK_CROSS_CLASS_COST_MULT)
        assert perk_points >= cost
        perk_points -= cost
        unlocked.append(pid)
    return {
        "name": f"M_{cls}", "fighter_class": cls, "level": level, **stats,
        "unused_points": unused, "crit_bonus": cls_data["crit_bonus"],
        "dodge_bonus": cls_data["dodge_bonus"], "hp_mult": cls_data["hp_mult"],
        "points_per_level": ppl, "base_attack": 0, "base_defense": 0,
        "base_hp": 0, "hp": 40, "alive": True, "injuries": [], "kills": 0,
        "perk_points": perk_points, "unlocked_perks": unlocked,
        "equipment": {"weapon": None, "armor": None, "accessory": None,
                      "relic": None},
        "on_expedition": False, "expedition_id": None, "expedition_end": 0.0,
        "is_active": True, "stamina": 100, "fatigue": 0,
        "auto_distribute_enabled": False,
    }


def _old_build_resave(data, act=None):
    """What a 1.9.49 build makes of a save it loads and writes back.

    Fighter dicts are rebuilt from MASTER_FIGHTER_KEYS (stat_alloc and any
    other newer key is gone), class modifiers missing from the save are
    filled from class data, the top-level keys it does not know are dropped.
    act(fighter_dict) plays that build's own arithmetic on the stored
    numbers (see _old_level_up / _old_distribute / _old_unlock).
    """
    out = copy.deepcopy(data)
    for key in MASTER_DROPPED_TOP_LEVEL_KEYS:
        out.pop(key, None)
    fighters = []
    for fd in out["fighters"]:
        cls_data = m.fighter_class_data(fd["fighter_class"])
        old = {k: fd[k] for k in MASTER_FIGHTER_KEYS if k in fd}
        for key in MASTER_CLASS_FALLBACK_KEYS:
            old.setdefault(key, cls_data[key])
        if act:
            act(old)
        fighters.append(old)
    out["fighters"] = fighters
    return out


def _old_level_up(fd, times=1):
    for _ in range(times):
        fd["level"] += 1
        fd["unused_points"] += fd["points_per_level"]
        if fd["level"] % PERK_POINT_EVERY_N_LEVELS == 0:
            fd["perk_points"] += 1


def _old_distribute(fd, stat, times=1):
    done = 0
    for _ in range(times):
        if fd["unused_points"] <= 0:
            break
        fd[stat] += 1
        fd["unused_points"] -= 1
        done += 1
    return done


def _old_unlock(fd, perk_id):
    perk, owner = Fighter.perk_index()[perk_id]
    cost = perk["cost"]
    if owner != fd["fighter_class"]:
        cost = int(cost * PERK_CROSS_CLASS_COST_MULT)
    if perk_id in fd["unlocked_perks"] or fd["perk_points"] < cost:
        return False
    fd["perk_points"] -= cost
    fd["unlocked_perks"].append(perk_id)
    return True


# ------------------------------------------------------------ A. formulas

def test_points_per_level_by_class():
    assert {c: m.class_points_per_level(c) for c in CLASSES} \
        == EXPECTED_POINTS_PER_LEVEL
    assert m.FIGHTER_CLASSES["mercenary"]["points_per_level"] == 3


def test_fresh_mercenary_earns_four_a_level():
    f = Fighter(fighter_class="mercenary")
    assert f.unused_points == FIGHTER_STARTING_POINTS == 3
    for _ in range(9):
        f.level_up()
    assert f.unused_points == 39
    assert f.perk_points == f.level // PERK_POINT_EVERY_N_LEVELS == 2


@pytest.mark.parametrize("cls", CLASSES)
def test_budget_invariant_through_play(cls):
    f = Fighter(fighter_class=cls)
    _assert_budget(f)
    for step in range(12):
        f.level_up()
        _assert_budget(f)
        assert f.distribute_point(STATS[step % 3])
        _assert_budget(f)
    spent = f.auto_distribute_stats()
    assert spent > 0 and f.unused_points == 0
    _assert_budget(f)
    assert not f.distribute_point("strength")
    assert not f.distribute_point("luck")
    _assert_budget(f)


def test_computed_values_cannot_be_assigned():
    f = Fighter(fighter_class="tank")
    for name in ("unused_points", "perk_points", "points_per_level", *STATS):
        with pytest.raises(AttributeError):
            setattr(f, name, 99)


def test_perk_price_is_one_function(engine):
    engine.fighters = [Fighter(fighter_class="tank")]
    f = engine.fighters[0]
    own = m.FIGHTER_CLASSES["tank"]["perk_tree"][0]
    cross = m.FIGHTER_CLASSES["assassin"]["perk_tree"][0]
    assert f.perk_unlock_cost(own["id"]) == own["cost"]
    cross_cost = int(cross["cost"] * PERK_CROSS_CLASS_COST_MULT)
    assert f.perk_unlock_cost(cross["id"]) == cross_cost > cross["cost"]
    # unlock_perk charges exactly that price: one point short is refused.
    f.level = (cross_cost - 1) * PERK_POINT_EVERY_N_LEVELS
    assert engine.unlock_perk(0, cross["id"]).code == "not_enough_points"
    f.level = cross_cost * PERK_POINT_EVERY_N_LEVELS
    assert engine.unlock_perk(0, cross["id"]).ok
    assert f.perk_points == 0
    _assert_budget(f)


def test_perk_own_multiplier_overrides_the_default(monkeypatch):
    f = Fighter(fighter_class="tank")
    cross = m.FIGHTER_CLASSES["assassin"]["perk_tree"][0]
    monkeypatch.setitem(cross, "cross_class_cost_mult", 3.5)
    assert f.perk_unlock_cost(cross["id"]) == int(cross["cost"] * 3.5)


def test_auto_unlock_pays_the_same_price(engine):
    f = Fighter(fighter_class="tank", level=7 * PERK_POINT_EVERY_N_LEVELS)
    unlocked = engine._auto_unlock_perks(f)
    assert unlocked
    assert f.perk_points == 7 - sum(p["cost"] for p in unlocked) >= 0
    _assert_budget(f)


def test_cross_class_price_is_computed_in_one_place():
    """unlock_perk, auto-unlock and the perk tree UI used to each carry
    their own copy of the cross-class formula."""
    readers = []
    for sub in ("game", "scripts"):
        for dirpath, _dirs, files in os.walk(os.path.join(ROOT, sub)):
            for name in files:
                if not name.endswith(".py"):
                    continue
                path = os.path.join(dirpath, name)
                with open(path, encoding="utf-8") as fh:
                    if '"cross_class_cost_mult"' in fh.read():
                        readers.append(os.path.relpath(path, ROOT))
    assert readers == [os.path.join("game", "models", "fighterperksmixin.py")]


def test_unknown_perk_id_is_free_inert_and_kept(tmp_path, new_save):
    data = copy.deepcopy(new_save)
    fd = data["fighters"][0]
    fd["unlocked_perks"].append("perk_from_a_future_build")
    eng = _load(str(tmp_path / "s.json"), data)
    f = eng.fighters[0]
    assert f.perk_unlock_cost("perk_from_a_future_build") == 0
    plain = _load(str(tmp_path / "p.json"), new_save).fighters[0]
    assert f.perk_points == plain.perk_points
    assert (f.attack, f.defense, f.max_hp) == (plain.attack, plain.defense,
                                               plain.max_hp)
    assert "perk_from_a_future_build" in _saved(eng)["fighters"][0]["unlocked_perks"]


# ------------------------------------------------- B. balance changes

@pytest.mark.parametrize("delta", [1, -1])
def test_points_per_level_change_moves_unused_points(tmp_path, new_save,
                                                     monkeypatch, delta):
    eng = _load(str(tmp_path / "s.json"), new_save)
    f = next(x for x in eng.fighters if x.fighter_class == "tank")
    before = _view(f)
    monkeypatch.setitem(m.FIGHTER_CLASSES["tank"], "points_per_level",
                        m.FIGHTER_CLASSES["tank"]["points_per_level"] + delta)
    # ...after the load:
    assert f.unused_points == before["unused"] + (f.level - 1) * delta
    assert f.stat_alloc == before["alloc"]
    _assert_budget(f)
    # ...and between save and load:
    f2 = next(x for x in _load(str(tmp_path / "t.json"), new_save).fighters
              if x.fighter_class == "tank")
    assert _view(f2) == _view(f)


def test_class_passive_bonus_points_change_moves_unused_points(monkeypatch):
    f = Fighter(fighter_class="mercenary", level=11)
    before = f.unused_points
    monkeypatch.setitem(m.FIGHTER_CLASSES["mercenary"], "passive_ability",
                        {"id": "versatile",
                         "effect": {"type": "bonus_points", "value": 3}})
    assert f.unused_points == before + 10 * 2
    assert f.to_dict()["points_per_level"] == 6


@pytest.mark.parametrize("delta", [2, -2])
def test_class_base_change_moves_the_primary_stat(tmp_path, new_save,
                                                  monkeypatch, delta):
    eng = _load(str(tmp_path / "s.json"), new_save)
    f = next(x for x in eng.fighters if x.fighter_class == "berserker")
    before = _view(f)
    monkeypatch.setitem(m.FIGHTER_CLASSES["berserker"], "base_str",
                        m.FIGHTER_CLASSES["berserker"]["base_str"] + delta)
    assert f.strength == before["primary"]["strength"] + delta
    assert f.stat_alloc == before["alloc"]
    assert f.unused_points == before["unused"]
    f2 = next(x for x in _load(str(tmp_path / "t.json"), new_save).fighters
              if x.fighter_class == "berserker")
    assert f2.strength == f.strength and f2.stat_alloc == before["alloc"]
    _assert_budget(f2)


def test_perk_price_and_cadence_changes_move_perk_points(tmp_path, new_save,
                                                         monkeypatch):
    eng = _load(str(tmp_path / "s.json"), new_save)
    f = next(x for x in eng.fighters if x.unlocked_perks)
    before = f.perk_points
    perk = Fighter.perk_index()[f.unlocked_perks[0]][0]
    monkeypatch.setitem(perk, "cost", perk["cost"] + 1)
    assert f.perk_points == before - 1
    monkeypatch.setattr(perks_mod, "PERK_POINT_EVERY_N_LEVELS", 4)
    assert f.perk_points == before - 1 + f.level // 4 - f.level // 5
    f2 = _load(str(tmp_path / "t.json"), new_save).fighters[
        eng.fighters.index(f)]
    assert f2.perk_points == f.perk_points
    assert f2.unlocked_perks == f.unlocked_perks, "bought perks are kept"


def test_removed_perk_refunds_itself(tmp_path, new_save, monkeypatch):
    eng = _load(str(tmp_path / "s.json"), new_save)
    f = next(x for x in eng.fighters if x.unlocked_perks)
    pid = f.unlocked_perks[0]
    cost, before = f.perk_unlock_cost(pid), f.perk_points
    assert cost > 0
    monkeypatch.delitem(Fighter.perk_index(), pid)
    assert f.perk_points == before + cost
    assert pid in f.unlocked_perks


def test_hp_is_capped_to_the_current_max_hp_on_load(tmp_path, new_save,
                                                    monkeypatch):
    data = copy.deepcopy(new_save)
    eng = _load(str(tmp_path / "s.json"), data)
    full = [f.max_hp for f in eng.fighters]
    for fd, hp in zip(data["fighters"], full):
        fd["hp"] = hp
    monkeypatch.setattr(stats_mod, "FIGHTER_HP_PER_VIT", 4)
    from game.engine.wiringmixin import _WiringMixin
    for fd in data["fighters"]:
        for item in fd["equipment"].values():
            if item:
                monkeypatch.setitem(_WiringMixin._template_by_id[item["id"]],
                                    "vit", 0)
    eng = _load(str(tmp_path / "t.json"), data)
    for f, old_max in zip(eng.fighters, full):
        assert f.max_hp < old_max
        assert f.hp == f.max_hp


def test_missing_hp_means_full_health():
    fd = Fighter(fighter_class="tank").to_dict()
    del fd["hp"]
    f = Fighter.from_dict(fd)
    assert f.hp == f.max_hp


def test_stamina_and_fatigue_are_clamped_to_current_bounds(monkeypatch):
    fd = Fighter(fighter_class="tank").to_dict()
    fd.update(stamina=STAMINA_MAX, fatigue=FATIGUE_MAX)
    monkeypatch.setattr(serialize_mod, "STAMINA_MAX", 60)
    monkeypatch.setattr(serialize_mod, "FATIGUE_MAX", 40)
    f = Fighter.from_dict(fd)
    assert (f.stamina, f.fatigue) == (60, 40)
    fd.update(stamina=-5, fatigue=-1)
    f = Fighter.from_dict(fd)
    assert (f.stamina, f.fatigue) == (0, 0)


@pytest.mark.parametrize("bad", [None, "abc", "", [], {}, float("nan"),
                                 float("inf"), True])
def test_corrupt_numbers_fall_back_instead_of_failing_the_load(bad):
    fd = Fighter(fighter_class="tank").to_dict()
    fd.update(stamina=bad, fatigue=bad, hp=bad)
    f = Fighter.from_dict(fd)
    assert (f.stamina, f.fatigue) == (STAMINA_MAX, 0)
    assert f.hp == f.max_hp
    f.cap_hp()  # the engine calls it during load; must not raise


def test_numeric_strings_are_kept():
    fd = Fighter(fighter_class="tank").to_dict()
    fd.update(stamina="7", fatigue="3", hp="10")
    f = Fighter.from_dict(fd)
    assert (f.stamina, f.fatigue, f.hp) == (7, 3, 10)


def test_engine_loads_a_save_with_corrupt_fighter_numbers(tmp_path, new_save):
    data = copy.deepcopy(new_save)
    for fd in data["fighters"]:
        fd.update(stamina=None, fatigue="x", hp=None)
    path = tmp_path / "corrupt.json"
    path.write_text(json.dumps(data))
    eng = GameEngine(save_path=str(path))
    eng.load()
    assert len(eng.fighters) == len(data["fighters"])
    assert all(f.hp == f.max_hp for f in eng.fighters)


def test_item_stats_come_from_the_template_not_the_save(tmp_path, new_save,
                                                        monkeypatch):
    from game.engine.wiringmixin import _WiringMixin
    data = copy.deepcopy(new_save)
    fd = next(x for x in data["fighters"]
              if any(x["equipment"].values()))
    slot, item = next((s, i) for s, i in fd["equipment"].items() if i)
    item.update(str=999, agi=999, vit=999, name="Stale", cost=1)
    item["upgrade_level"] = 2
    template = _WiringMixin._template_by_id[item["id"]]
    monkeypatch.setitem(template, "str", template.get("str", 0) + 7)
    eng = _load(str(tmp_path / "s.json"), data)
    loaded = next(f for f in eng.fighters if f.name == fd["name"]).equipment[slot]
    assert loaded == {**template, "upgrade_level": 2,
                      **({"enchantment": item["enchantment"]}
                         if item.get("enchantment") else {})}


def test_player_xp_is_refitted_to_the_current_curve(tmp_path, new_save,
                                                    monkeypatch):
    data = dict(new_save, player_level=3, player_xp=120)
    eng = _load(str(tmp_path / "a.json"), data)
    assert (eng.player_level, eng.player_xp) == (3, 120), "unchanged curve: no-op"
    assert eng.pending_level_ups == []

    monkeypatch.setattr(progression_mod, "PLAYER_XP_BASE", 10)
    eng = _load(str(tmp_path / "b.json"), data)
    assert eng.player_level > 3
    assert eng.player_xp < eng.xp_for_level(eng.player_level)
    assert eng.pending_level_ups == list(range(4, eng.player_level + 1))
    again = _load(str(tmp_path / "c.json"), _saved(eng))
    assert (again.player_level, again.player_xp) == (eng.player_level,
                                                     eng.player_xp)
    assert again.pending_level_ups == []

    capped = _load(str(tmp_path / "d.json"),
                   dict(new_save, player_level=PLAYER_MAX_LEVEL - 1,
                        player_xp=10 ** 9))
    assert (capped.player_level, capped.player_xp) == (PLAYER_MAX_LEVEL, 0)


# ----------------------------------- C. legacy keys are not a source of truth

def test_planted_legacy_values_are_ignored_when_stat_alloc_is_present():
    f = Fighter(fighter_class="tank", level=8)
    f.distribute_point("vitality")
    honest = _view(f)
    fd = f.to_dict()
    fd.update(unused_points=999, perk_points=999, strength=999, agility=999,
              vitality=999, points_per_level=99, hp_mult=0.1, crit_bonus=0.9,
              dodge_bonus=0.9)
    loaded = Fighter.from_dict(fd)
    assert _view(loaded) == honest
    assert loaded.hp_mult == m.FIGHTER_CLASSES["tank"]["hp_mult"]
    assert loaded.points_per_level == 3
    _assert_budget(loaded)


def test_without_stat_alloc_the_allocation_comes_from_legacy_stats():
    fd = _master_fighter("assassin", levels=6, spend=10)
    fd["unused_points"] = 999
    fd["perk_points"] = 999
    f = Fighter.from_dict(fd)
    assert f.stat_alloc == {s: fd[s] - _base("assassin", s) for s in STATS}
    assert sum(f.stat_alloc.values()) == 10
    assert f.unused_points == FIGHTER_STARTING_POINTS + 6 * 3 - 10
    assert f.perk_points == 1
    _assert_budget(f)


@pytest.mark.parametrize("bad", [
    [1, 2, 3], "x", 7, None, {},
    {"strength": 1, "agility": 1},
    {"strength": -1, "agility": 0, "vitality": 0},
    {"strength": "3", "agility": 0, "vitality": 0},
    {"strength": True, "agility": 0, "vitality": 0},
    {"strength": 1.5, "agility": 0, "vitality": 0},
])
def test_invalid_stat_alloc_falls_back_to_legacy_stats(bad):
    fd = _master_fighter("tank", levels=4, spend=6)
    expected = {s: fd[s] - _base("tank", s) for s in STATS}
    fd["stat_alloc"] = bad
    f = Fighter.from_dict(fd)
    assert f.stat_alloc == expected
    _assert_budget(f)


@pytest.mark.parametrize("legacy", [None, "junk", float("nan"), float("inf"),
                                    [], 2])
def test_missing_or_bad_legacy_stat_means_nothing_allocated(legacy):
    fd = _master_fighter("mercenary", levels=2, spend=0)
    for stat in STATS:
        if legacy is None:
            del fd[stat]
        else:
            fd[stat] = legacy
    f = Fighter.from_dict(fd)
    assert f.stat_alloc == dict.fromkeys(STATS, 0)
    assert f.strength == _base("mercenary", "strength")
    _assert_budget(f)


@pytest.mark.parametrize("level,expected", [("7", 7), (0, 1), (-3, 1),
                                            ("x", 1), (None, 1), (2.9, 2)])
def test_level_is_normalized(level, expected):
    fd = Fighter(fighter_class="tank").to_dict()
    fd["level"] = level
    assert Fighter.from_dict(fd).level == expected


def test_bad_fighter_fields_do_not_quarantine_the_save(tmp_path, new_save):
    data = copy.deepcopy(new_save)
    data["fighters"][0]["stat_alloc"] = ["junk"]
    data["fighters"][1].pop("strength")
    data["fighters"][2]["level"] = "nope"
    eng = _load(str(tmp_path / "s.json"), data)
    assert len(eng.fighters) == len(CLASSES)
    for f in eng.fighters:
        _assert_budget(f)


def test_unknown_class_keeps_its_facts_through_a_round_trip(tmp_path, new_save):
    data = copy.deepcopy(new_save)
    fd = data["fighters"][0]
    fd["fighter_class"] = "class_from_a_future_build"
    alloc = dict(fd["stat_alloc"])
    eng = _load(str(tmp_path / "s.json"), data)
    f = eng.fighters[0]
    assert f.stat_alloc == alloc
    out = _saved(eng)["fighters"][0]
    assert out["fighter_class"] == "class_from_a_future_build"
    assert out["stat_alloc"] == alloc
    assert out["unlocked_perks"] == fd["unlocked_perks"]


# ------------------------------------------------------------ D. old saves

@pytest.mark.parametrize("cls", CLASSES)
def test_master_arithmetic_matches_the_formula_exactly(cls):
    own = [p["id"] for p in sorted(m.FIGHTER_CLASSES[cls]["perk_tree"],
                                   key=lambda p: (p["tier"], p["cost"]))[:2]]
    fd = _master_fighter(cls, levels=14, spend=20, perks=own)
    f = Fighter.from_dict(copy.deepcopy(fd))
    assert f.unused_points == fd["unused_points"]
    assert f.perk_points == fd["perk_points"]
    assert {s: getattr(f, s) for s in STATS} == {s: fd[s] for s in STATS}
    assert f.points_per_level == fd["points_per_level"]
    _assert_budget(f)


def test_save_written_by_master_loads_without_loss_or_dupe(tmp_path):
    """tests/data/save_master_1_9_49.json was written by the real master
    tree (1.9.49): hire, level up, distribute, unlock (own and cross-class),
    equip — through that build's engine."""
    data = _master_fixture()
    assert all("stat_alloc" not in fd for fd in data["fighters"])
    eng = _load(str(tmp_path / "s.json"), copy.deepcopy(data))
    assert len(eng.fighters) == len(data["fighters"]) == len(CLASSES)
    for f, fd in zip(eng.fighters, data["fighters"]):
        assert (f.name, f.fighter_class, f.level) == (
            fd["name"], fd["fighter_class"], fd["level"])
        assert f.unused_points == fd["unused_points"]
        assert f.perk_points == fd["perk_points"]
        assert {s: getattr(f, s) for s in STATS} == {s: fd[s] for s in STATS}
        assert f.unlocked_perks == fd["unlocked_perks"]
        assert f.hp == min(fd["hp"], f.max_hp)
        for slot, item in fd["equipment"].items():
            loaded = f.equipment[slot]
            assert (loaded and (loaded["id"], loaded.get("upgrade_level")),
                    ) == (item and (item["id"], item.get("upgrade_level")),)
        _assert_budget(f)
    assert eng.gold == data["gold"]
    assert [i["id"] for i in eng.inventory] == [i["id"] for i in data["inventory"]]
    # What it writes back carries the same legacy numbers plus the fact.
    for out, fd in zip(_saved(eng)["fighters"], data["fighters"]):
        for key in ("level", "unused_points", "perk_points",
                    "points_per_level", *STATS):
            assert out[key] == fd[key], key
        assert out["stat_alloc"] == {
            s: fd[s] - _base(fd["fighter_class"], s) for s in STATS}


def test_pre_fix_branch_save_with_five_points_a_level_becomes_a_debt():
    """Dev builds of this branch paid the mercenary 4 + Versatile 1 = 5 a
    level. With everything spent that is one point too many per level."""
    levels = 6
    fd = _master_fighter("mercenary", levels=levels, spend=0, ppl=5,
                         all_spent=True)
    assert fd["unused_points"] == 0
    f = Fighter.from_dict(copy.deepcopy(fd))
    assert f.unused_points == -levels
    assert {s: getattr(f, s) for s in STATS} == {s: fd[s] for s in STATS}, \
        "allocated points are not taken back"
    assert not f.distribute_point("strength")
    assert f.auto_distribute_stats() == 0
    f.level_up()
    assert f.unused_points == -levels + 4
    f.level_up()
    assert f.unused_points == -levels + 8 > 0
    assert f.distribute_point("strength")
    _assert_budget(f)


def test_engine_refuses_to_spend_while_in_debt(engine):
    fd = _master_fighter("mercenary", levels=6, spend=0, ppl=5, all_spent=True)
    engine.fighters = [Fighter.from_dict(fd)]
    assert engine.distribute_stat(0, "strength").code == "no_points"
    engine.set_auto_distribute(0, True)
    assert engine.fighters[0].unused_points == -6


def test_fighter_levelled_before_perk_points_existed_gets_them_once(tmp_path,
                                                                    new_save):
    fd = _master_fighter("tank", levels=9, spend=5)
    fd["perk_points"] = 0
    data = dict(new_save, fighters=[fd])
    path = str(tmp_path / "s.json")
    for _ in range(4):
        eng = _load(path, data)
        assert eng.fighters[0].perk_points == 2
        data = _saved(eng)
        assert data["fighters"][0]["perk_points"] == 2


def test_loading_does_not_spend_or_revoke(tmp_path, new_save):
    """Facts are not mutated on load, even with auto-distribute on."""
    fd = _master_fighter("tank", levels=9, spend=5)
    fd["auto_distribute_enabled"] = True
    fd["perk_points"] = 0
    eng = _load(str(tmp_path / "s.json"), dict(new_save, fighters=[fd]))
    f = eng.fighters[0]
    assert sum(f.stat_alloc.values()) == 5
    assert f.unused_points == FIGHTER_STARTING_POINTS + 9 * 3 - 5
    assert f.unlocked_perks == [] and f.perk_points == 2


# ---------------------------------------------------------- E. idempotency

def _legacy_below_base_save(new_save):
    fd = _master_fighter("tank", levels=3, spend=4)
    fd["vitality"] = _base("tank", "vitality") - 4   # base was raised since
    return dict(new_save, fighters=[fd])


@pytest.mark.parametrize("source", ["new", "master", "below_base"])
def test_load_save_load_reaches_a_fixed_point(tmp_path, new_save, source):
    data = {"new": lambda: new_save, "master": _master_fixture,
            "below_base": lambda: _legacy_below_base_save(new_save)}[source]()
    path = str(tmp_path / "s.json")
    first = _cycle(path, copy.deepcopy(data))
    second = _cycle(path, copy.deepcopy(first))
    assert first == second
    if source == "new":
        assert first == new_save, "a new-format save round-trips unchanged"
    if source == "below_base":
        fd = first["fighters"][0]
        assert fd["stat_alloc"]["vitality"] == 0
        assert fd["vitality"] == _base("tank", "vitality")


@pytest.mark.parametrize("source", ["new", "master"])
def test_repeated_round_trips_grant_nothing(tmp_path, new_save, source):
    data = new_save if source == "new" else _master_fixture()
    path = str(tmp_path / "s.json")
    eng = _load(path, copy.deepcopy(data))
    first = _views(eng)
    for _ in range(5):
        eng = _load(path, _saved(eng))
    assert _views(eng) == first


# ------------------------------------- F. round trip through an old build

def test_old_build_round_trip_without_actions_changes_nothing(tmp_path,
                                                              new_save):
    path = str(tmp_path / "s.json")
    before = _views(_load(path, copy.deepcopy(new_save)))
    resaved = _old_build_resave(new_save)
    assert all("stat_alloc" not in fd for fd in resaved["fighters"])
    eng = _load(path, resaved)
    assert _views(eng) == before
    assert _saved(eng) == new_save


def test_old_build_actions_arrive_as_facts_and_are_repriced(tmp_path,
                                                            new_save):
    path = str(tmp_path / "s.json")
    before = {v["name"]: v for v in _views(_load(path, copy.deepcopy(new_save)))}
    played = {}

    def act(fd):
        _old_level_up(fd, times=6)
        done = _old_distribute(fd, "strength", times=5)
        tree = m.FIGHTER_CLASSES[fd["fighter_class"]]["perk_tree"]
        bought = [p["id"] for p in sorted(tree, key=lambda p: p["cost"])
                  if _old_unlock(fd, p["id"])]
        played[fd["name"]] = (done, bought)

    eng = _load(path, _old_build_resave(new_save, act))
    for f in eng.fighters:
        was = before[f.name]
        done, bought = played[f.name]
        assert f.level == was["level"] + 6
        assert f.stat_alloc == {**was["alloc"],
                                "strength": was["alloc"]["strength"] + done}
        assert f.unlocked_perks == was["perks"] + bought
        _assert_budget(f)
        # Same balance on both builds: the old build's own arithmetic and
        # the formula agree to the point.
        assert f.unused_points == was["unused"] + 6 * f.points_per_level - done
        assert f.unused_points >= 0 and f.perk_points >= 0


def test_new_hire_on_an_old_build_is_an_ordinary_fighter(tmp_path, new_save):
    resaved = _old_build_resave(new_save)
    hire = _master_fighter("mercenary", levels=0, spend=0)
    resaved["fighters"].append(hire)
    f = _load(str(tmp_path / "s.json"), resaved).fighters[-1]
    assert f.unused_points == FIGHTER_STARTING_POINTS
    assert f.stat_alloc == dict.fromkeys(STATS, 0)


def test_debt_survives_an_old_build_round_trip(tmp_path, new_save):
    """The legacy unused_points is written with its sign: an old build then
    refuses to spend (its guard is <= 0) and cannot forgive the debt."""
    debtor = _master_fighter("mercenary", levels=6, spend=0, ppl=5,
                             all_spent=True)
    path = str(tmp_path / "s.json")
    eng = _load(path, dict(new_save, fighters=[debtor]))
    assert eng.fighters[0].unused_points == -6
    written = _saved(eng)
    assert written["fighters"][0]["unused_points"] == -6
    spent_on_old = []

    def act(fd):
        spent_on_old.append(_old_distribute(fd, "strength", times=3))

    after = _load(path, _old_build_resave(written, act)).fighters[0]
    assert spent_on_old == [0]
    assert after.unused_points == -6
    _assert_budget(after)


def test_rebalance_between_round_trips_gives_no_surplus(tmp_path, new_save,
                                                        monkeypatch):
    """Nerf points-per-level and raise a class base while the save sits on
    an old build that keeps levelling and spending by its saved numbers."""
    path = str(tmp_path / "s.json")

    def act(fd):
        _old_level_up(fd, times=4)
        _old_distribute(fd, "vitality", times=99)

    resaved = _old_build_resave(new_save, act)
    for cls in CLASSES:
        cls_data = m.FIGHTER_CLASSES[cls]
        monkeypatch.setitem(cls_data, "points_per_level",
                            cls_data["points_per_level"] - 1)
        monkeypatch.setitem(cls_data, "base_str", cls_data["base_str"] + 2)
    eng = _load(path, resaved)
    for f, fd in zip(eng.fighters, resaved["fighters"]):
        _assert_budget(f)
        assert f.unused_points < 0, "over-spent at the new balance: a debt"
        total_now = sum(getattr(f, s) for s in STATS) + f.unused_points
        assert total_now == (sum(_base(f.fighter_class, s) for s in STATS)
                             + _earned(f))
    # ...and the result is stable from then on.
    first = _saved(eng)
    assert _cycle(path, copy.deepcopy(first)) == first


# ------------------------------------------ G. what is written for old builds

def test_fighter_dict_keeps_every_key_an_old_build_reads(new_save):
    for fd in new_save["fighters"]:
        for key, kind in MASTER_FIGHTER_KEYS.items():
            if key in MASTER_CLASS_FALLBACK_KEYS:
                assert key not in fd, f"{key}: old builds use their class data"
                continue
            assert key in fd, key
            assert type(fd[key]) is kind, (key, fd[key])
        assert set(fd["stat_alloc"]) == set(STATS)
        assert all(type(v) is int and v >= 0 for v in fd["stat_alloc"].values())
        assert fd["points_per_level"] == EXPECTED_POINTS_PER_LEVEL[fd["fighter_class"]]
        for stat in STATS:
            assert fd[stat] == _base(fd["fighter_class"], stat) + fd["stat_alloc"][stat]
        assert set(fd) == (set(MASTER_FIGHTER_KEYS)
                           - set(MASTER_CLASS_FALLBACK_KEYS)) | {"stat_alloc"}
        for item in fd["equipment"].values():
            if item:    # full snapshot: an old build may not know the id
                assert {"id", "slot", "name", "str", "agi", "vit"} <= set(item)


def test_snapshot_does_not_share_stat_alloc_with_the_fighter():
    f = Fighter(fighter_class="tank")
    snap = f.to_dict()
    f.distribute_point("strength")
    assert snap["stat_alloc"]["strength"] == 0


def test_schema_version_is_unchanged(new_save):
    assert new_save["schema_version"] == 2


# ------------------------------------------------------------------ H. gates

def test_released_ids_are_only_ever_added():
    """A save references balance data by id (class, perk, item, enchantment,
    injury, expedition). An id that shipped must stay resolvable."""
    from game.data_loader import data_loader as dl
    with open(os.path.join(DATA_DIR, "released_ids.json"),
              encoding="utf-8") as fh:
        released = json.load(fh)
    current = {
        "classes": set(dl.fighter_classes),
        "perks": {p["id"] for c in dl.fighter_classes.values()
                  for p in c.get("perk_tree", [])},
        "items": {i["id"] for pool in (dl.weapons, dl.armor, dl.accessories,
                                       dl.relics) for i in pool},
        "enchantments": set(dl.enchantments),
        "injuries": {i["id"] for i in dl.injuries},
        "expeditions": {e["id"] for e in dl.expeditions},
    }
    missing = {kind: sorted(set(released[kind]) - ids)
               for kind, ids in current.items()
               if set(released[kind]) - ids}
    assert not missing, f"released ids removed from the data: {missing}"


_COMPUTED = r"(?:unused_points|perk_points|strength|agility|vitality)"
_ASSIGNMENT = re.compile(
    r"\.%s\s*(?:[-+*/]?=(?!=))" % _COMPUTED)
_LEGACY_READ = re.compile(
    r"""\.get\(\s*["'](?:unused_points|perk_points)["']""")


# Where save dicts are read. (UI row dicts elsewhere reuse the key names.)
_SAVE_READERS = (os.path.join("game", "models"), os.path.join("game", "engine"))


def test_no_code_assigns_computed_values_or_reads_them_from_a_save():
    bad = []
    for sub in ("game", "scripts"):
        for dirpath, _dirs, files in os.walk(os.path.join(ROOT, sub)):
            reads_saves = os.path.relpath(dirpath, ROOT).startswith(_SAVE_READERS)
            for name in files:
                if not name.endswith(".py"):
                    continue
                path = os.path.join(dirpath, name)
                with open(path, encoding="utf-8") as fh:
                    for no, line in enumerate(fh, 1):
                        if _ASSIGNMENT.search(line) or (
                                reads_saves and _LEGACY_READ.search(line)):
                            bad.append(f"{os.path.relpath(path, ROOT)}:{no}: "
                                       f"{line.strip()}")
    assert not bad, "\n".join(bad)
