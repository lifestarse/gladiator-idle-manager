# Build: 10
"""Registries of read-only fields and side-effect actions exposed to scripts.

All callables receive the live engine for side effects. They MUST be:
- Idempotent (re-applying yields no change after the first effect).
- No-op when preconditions fail (e.g. start_arena_battle while battle_active).
- Tolerant of minimal stub engines: each engine method is looked up with
  getattr + callable() under its one real name (tests/test_scripting_actions_e2e
  pins those names against a real GameEngine), so a stub lacking it no-ops.

Do NOT catch exceptions around the engine calls below. `_exec_Action` already
wraps every action and re-raises as ScriptError naming the action; ScriptManager
records that in `last_errors` / `RunStats.error`, which the Scripts screen shows.
A `except Exception: pass` here lands *under* that pipeline and makes a failed
action indistinguishable from one that legitimately no-oped — the player sees a
program that "ran" and changed nothing, with no trace anywhere. The getattr /
callable guards above each call are what handles a missing engine API; the call
itself failing is a real error and must travel.
"""
from __future__ import annotations
import time
from typing import Callable, Any

import game.models as _m
from game.constants import EVENT_LOG_MAX
from game.slots import EQUIPMENT_SLOTS
from .ast_nodes import Const

# Event-log "type" for lines a player's own script emits. Named so the
# log UI's label/colour tables and the i18n key gate can refer to it
# without re-hardcoding the string.
SCRIPT_EVENT_TYPE = "script"


# ---------- field accessors ----------

def _hp_pct(f) -> float:
    max_hp = max(1, getattr(f, "max_hp", 1))
    return max(0.0, getattr(f, "hp", 0) / max_hp * 100.0)


def _has_any_injury(f) -> bool:
    inj = getattr(f, "injuries", None)
    if inj is None:
        return False
    try:
        return len(inj) > 0
    except TypeError:
        return bool(inj)


def _has_slot(f, slot: str) -> bool:
    """True iff the fighter has something in `slot`. Works for both
    fighter.equipment dict and direct slot attributes (test stubs)."""
    eq = getattr(f, "equipment", None)
    if isinstance(eq, dict):
        return eq.get(slot) is not None
    return getattr(f, slot, None) is not None


BUILTIN_FIELDS: dict[str, Callable[[Any], Any]] = {
    # numeric
    "hp":         lambda f: getattr(f, "hp", 0),
    "max_hp":     lambda f: getattr(f, "max_hp", 0),
    "hp_pct":     _hp_pct,
    "fatigue":    lambda f: getattr(f, "fatigue", 0),
    "stamina":    lambda f: getattr(f, "stamina", 100),
    "level":      lambda f: getattr(f, "level", 1),
    "strength":   lambda f: getattr(f, "strength", 0),
    "agility":    lambda f: getattr(f, "agility", 0),
    "vitality":   lambda f: getattr(f, "vitality", 0),
    # bool
    "is_active":      lambda f: bool(getattr(f, "is_active", True)),
    "is_exhausted":   lambda f: bool(getattr(f, "is_exhausted", False)),
    "available":      lambda f: bool(getattr(f, "available", True)),
    "alive":          lambda f: bool(getattr(f, "alive", True)),
    "has_any_injury": _has_any_injury,
    "has_weapon":     lambda f: _has_slot(f, "weapon"),
    "has_armor":      lambda f: _has_slot(f, "armor"),
    "has_accessory":  lambda f: _has_slot(f, "accessory"),
    "has_relic":      lambda f: _has_slot(f, "relic"),
    # str
    "name":         lambda f: getattr(f, "name", ""),
    "fighter_class": lambda f: getattr(f, "fighter_class", ""),
}


# This game has no floor / depth progression. ``current_floor`` stays in the
# registry so programs written against the older field vocabulary keep loading
# instead of erroring on every run; it reads as this constant.
_NO_FLOOR = 0


