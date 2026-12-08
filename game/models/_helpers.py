# Build: 9
"""models._helpers — Result namedtuple, fmt_num, rarity maps, boss name gen."""
from ._imports import *  # noqa: F401,F403
from ._scaling import DifficultyScaler


Result = namedtuple("Result", ["ok", "message", "code"], defaults=[True, "", ""])


_NUM_SUFFIXES = [
    ("Dc", 1e33),   # decillion
    ("No", 1e30),   # nonillion
    ("Oc", 1e27),   # octillion
    ("Sp", 1e24),   # septillion
    ("Sx", 1e21),   # sextillion
    ("Qi", 1e18),   # quintillion
    ("Qa", 1e15),   # quadrillion
    ("T", 1e12),    # trillion
    ("B", 1e9),     # billion
    ("M", 1e6),     # million
    ("K", 1e3),     # thousand
]


# Smallest-first: the bare number (no suffix, no decimals) is unit 0.
_NUM_UNITS = [("", 1.0)] + _NUM_SUFFIXES[::-1]
# A displayed mantissa this large belongs to the next suffix (1000K -> 1M).
_NUM_SUFFIX_STEP = 1000


def fmt_num(n):
    """Format large numbers: 1500 -> 1.5K, up to decillion (Dc).

    The suffix is chosen AFTER rounding: 999_950 is "1M", not "1000.0K", and
    9_999 is "10K", the same text 10_000 gets. A whole mantissa drops its
    ".0".
    """
    if n is None:
        return "0"
    n = float(n)
    idx = 0
    while idx + 1 < len(_NUM_UNITS) and abs(n) >= _NUM_UNITS[idx + 1][1]:
        idx += 1
    while True:
        suffix, threshold = _NUM_UNITS[idx]
        val = round(n / threshold, 1 if idx else 0)
        if abs(val) >= _NUM_SUFFIX_STEP and idx + 1 < len(_NUM_UNITS):
            idx += 1
            continue
        break
    if val == int(val):
        return f"{int(val)}{suffix}"
    return f"{val:.1f}{suffix}"


def is_permanent_injury(injury_data):
    """True if the injury described by `injury_data` is permanent.

    The single definition, by severity: a severity with no auto-heal
    threshold never heals on its own, and that is exactly what makes an
    injury permanent — it can't be bought off either. heal_cost_multiplier
    is only a PRICE: a remote balance patch may retune it, and that must not
    turn a minor injury permanent or a permanent one curable.
    """
    return injury_data.get("severity", "minor") not in SEVERITY_HEAL_THRESHOLD


def defense_mitigation(defense):
    """Fraction of incoming damage a DEF value absorbs: 0.0 — 1.0.

    The single definition of the mitigation curve. Named for DEF rather
    than "damage reduction" because Fighter.damage_reduction is a
    different, perk-sourced quantity applied on top of this one.
    battle._resolve inlines the same expression on purpose (hot path,
    documented there).
    """
    if defense <= 0:
        return 0.0
    return defense / (defense + DEFENSE_DIVISOR)


def fmt_def(defense):
    """Format DEF with damage-reduction percentage: 370 -> '370 (78%)'.

    Shows what the stat actually translates to in mitigation — a raw DEF
    number alone is meaningless to players without knowing the divisor.
    """
    return f"{fmt_num(defense)} ({int(defense_mitigation(defense) * 100)}%)"


RARITY_COMMON = "common"


RARITY_UNCOMMON = "uncommon"


RARITY_RARE = "rare"


RARITY_EPIC = "epic"


RARITY_LEGENDARY = "legendary"


RARITY_COLORS = {
    RARITY_COMMON: (0.55, 0.55, 0.50, 1),
    RARITY_UNCOMMON: (0.20, 0.72, 0.30, 1),
    RARITY_RARE: (0.25, 0.50, 0.90, 1),
    RARITY_EPIC: (0.65, 0.25, 0.85, 1),
    RARITY_LEGENDARY: (0.95, 0.75, 0.15, 1),
}


RARITY_MAX_UPGRADE = {
    RARITY_COMMON: MAX_UPGRADE_COMMON,
    RARITY_UNCOMMON: MAX_UPGRADE_UNCOMMON,
    RARITY_RARE: MAX_UPGRADE_RARE,
    RARITY_EPIC: MAX_UPGRADE_EPIC,
    RARITY_LEGENDARY: MAX_UPGRADE_LEGENDARY,
}


ENCHANTMENT_TYPES = {}


BOSS_PREFIXES = [
    "Infernal", "Abyssal", "Dread", "Void", "Doom", "Shadow", "Blood",
    "Iron", "Storm", "Flame", "Frost", "Death", "Dark", "Grim", "War",
    "Soul", "Bone", "Night", "Chaos", "Wrath", "Blight", "Hell", "Thunder",
]


