# Build: 26
"""
Game-wide constants — replaces magic numbers scattered across the codebase.

Naming convention: CATEGORY_NAME, e.g. HP_HEAL_DIVISOR, BATTLE_AUTO_INTERVAL.
"""

# --- Economy ---
STARTING_GOLD = 100.0
UPGRADE_BONUS_PER_LEVEL = 20   # +20% per upgrade level

# --- Battle ---
BATTLE_AUTO_INTERVAL = 0.8     # seconds between auto-battle turns at x1 speed
BATTLE_SPEED_OPTIONS = (1, 2, 4)  # auto-battle speed multipliers (turn interval
                                  # = BATTLE_AUTO_INTERVAL / speed); persisted
                                  # on the engine as battle_speed
BATTLE_END_TAP_GUARD = 0.4     # seconds after a battle resolves during which
                               # the FIGHT/STOP toggle ignores start taps —
                               # a tap aimed at STOP must not launch the next
                               # fight when the battle ends on that same tick
RUN_TOGGLE_TAP_GUARD = 0.4     # seconds after the script editor's Run/Stop
                               # toggle flips state during which it ignores
                               # taps — a tap aimed at Stop must not start a
                               # new run when the old one ended that same tick
SCORE_SUBMIT_WIN_INTERVAL = 10  # arena wins (enemies beaten) between automatic
                                # leaderboard submissions after a victory
LOW_HP_THRESHOLD = 0.35        # HP fraction below which bars turn red
POPUP_DISMISS_DELAY = 3.0      # seconds before auto-dismissing popups

# --- Player account level ---
# Account-wide progression, distinct from Fighter.level (bought with gold)
# and from arena_tier (advanced by beating bosses). Drives FEATURE_UNLOCKS.
PLAYER_MAX_LEVEL = 30
PLAYER_XP_BASE = 100           # XP needed for level 1 -> 2
PLAYER_XP_EXPO = 1.18          # each level costs 18% more than the last
# XP awards. Arena wins scale with tier so farming tier 1 cannot carry a
# player to the late unlocks; the rest are flat.
PLAYER_XP_PER_ARENA_WIN = 8
PLAYER_XP_PER_TIER = 2         # + this much per arena_tier on a win
PLAYER_XP_PER_BOSS_KILL = 60
PLAYER_XP_PER_EXPEDITION = 25
PLAYER_XP_PER_ACHIEVEMENT = 40

# --- Feature unlocks (player level gates) ---
# Single source of truth: engine.is_unlocked(feature) reads this table.
# Anything absent from the table is unlocked from level 1.
FEATURE_UNLOCKS = {
    "forge_upgrade": 2,
    "arena_boss": 3,
    "expeditions": 5,
    "battle_speed_x2": 6,
    "forge_enchant": 8,
    "lore": 10,
    "battle_speed_x4": 12,
    "scripts": 15,
}

# --- Relic / Accessory multipliers ---
# Read by game/slots.py (SLOTS registry) — the one place they take effect.
RELIC_STAT_SPLIT = 3           # relic bonus is split 3 ways (ATK/DEF/HP)
ACCESSORY_HP_MULT = 5          # accessory/relic HP upgrade pool multiplier

# --- Item data files (weapons/armor/accessories/relics.json) ---
ITEMS_KEY = "items"            # top-level key of every item file
# Item stat fields: name in data/*.json -> name the engine reads. The loader
# renames them on load (DataLoader._normalize_item), so anything that writes
# into loaded items by JSON name (the remote balance overlay) must translate
# through this same table, or its writes land on keys that no longer exist.
ITEM_STAT_FIELDS = {"base_str": "str", "base_agi": "agi", "base_vit": "vit"}

# --- Economy: diamond shop / expedition ---
RENAME_COST_DIAMONDS = 25
FIGHTER_NAME_MAX_LEN = 20      # longest name a diamond rename may set; generated
                               # names are ≤9 chars, cards size the label for ~20
EXPEDITION_SLOT_BASE_COST = 200  # doubles each purchase
DIAMOND_HEAL_COST_PER_INJURY = 10  # "Divine Surgeon": per injury, min one injury's worth

# --- Injury healing ---
INJURY_HEAL_BASE_COST = 50       # base gold cost to heal an injury

# --- Event log ---
EVENT_LOG_MAX = 200              # entries kept in engine.event_log (and saved)
BATTLE_LOG_MAX_ENTRIES = 100     # battles kept in engine.battle_log (and saved)

# --- Squad scripts ---
# How long engine.load() waits for a cancelled background script to stop
# before swapping in the loaded ScriptManager (seconds).
SCRIPT_CANCEL_JOIN_TIMEOUT = 2.0

# --- Stamina / Fatigue ---
STAMINA_MAX = 100
FATIGUE_MAX = 100
STAMINA_DRAIN_PER_BATTLE = 10
FATIGUE_GAIN_PER_BATTLE = 10
STAMINA_RECOVERY_PER_REST = 20
FATIGUE_RECOVERY_PER_REST = 20
# Out-of-battle rest: with no arena battle running or ending for this many
# seconds, every fighter gets one rest step (same amounts as a skipped battle,
# but no injury auto-heal progress). Without it recovery only ever came from
# OTHER fighters' battles, so a squad that fought together — and therefore
# tired together — hit fatigue 100 at once and could never fight again.
IDLE_REST_INTERVAL_SEC = 30