def _engine_attr(attr: str, default, transform: Callable[[Any], Any] | None = None):
    """Build an engine-field accessor that reads a single engine attribute.

    The script language's field names are not always the engine's attribute
    names (``victories`` -> ``total_wins``), so the mapping has to be written
    down somewhere. Writing it down *here*, as ``engine_attr`` on the returned
    callable, keeps it machine-checkable: tests/test_scripting_engine_fields.py
    asserts every recorded attribute exists on a real GameEngine. Without that
    marker a mistyped attribute name reads its ``default`` forever, in every
    script, with no exception and no log line.

    ``default`` covers the stub engines that scripting is also run against; it
    is not a licence for the attribute to be absent from the real engine.
    """
    def read(engine):
        value = getattr(engine, attr, default)
        return value if transform is None else transform(value)
    read.engine_attr = attr
    return read


def _slot_count(slot: str) -> Callable[[Any], int]:
    """Count inventory entries sitting in `slot`."""
    def count(inventory) -> int:
        return sum(1 for it in (inventory or ())
                   if isinstance(it, dict) and it.get("slot") == slot)
    return count


BUILTIN_ENGINE_FIELDS: dict[str, Callable[[Any], Any]] = {
    # numeric
    "gold":             _engine_attr("gold", 0),
    "diamonds":         _engine_attr("diamonds", 0),
    "victories":        _engine_attr("total_wins", 0),
    "current_tier":     _engine_attr("arena_tier", 1),
    "fighter_count":    _engine_attr("fighters", (), len),
    "active_count":     _engine_attr("fighters", (), lambda fs: sum(
        1 for f in fs if getattr(f, "is_active", True))),
    "available_count":  _engine_attr("fighters", (), lambda fs: sum(
        1 for f in fs if getattr(f, "available", True))),
    "current_floor":    lambda engine: _NO_FLOOR,
    "inventory_size":   _engine_attr("inventory", (), lambda inv: len(inv or ())),
    "inv_weapons":      _engine_attr("inventory", (), _slot_count("weapon")),
    "inv_armor":        _engine_attr("inventory", (), _slot_count("armor")),
    "inv_accessories":  _engine_attr("inventory", (), _slot_count("accessory")),
    "inv_relics":       _engine_attr("inventory", (), _slot_count("relic")),
    # bool
    "battle_active":    _engine_attr("battle_active", False, bool),
    "expedition_active": _engine_attr("fighters", (), lambda fs: any(
        getattr(f, "on_expedition", False) for f in fs)),
}


# ---------- value-returning calls ----------

# (min, max) argument count per value-returning call; None = unbounded. One
# table for the runtime check below and for the editor's argument list, which
# trims / pads the arguments when the player switches function.
BUILTIN_CALL_ARITY: dict[str, tuple[int, int | None]] = {
    "len": (1, 1),
    "min": (1, None),
    "max": (1, None),
    "abs": (1, 1),
}


def _check_arity(name: str, args: list) -> None:
    lo, hi = BUILTIN_CALL_ARITY[name]
    if hi == lo and len(args) != lo:
        raise ValueError(f"{name}() takes exactly {lo} arg")
    if len(args) < lo:
        raise ValueError(f"{name}() takes at least {lo} arg")
    if hi is not None and len(args) > hi:
        raise ValueError(f"{name}() takes at most {hi} args")


def _len(args):
    _check_arity("len", args)
    a = args[0]
    if a is None:
        return 0
    return len(a)


def _min(args):
    _check_arity("min", args)
    return min(args)


def _max(args):
    _check_arity("max", args)
    return max(args)


def _abs(args):
    _check_arity("abs", args)
    return abs(args[0])


BUILTIN_CALLS: dict[str, Callable[[list], Any]] = {
    "len": _len,
    "min": _min,
    "max": _max,
    "abs": _abs,
}


# ---------- side-effect actions ----------

def _bench(engine, fighter):
    if fighter is None:
        return
    if getattr(fighter, "is_active", True):
        fighter.is_active = False