BOSS_SUFFIXES = [
    "Destroyer", "Annihilator", "Overlord", "Tyrant", "Conqueror",
    "Decimator", "Executioner", "Warlord", "Champion", "Colossus",
    "Devourer", "Slayer", "Ravager", "Dominator", "Eradicator",
    "Vanquisher", "Titan", "Sovereign", "Emperor", "Nemesis",
]


ENEMY_TITLES = [
    "Pit Rat", "Chained Brute", "Sand Crawler", "Iron Fang",
    "Bone Breaker", "Blood Warden", "Doom Herald", "Warlord",
    "Shadow Titan", "The Undying",
]


def get_boss_name(tier):
    """Return a unique boss name for the given arena tier.

    Priority: JSON bosses_by_tier → procedural prefix+suffix.
    """
    from game.data_loader import data_loader
    bosses = data_loader.bosses_by_tier.get(tier)
    if bosses:
        return bosses[0].get("name", f"Boss Tier {tier}")
    idx = (tier - 1) % (len(BOSS_PREFIXES) * len(BOSS_SUFFIXES))
    prefix = BOSS_PREFIXES[idx % len(BOSS_PREFIXES)]
    suffix = BOSS_SUFFIXES[idx // len(BOSS_PREFIXES) % len(BOSS_SUFFIXES)]
    rank = (tier - 1) // (len(BOSS_PREFIXES) * len(BOSS_SUFFIXES)) + 1
    if rank > 1:
        return f"{prefix} {suffix} Mk.{rank}"
    return f"{prefix} {suffix}"


def get_max_upgrade(item):
    """Max upgrade level based on item rarity."""
    return RARITY_MAX_UPGRADE.get(item.get("rarity", "common"), 5)


def get_upgrade_tier(target_level):
    """Returns (shard_tier, shard_count) needed for upgrading to +target_level."""
    tier = (target_level - 1) // 5 + 1
    count = ((target_level - 1) % 5) + 1
    return tier, count


def item_display_name(item_dict):
    """Format item name only (upgrade & enchantment shown separately in UI)."""
    return item_dict.get("name", "?")


def shard_display_name(tier):
    """Localized name of a shard tier.

    The one lookup for it: shard_tier_<N>_name, then the generic
    shard_name_fallback. A second key family used to name the same resource
    differently on some screens (de/es).
    """
    from game.localization import t
    key = f"shard_tier_{tier}_name"
    name = t(key)
    return name if name != key else t("shard_name_fallback", tier=tier)


def calc_item_stats(item):
    """Calculate total (str, agi, vit) for any item."""
    s = item.get("str", 0)
    a = item.get("agi", 0)
    v = item.get("vit", 0)
    return s, a, v


def item_power_score(item):
    """Composite 'power' of an equipment item, for best/worst comparisons.

    Returned as a tuple so Python compares lexicographically:

      1. enchantment flag — ANY enchanted item outranks ANY unenchanted
         one (user request: enchantment beats +25).
      2. power score — base stats × upgrade multiplier
         (UPGRADE_BONUS_PER_LEVEL % per level), so two identical Abyssal
         Tridents rank +5 > +4 > +2.

    Single definition shared by the forge's best/worst sort and the
    equip_best script action, so "best" means the same thing in both.
    """
    s, a, v = calc_item_stats(item)
    lvl = item.get("upgrade_level", 0)
    power = (s + a + v) * (1 + lvl * UPGRADE_BONUS_PER_LEVEL / 100)
    has_ench = 1 if item.get("enchantment") else 0
    return (has_ench, power)


def get_dynamic_shop_items(arena_tier, surgeon_uses):
    """Generate shop items: consumables. Equipment is in the Forge."""
    from game.localization import t
    consumables = [
        {
            "id": "heal_potion", "name": t("blood_salve"),
            "desc": t("blood_salve_desc"),
            "cost": DifficultyScaler.heal_cost(arena_tier),
            "effect": {"heal": True},
        },
        {
            "id": "atk_tonic", "name": t("fury_tonic"),
            "desc": t("fury_tonic_desc"),
            "cost": int(TONIC_BASE_COST * (TONIC_TIER_EXPO ** (arena_tier - 1))),
            "effect": {"base_attack": 2},
        },
        {
            "id": "def_tonic", "name": t("stone_brew"),
            "desc": t("stone_brew_desc"),
            "cost": int(TONIC_BASE_COST * (TONIC_TIER_EXPO ** (arena_tier - 1))),
            "effect": {"base_defense": 2},
        },
        {
            "id": "injury_cure", "name": t("surgeon_kit"),
            "desc": t("surgeon_kit_desc", n=surgeon_uses),
            "cost": DifficultyScaler.surgeon_cost(surgeon_uses),
            "effect": {"cure_injury": 1},
        },
    ]

    return consumables