# --- Auto-heal injuries ---
# Number of skipped battles required to auto-heal an injury by severity.
# permanent injuries never auto-heal.
SEVERITY_HEAL_THRESHOLD = {
    "minor": 5,
    "moderate": 10,
    "severe": 15,
}

# --- Shard tiers ---
SHARD_TIER_COUNT = 5             # tier 1-5
# Shards handed out when an expedition that carries a shard tier returns.
# Inclusive range, rolled uniformly; the tier itself comes from SHARD_TIERS.
EXPEDITION_SHARD_MIN = 1
EXPEDITION_SHARD_MAX = 10
# Chance of a second, unrelated injury on a successful return, expressed as a
# fraction of that expedition's own "danger" value.
EXPEDITION_EXTRA_INJURY_DANGER_MULT = 0.5

# --- Fighter base stats (models.py) ---
FIGHTER_BASE_HP = 30             # base HP before vitality/level
FIGHTER_HP_PER_VIT = 8           # +8 HP per vitality point
FIGHTER_HP_PER_LEVEL = 5         # +5 HP per level above 1
FIGHTER_ATK_PER_STR = 2          # +2 ATK per strength point
FIGHTER_ATK_PER_LEVEL = 1        # +1 ATK per level above 1
FIGHTER_STARTING_POINTS = 3      # unused stat points on creation
# Primary stat -> the class-data key of its base value. A fighter's primary
# stat is that class base plus the points the player put in (stat_alloc).
FIGHTER_PRIMARY_STATS = {"strength": "base_str", "agility": "base_agi",
                         "vitality": "base_vit"}

# --- Crit / Dodge / Death (models.py) ---
CRIT_K = 25                      # agility / (agility + K)
CRIT_MULT_BASE = 1.8            # base crit damage multiplier
CRIT_MULT_PER_AGI = 0.04        # extra crit mult per agility point
DODGE_AGI_FACTOR = 0.02          # agility contribution to dodge
DODGE_DIMINISH_FACTOR = 0.6      # diminishing-returns exponent
FIGHTER_CRIT_CAP = 0.95          # max crit chance for fighters
FIGHTER_DODGE_CAP = 0.85         # max dodge chance for fighters
PERK_POINT_EVERY_N_LEVELS = 5    # earn 1 perk point every N levels
# Cost multiplier for a perk from another class's tree, unless the perk
# carries its own cross_class_cost_mult.
PERK_CROSS_CLASS_COST_MULT = 2.0

DEATH_CHANCE_BASE = 0.05         # base death chance per injury check
DEATH_CHANCE_CAP = 0.60          # hard cap on death chance

# --- Injury severity → death chance contribution ---
SEVERITY_DEATH_CHANCE = {
    "minor": 0.03,
    "moderate": 0.06,
    "severe": 0.10,
    "permanent": 0.15,
}

# --- Combat damage (models.py) ---
DAMAGE_VARIANCE_LOW = 0.70       # min damage roll multiplier
DAMAGE_VARIANCE_HIGH = 1.30      # max damage roll multiplier
DEFENSE_DIVISOR = 100            # reduction = def / (def + DIVISOR)

# --- Perk effect caps (registry: game/models/_perk_effects.py) ---
# status_resist_pct sums across sources (four perks cross-class reach 1.60).
# Without a cap 1 - resist goes negative and enrage would push a boss BELOW
# its base ATK. 0.90 is the largest pair of perks (Last Stand 0.50 + Vanish
# 0.40), so only triples get clipped.
STATUS_RESIST_CAP = 0.90
# crit_armor_pen: a crit cannot ignore more than all of the target's DEF.
CRIT_ARMOR_PEN_CAP = 1.0

# --- Item passives (game/passives/) ---
# Definitions live in data/item_passives.json, keyed "<item_id>#<n>". All
# values below are validation inputs, not balance knobs: the separator is the
# key grammar the compiler parses and the remote patcher addresses, the cap is
# how many passives one item may carry (top rarity carries the most).
PASSIVE_KEY_SEPARATOR = "#"
PASSIVE_MAX_PER_ITEM = 5
# Upgrade levels per passive slot: slot #n activates at upgrade level
# (n + 1) * step, so a rarity's slot count is its max upgrade divided by the
# step. Invariant: RARITY_MAX_UPGRADE[r] == PASSIVE_SLOT_UNLOCK_STEP *
# slot_count(r) for every rarity — asserted by tests/test_item_passives.py,
# so each rarity's LAST slot unlocks exactly at its own upgrade cap.
PASSIVE_SLOT_UNLOCK_STEP = 5

# --- Rarity max upgrade levels (models.py) ---
MAX_UPGRADE_COMMON = 5
MAX_UPGRADE_UNCOMMON = 10
MAX_UPGRADE_RARE = 15
MAX_UPGRADE_EPIC = 20
MAX_UPGRADE_LEGENDARY = 25

