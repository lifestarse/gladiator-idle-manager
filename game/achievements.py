# Build: 13
"""
Achievement system — earn diamonds for milestones.
Diamonds are premium currency for special features.
"""

import logging
from game.achievements_checks import _build_check

_log = logging.getLogger(__name__)




def build_achievements_from_json(json_list):
    """Convert JSON achievement list to runtime format with check functions."""
    result = []
    for entry in json_list:
        condition = entry.get("condition")
        if not condition:
            continue
        ach = {
            "id": entry["id"],
            "name": entry["name"],
            "desc": entry["desc"],
            "diamonds": entry["diamonds"],
            "check": _build_check(condition),
        }
        result.append(ach)
    return result


# --- Achievement definitions (built-in fallback) ---
#
# Used only when data/achievements.json failed to load (wiringmixin replaces
# the list in place otherwise). Stored as the same condition dicts the JSON
# uses and built by the same _build_check, so the fallback can never drift
# into different rules (it used to count per-run wins instead of lifetime
# ones, and skip the legacy-log check for Void Rift).

_FALLBACK_ACHIEVEMENTS_DATA = [
    # Combat achievements
    {"id": "first_blood", "name": "First Blood",
     "desc": "Win your first battle", "diamonds": 50,
     "condition": {"type": "wins_gte", "value": 1}},
    {"id": "warrior_10", "name": "Seasoned Warrior",
     "desc": "Win 10 battles", "diamonds": 75,
     "condition": {"type": "wins_gte", "value": 10}},
    {"id": "warrior_50", "name": "Arena Veteran",
     "desc": "Win 50 battles", "diamonds": 100,
     "condition": {"type": "wins_gte", "value": 50}},
    {"id": "warrior_200", "name": "Living Legend",
     "desc": "Win 200 battles", "diamonds": 150,
     "condition": {"type": "wins_gte", "value": 200}},
    {"id": "boss_slayer", "name": "Boss Slayer",
     "desc": "Defeat your first boss", "diamonds": 100,
     "condition": {"type": "bosses_killed_gte", "value": 1}},
    {"id": "boss_10", "name": "Titan Breaker",
     "desc": "Defeat 10 bosses", "diamonds": 150,
     "condition": {"type": "bosses_killed_gte", "value": 10}},

    # Progression
    {"id": "tier_5", "name": "Rising Star",
     "desc": "Reach arena tier 5", "diamonds": 75,
     "condition": {"type": "tier_gte", "value": 5}},
    {"id": "tier_10", "name": "Pit Champion",
     "desc": "Reach arena tier 10", "diamonds": 100,
     "condition": {"type": "tier_gte", "value": 10}},
    {"id": "tier_20", "name": "Warlord",
     "desc": "Reach arena tier 20", "diamonds": 150,
     "condition": {"type": "tier_gte", "value": 20}},

    # Roster
    {"id": "recruit_3", "name": "Squad Leader",
     "desc": "Have 3 fighters alive", "diamonds": 50,
     "condition": {"type": "fighters_alive_gte", "value": 3}},
    {"id": "recruit_6", "name": "War Band",
     "desc": "Have 6 fighters alive", "diamonds": 75,
     "condition": {"type": "fighters_alive_gte", "value": 6}},
    {"id": "recruit_10", "name": "Legion Commander",
     "desc": "Have 10 fighters alive", "diamonds": 100,
     "condition": {"type": "fighters_alive_gte", "value": 10}},
    {"id": "level_10", "name": "Master Trainer",
     "desc": "Train a fighter to Lv.10", "diamonds": 100,
     "condition": {"type": "fighter_level_gte", "value": 10}},
    {"id": "level_20", "name": "Grand Master",
     "desc": "Train a fighter to Lv.20", "diamonds": 150,
     "condition": {"type": "fighter_level_gte", "value": 20}},

    # Economy
    {"id": "gold_1k", "name": "Coin Collector",
     "desc": "Earn 1,000 total gold", "diamonds": 50,
     "condition": {"type": "total_gold_gte", "value": 1000}},
    {"id": "gold_10k", "name": "Wealthy",
     "desc": "Earn 10,000 total gold", "diamonds": 75,
     "condition": {"type": "total_gold_gte", "value": 10000}},
    {"id": "gold_100k", "name": "Tycoon",
     "desc": "Earn 100,000 total gold", "diamonds": 100,
     "condition": {"type": "total_gold_gte", "value": 100000}},

    # Death & danger
    {"id": "first_death", "name": "Blood Price",
     "desc": "Lose a fighter to permadeath", "diamonds": 50,
     "condition": {"type": "total_deaths_gte", "value": 1}},
    {"id": "graveyard_5", "name": "Grave Digger",
     "desc": "Lose 5 fighters to permadeath", "diamonds": 75,
     "condition": {"type": "total_deaths_gte", "value": 5}},
    {"id": "survivor", "name": "Scarred Survivor",
     "desc": "Have a fighter survive with 5+ injuries", "diamonds": 100,
     "condition": {"type": "fighter_injuries_gte", "value": 5}},

    # Equipment & relics
    {"id": "first_equip", "name": "Armed & Ready",
     "desc": "Equip any item from the Anvil", "diamonds": 50,
     "condition": {"type": "has_equipped_item", "value": True}},
    {"id": "legendary_equip", "name": "Legendary Wielder",
     "desc": "Equip a legendary item", "diamonds": 100,
     "condition": {"type": "has_equipped_rarity", "value": "legendary"}},
    {"id": "relic_hunter", "name": "Relic Hunter",
     "desc": "Collect 5 relics", "diamonds": 75,
     "condition": {"type": "relics_collected_gte", "value": 5}},
    {"id": "relic_hoarder", "name": "Relic Hoarder",
     "desc": "Collect 20 relics", "diamonds": 100,
     "condition": {"type": "relics_collected_gte", "value": 20}},

    # Expeditions
    {"id": "explorer", "name": "Explorer",
     "desc": "Complete 10 expeditions", "diamonds": 75,
     "condition": {"type": "expeditions_completed_gte", "value": 10}},
    {"id": "void_walker", "name": "Void Walker",
     "desc": "Return alive from the Void Rift", "diamonds": 150,
     "condition": {"type": "expedition_completed_specific",
                   "value": "void_rift"}},

    # Story — story_chapter counts COMPLETED chapters (0 at start).
    {"id": "ch1_complete", "name": "Chapter I",
     "desc": "Complete the first story chapter", "diamonds": 100,
     "condition": {"type": "story_chapter_gte", "value": 1}},
    {"id": "ch3_complete", "name": "Chapter III",
     "desc": "Complete story chapter 3", "diamonds": 100,
     "condition": {"type": "story_chapter_gte", "value": 3}},
    {"id": "story_complete", "name": "The End...?",
     "desc": "Complete the main story", "diamonds": 150,
     "condition": {"type": "story_chapter_gte", "value": 6}},
]

# A list object that wiringmixin mutates IN PLACE — never rebind it.
ACHIEVEMENTS = build_achievements_from_json(_FALLBACK_ACHIEVEMENTS_DATA)