def _rest(engine, fighter):
    """Apply one "skipped battle" worth of recovery to the fighter.

    Routes through engine.rest_fighter(), which runs the routine the engine
    applies every battle to fighters that didn't participate
    (Fighter.apply_battle_skipped) — at most once per fighter per arena
    battle, so a script loop can't turn it into an instant, unlimited
    refill + injury heal. Calling it from a script lets long-running
    farm programs work even with a single fighter — without it, scripted
    battles drain stamina to 0 in ~10 fights, then push fatigue to 100
    in ~10 more, at which point ``available`` flips to False and the
    farm silently no-ops until the player notices.

    Idempotent: a second rest before the next battle ends is a no-op.
    """
    if fighter is None:
        return
    fn = getattr(engine, "rest_fighter", None)
    if callable(fn):
        fn(fighter)


def _activate(engine, fighter):
    if fighter is None:
        return
    if not getattr(fighter, "is_active", True):
        fighter.is_active = True


def _unequip_all(engine, fighter):
    """Unequip every slot the fighter has equipped.

    Routes through ``engine.unequip_from_fighter(idx, slot)`` because the real
    engine API takes a fighter index, not a Fighter object, and writes through
    the ``equipment`` dict (Fighter instances don't have direct ``.weapon``/
    ``.armor`` attributes). The old getattr-based fallback would call setattr
    on attributes that don't exist on the real Fighter dataclass and silently
    do nothing — fixed here so the action actually works.
    """
    if fighter is None:
        return
    fidx = _find_fighter_idx(engine, fighter)
    if fidx < 0:
        return
    fn = getattr(engine, "unequip_from_fighter", None)
    if not callable(fn):
        return
    eq = getattr(fighter, "equipment", None)
    if not isinstance(eq, dict):
        return
    for slot, item in list(eq.items()):
        if item is not None:
            fn(fidx, slot)


def _unequip_slot(engine, fighter, slot):
    """Unequip a single slot via ``engine.unequip_from_fighter``."""
    if fighter is None or not isinstance(slot, str):
        return
    if slot not in _VALID_SLOTS:
        return
    fidx = _find_fighter_idx(engine, fighter)
    if fidx < 0:
        return
    fn = getattr(engine, "unequip_from_fighter", None)
    if not callable(fn):
        return
    fn(fidx, slot)


def _start_arena_battle(engine):
    """Begin an arena battle AND resolve it synchronously.

    Three steps required to make scripted farming actually produce gold:

    1. ``engine.refresh_arena_preview()`` — REQUIRED. ``start_auto_battle``
       reads ``engine.preview_enemies`` directly. In the UI flow,
       ``ArenaScreen._check_battle_end()`` re-spawns the preview after
       every victory; scripts run outside that callback, so without an
       explicit respawn the second scripted battle reuses the previous
       battle's enemies — already at hp=0 — and ``any_enemies_alive()``
       returns False at the very first phase, declaring instant VICTORY
       with ``gold_earned=0`` and no ``battle_destroyed`` events. That's
       why a player saw "VICTORY! +0g, 1 turn" 100 battles in a row.

       refresh_arena_preview keeps a LIVE staged boss and queued revenge
       enemies (they own their preview) and re-rolls everything else —
       including a boss that was already beaten, which would otherwise be
       "fought" again as an instant boss victory on every call.

    2. ``engine.start_auto_battle()`` puts the new battle into STARTING —
       unless nobody is available: then it starts nothing and we stop,
       since the previous battle's VICTORY/DEFEAT is still in battle_mgr
       and resolving "it" again would re-pay XP / kills / battle_log.
    3. ``engine.battle_skip()`` resolves the battle synchronously — there's
       no UI Clock when the script runs from the Scripts screen.

    The re-entrancy guard in ``_on_battle_end_scripts`` prevents recursive
    script firing when a farm-style program would otherwise restart the
    cycle from within the same call stack.
    """
    if getattr(engine, "battle_active", False):
        return
    start = getattr(engine, "start_auto_battle", None)
    if not callable(start):
        return

    refresh = getattr(engine, "refresh_arena_preview", None)
    if callable(refresh):
        refresh()

    start()
    if not getattr(engine, "battle_active", False):
        # No available fighters: start_auto_battle only returned a message.
        return
    skip = getattr(engine, "battle_skip", None)
    if callable(skip):
        skip()


def _stop_arena_battle(engine):
    fn = getattr(engine, "stop_auto_battle", None)
    if callable(fn):
        fn()