# --- DifficultyScaler: enemy stats (models.py) ---
ENEMY_ATK_BASE = 7
ENEMY_ATK_PER_TIER = 3
ENEMY_ATK_EXPO = 1.08
ENEMY_DEF_BASE = 2
ENEMY_DEF_PER_TIER = 2
ENEMY_DEF_EXPO = 1.06
ENEMY_HP_BASE = 35
ENEMY_HP_PER_TIER = 15
ENEMY_HP_EXPO = 1.10

# --- DifficultyScaler: economy scaling (models.py) ---
REWARD_BASE = 15
REWARD_EXPO = 1.12
HIRE_BASE = 40
HIRE_EXPO = 1.6
UPGRADE_COST_BASE = 35
UPGRADE_COST_EXPO = 1.45
HEAL_BASE = 20
SURGEON_BASE = 80
SURGEON_INFLATION = 1.25

# --- Enemy crit / dodge (models.py) ---
ENEMY_CRIT_CAP = 0.30
ENEMY_CRIT_BASE = 0.05
ENEMY_CRIT_PER_TIER = 0.015
ENEMY_DODGE_CAP = 0.20
ENEMY_DODGE_PER_TIER = 0.01
ENEMY_CRIT_MULT = 1.8

# --- Boss multipliers (models.py) ---
BOSS_TIER_OFFSET = 2
BOSS_HP_MULT = 10
BOSS_ATK_MULT = 1.5
BOSS_DEF_MULT = 1.3
BOSS_GOLD_MULT = 10
BOSS_CRIT_BONUS = 0.10
BOSS_CRIT_MIN = 0.35

# Stun (Net Throw) anti-permastun: after a stun ends on a boss, the boss
# becomes immune to fresh stuns for this many turns. Tunes downtime: with
# stun_turns=2, immunity=4 yields a 5-turn cycle (2 stunned, 3 attacks)
# = 40% boss downtime even with unlimited retiarii. Lower → more downtime.
BOSS_STUN_IMMUNITY_TURNS = 4

# Skip-mode stalemate guard (BattleManager.do_full_battle): a skipped fight in
# which neither side's total HP reaches a new low for this many turns is a
# dodge/regen lock and is forced to a defeat. A fight that is still being won
# or lost keeps setting new lows every few turns, so it never trips this.
SKIP_BATTLE_STALEMATE_TURNS = 500

# --- HP healing costs (engine.py) ---
HP_HEAL_TIER_MULT = 1.2         # heal cost scales with tier
HP_HEAL_DIVISOR = 10            # cost = missing_hp / divisor

# --- Dynamic shop: tonics (models.py) ---
TONIC_BASE_COST = 150
TONIC_TIER_EXPO = 1.10

# --- Economy tier-band scaling ---
# Blood Salve (DifficultyScaler.heal_cost) growth per tier band (lower =
# slower cost growth at high tiers). Tiers past the last band use its value.
TIER_BAND_MULT = {
    (1, 15): 1.20,     # early game: steep growth
    (16, 30): 1.12,    # mid game: moderate
    (31, 50): 1.08,    # late game: gentle
    (51, 100): 1.05,   # endgame: near-flat
}

# Role multipliers: overall stat multiplier for each enemy role
ROLE_MULT = {
    "swarm": 0.6,
    "soldier": 1.0,
    "bruiser": 1.3,
    "elite": 1.6,
    "assassin": 0.9,
    "guardian": 1.1,
}

# Role stat biases: per-stat multiplier for each role
ROLE_STAT_MULT = {
    "swarm": {"str": 1.0, "agi": 1.0, "vit": 1.0},
    "soldier": {"str": 1.0, "agi": 1.0, "vit": 1.0},
    "bruiser": {"str": 1.2, "agi": 0.8, "vit": 1.0},
    "elite": {"str": 1.1, "agi": 1.1, "vit": 1.0},
    "assassin": {"str": 1.4, "agi": 1.0, "vit": 0.6},
    "guardian": {"str": 0.7, "agi": 0.8, "vit": 1.5},
}

# Enemy role → sprite sheet key (sprites/enemies/enemy_{key}_t{n}.png).
# Sprite art ships 5 archetypes; two tanky roles share the armored look.
ENEMY_ROLE_SPRITE = {
    "swarm": "beast",
    "soldier": "common",
    "bruiser": "brute",
    "elite": "elite",
    "assassin": "archer",
    "guardian": "elite",
}
# Arena tiers are unbounded; sprite art has 5 tint tiers. A new sprite
# tier every ENEMY_SPRITE_TIER_BUCKET arena tiers, capped at _TIERS.
ENEMY_SPRITE_TIER_BUCKET = 10
ENEMY_SPRITE_TIERS = 5

# Stat bias multipliers: boost primary, reduce others
STAT_BIAS_MULT = {
    "balanced": {"str": 1.0, "agi": 1.0, "vit": 1.0},
    "str": {"str": 1.3, "agi": 0.9, "vit": 0.9},
    "agi": {"str": 0.9, "agi": 1.3, "vit": 0.9},
    "vit": {"str": 0.9, "agi": 0.9, "vit": 1.3},
}