def _start_expedition(engine, tier):
    """Pick the first available fighter and send them on the first expedition
    that matches ``tier``. The real engine API is
    ``send_on_expedition(fighter_idx, expedition_id)`` — there is no
    "start by tier" shortcut, so we resolve both ourselves here. No-op when
    no available fighter, no matching expedition, or the fighter is already
    on one.
    """
    try:
        tier = int(tier)
    except (TypeError, ValueError):
        return
    get_list = getattr(engine, "get_expeditions", None)
    send_fn  = getattr(engine, "send_on_expedition", None)
    if not (callable(get_list) and callable(send_fn)):
        return
    exps = get_list() or []
    # Find a matching expedition. Expedition dicts carry "shard_tier"
    # (1..5), not "tier" — the old `ex.get("tier") == tier` check matched
    # nothing, making this action a permanent no-op. Accept either key so
    # a future schema with a real "tier" also works.
    target = None
    for ex in exps:
        if isinstance(ex, dict) and "id" in ex \
                and (ex.get("tier") == tier or ex.get("shard_tier") == tier):
            target = ex
            break
    if target is None:
        return
    # First fighter that can actually go: alive, rested, at home, and
    # meeting the expedition's min_level (send_on_expedition rejects
    # under-leveled fighters, which used to no-op the whole action).
    # NB: the real Fighter attribute is `on_expedition`, not `is_away`.
    min_level = target.get("min_level", 1)
    fighters = getattr(engine, "fighters", []) or []
    fidx = -1
    for i, f in enumerate(fighters):
        if (getattr(f, "alive", True)
                and not getattr(f, "is_exhausted", False)
                and not getattr(f, "on_expedition", False)
                and getattr(f, "level", 1) >= min_level):
            fidx = i
            break
    if fidx < 0:
        return
    send_fn(fidx, target["id"])


def _stop_expedition(engine):
    """Cancel ALL running expeditions via engine.stop_expedition (the
    fighters come home without a reward)."""
    fn = getattr(engine, "stop_expedition", None)
    if callable(fn):
        fn()


def _spawn_boss(engine):
    if getattr(engine, "battle_active", False):
        return
    fn = getattr(engine, "spawn_boss_enemy", None)
    if callable(fn):
        fn()


def _log(engine, message):
    """Push a custom line into engine.event_log so the user sees their script's
    output in the in-game event panel.

    Uses the engine's canonical entry shape ``{t, type, ...}``: the event-log
    UI keys off ``type`` to pick the row's label, colour and detail
    formatter, so an entry shaped differently renders as a raw key with a
    dict dump. We append directly instead of calling ``engine._log_event``
    because scripts also run against minimal stub engines that expose
    ``event_log`` and nothing else."""
    log_list = getattr(engine, "event_log", None)
    if not isinstance(log_list, list):
        return
    log_list.append({
        "t": int(time.time()),
        "type": SCRIPT_EVENT_TYPE,
        "text": str(message),
    })
    # Engine truncates to EVENT_LOG_MAX elsewhere; mirror that so
    # scripts can't bloat the log indefinitely.
    if len(log_list) > EVENT_LOG_MAX:
        del log_list[: len(log_list) - EVENT_LOG_MAX]


# ---------- forge / inventory side-effects ----------

# The slot registry (game/slots.py) is the one source of slot ids.
_VALID_SLOTS = tuple(EQUIPMENT_SLOTS)


def _find_fighter_idx(engine, fighter):
    if fighter is None:
        return -1
    fs = getattr(engine, "fighters", []) or []
    for i, f in enumerate(fs):
        if f is fighter:
            return i
    return -1


def _affordable_forge_items(engine, slot):
    """Return all affordable forge items with matching slot, or [] when the
    slot is invalid or the engine has no forge API. Centralised so the four
    buy_* siblings stay in lockstep.
    """
    if slot not in _VALID_SLOTS:
        return []
    get_items = getattr(engine, "get_forge_items", None)
    if not callable(get_items):
        return []
    items = get_items()
    return [
        i for i in items
        if isinstance(i, dict)
        and i.get("slot") == slot
        and i.get("affordable")
    ]


def _buy_item(engine, slot):
    """Buy the cheapest *affordable* forge item with matching slot.

    No-op if `slot` invalid, no affordable items, or required engine
    methods are unavailable. Item lands in `engine.inventory`.
    """
    affordable = _affordable_forge_items(engine, slot)
    if not affordable:
        return
    buy_fn = getattr(engine, "buy_forge_item", None)
    if not callable(buy_fn):
        return
    cheapest = min(affordable, key=lambda i: i.get("cost", 0))
    buy_fn(cheapest["id"])


def _buy_best(engine, slot):
    """Buy the most expensive *affordable* forge item of `slot`.

    Mirror of _buy_item but picks the high end — useful when farming gold
    and wanting to convert it into the strongest equipment available right
    now rather than the cheapest filler. ``affordable`` is decided by the
    engine (it's a per-item flag returned by get_forge_items), so this
    will silently skip rarities you can't afford yet.
    """
    affordable = _affordable_forge_items(engine, slot)
    if not affordable:
        return
    buy_fn = getattr(engine, "buy_forge_item", None)
    if not callable(buy_fn):
        return
    priciest = max(affordable, key=lambda i: i.get("cost", 0))
    buy_fn(priciest["id"])


def _equip_best(engine, fighter, slot):
    """Equip the best inventory item of `slot` onto fighter (battle-blocked)
    — only if it beats what the fighter already wears there.

    "Best" is game.models.item_power_score, the same ranking the forge's
    best/worst sort uses. Comparing against the equipped item matters:
    equip_from_inventory puts the old item back into the inventory, so
    without it every call swapped a better worn item for a worse spare and
    the next call swapped them back (plus a save per swap).

    No-op if no strictly better candidate, fighter not in roster, battle in
    progress, or engine API absent.
    """
    if fighter is None or slot not in _VALID_SLOTS:
        return
    if getattr(engine, "battle_active", False):
        return
    fidx = _find_fighter_idx(engine, fighter)
    if fidx < 0:
        return
    inv = getattr(engine, "inventory", None) or []
    eq = getattr(fighter, "equipment", None)
    worn = eq.get(slot) if isinstance(eq, dict) else None
    best_idx = -1
    best_score = _m.item_power_score(worn) if isinstance(worn, dict) else None
    for idx, it in enumerate(inv):
        if not isinstance(it, dict) or it.get("slot") != slot:
            continue
        score = _m.item_power_score(it)
        if best_score is None or score > best_score:
            best_score = score
            best_idx = idx
    if best_idx < 0:
        return
    fn = getattr(engine, "equip_from_inventory", None)
    if callable(fn):
        fn(fidx, best_idx)


# ---------- fighter management actions ----------

# Defensive cap on train_to: a runaway state (e.g. infinite gold + buggy
# upgrade_gladiator that never increments level) must not deadlock the
# script. Real cost growth puts even infinite gold well below this in
# practice, so the cap only fires when something is wrong.
_TRAIN_TO_HARD_CAP = 200


def _hire(engine, class_id):
    """Hire a fighter of `class_id`. Engine handles cost / log / save.

    No-op when class_id isn't a string or the engine API is absent; the
    engine rejects classes data/fighter_classes.json doesn't define and
    insufficient gold.
    """
    if not isinstance(class_id, str):
        return
    fn = getattr(engine, "hire_gladiator", None)
    if not callable(fn):
        return
    fn(class_id)


def _train_to(engine, fighter, target_level):
    """Level a fighter up to `target_level` via repeated upgrade_gladiator.

    Stops on: target reached, upgrade_gladiator returns not-ok (typically
    not_enough_gold / fighter_dead), missing API, or hard iteration cap.
    Idempotent: if level is already >= target, does nothing.
    """
    if fighter is None:
        return
    try:
        target = int(target_level)
    except (TypeError, ValueError):
        return
    if target < 1:
        return
    fidx = _find_fighter_idx(engine, fighter)
    if fidx < 0:
        return
    fn = getattr(engine, "upgrade_gladiator", None)
    if not callable(fn):
        return
    iters = 0
    while iters < _TRAIN_TO_HARD_CAP:
        if getattr(fighter, "level", 1) >= target:
            return
        result = fn(fidx)
        if not getattr(result, "ok", False):
            return
        iters += 1


def _give_item(engine, fighter, item_id):
    """Buy `item_id` from forge and equip it on `fighter` atomically.

    Wraps engine.equip_item_on which handles gold / battle / dead-fighter
    preconditions. No-op when fighter missing, item_id falsy/non-string,
    or API absent.
    """
    if fighter is None or not isinstance(item_id, str) or not item_id:
        return
    fidx = _find_fighter_idx(engine, fighter)
    if fidx < 0:
        return
    fn = getattr(engine, "equip_item_on", None)
    if not callable(fn):
        return
    fn(fidx, item_id)


def _forge_upgrade(engine, fighter, slot):
    """Upgrade the item currently equipped in `slot` on `fighter` (uses shards).

    No-op if nothing equipped in that slot, battle in progress, or upgrade
    API not present. The engine's upgrade_item handles shard cost / max-level
    and is itself a no-op when not enough shards.
    """
    if fighter is None or slot not in _VALID_SLOTS:
        return
    if getattr(engine, "battle_active", False):
        return
    eq = getattr(fighter, "equipment", None)
    item = eq.get(slot) if isinstance(eq, dict) else getattr(fighter, slot, None)
    if not item:
        return
    fn = getattr(engine, "upgrade_item", None)
    if callable(fn):
        fn(item)


# Each entry:
#   fn           — callable(engine, *args)
#   args         — (min, max) arg-count
#   fighter_arg  — first arg is a Fighter (palette pre-fills with LocalVar("f"))
#   default_args — optional list of default Expression values for the palette
#                  to drop in when adding the block. Falls back to Const(0).
BUILTIN_ACTIONS: dict[str, dict] = {
    "bench":              {"fn": _bench,              "args": (1, 1), "fighter_arg": True},
    "activate":           {"fn": _activate,           "args": (1, 1), "fighter_arg": True},
    "rest":               {"fn": _rest,               "args": (1, 1), "fighter_arg": True},
    "unequip_all":        {"fn": _unequip_all,        "args": (1, 1), "fighter_arg": True},
    "unequip_slot":       {"fn": _unequip_slot,       "args": (2, 2), "fighter_arg": True,
                           "default_args_after_fighter": [Const("weapon")]},
    "start_arena_battle": {"fn": _start_arena_battle, "args": (0, 0), "fighter_arg": False},
    "stop_arena_battle":  {"fn": _stop_arena_battle,  "args": (0, 0), "fighter_arg": False},
    "start_expedition":   {"fn": _start_expedition,   "args": (1, 1), "fighter_arg": False,
                           "default_args": [Const(1)]},
    "stop_expedition":    {"fn": _stop_expedition,    "args": (0, 0), "fighter_arg": False},
    "spawn_boss":         {"fn": _spawn_boss,         "args": (0, 0), "fighter_arg": False},
    "log":                {"fn": _log,                "args": (1, 1), "fighter_arg": False,
                           "default_args": [Const("hello")]},
    "buy_item":           {"fn": _buy_item,           "args": (1, 1), "fighter_arg": False,
                           "default_args": [Const("weapon")]},
    "buy_best":           {"fn": _buy_best,           "args": (1, 1), "fighter_arg": False,
                           "default_args": [Const("weapon")]},
    "equip_best":         {"fn": _equip_best,         "args": (2, 2), "fighter_arg": True,
                           "default_args_after_fighter": [Const("weapon")]},
    "forge_upgrade":      {"fn": _forge_upgrade,      "args": (2, 2), "fighter_arg": True,
                           "default_args_after_fighter": [Const("weapon")]},
    "hire":               {"fn": _hire,               "args": (1, 1), "fighter_arg": False,
                           "default_args": [Const("mercenary")]},
    "train_to":           {"fn": _train_to,           "args": (2, 2), "fighter_arg": True,
                           "default_args_after_fighter": [Const(10)]},
    "give_item":          {"fn": _give_item,          "args": (2, 2), "fighter_arg": True,
                           "default_args_after_fighter": [Const("")]},
}
