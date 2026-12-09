"""Stress-test: add 1000 random fighters to the current roster.

Loads the real save, appends 1000 Fighter instances with random class,
level 1-25, random stat distribution. Saves back.

Closes a running game and backs up the save to a new timestamped name first
(scripts/save_safety.py).

Run:
    python scripts/fill_roster.py
"""

import os
import sys
import random

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.save_safety import SAVE_PATH, prepare_save_write
from game.engine import GameEngine
from game.models import Fighter
from game.data_loader import data_loader


CLASSES = ["mercenary", "assassin", "tank", "berserker", "retiarius", "medicus"]


def main():
    if not os.path.exists(SAVE_PATH):
        print(f"[error] No save at {SAVE_PATH}")
        return
    real_save = prepare_save_write("before_1000_fighters")

    eng = GameEngine()
    eng.SAVE_PATH = real_save
    eng.load()
    print(f"[load] before: {len(eng.fighters)} fighters")

    names_pool = data_loader.fighter_names or ["Anon"]
    random.seed()

    for _ in range(1000):
        cls = random.choice(CLASSES)
        name = random.choice(names_pool)
        lvl = random.randint(1, 25)
        f = Fighter(name=name, fighter_class=cls, level=lvl)
        # Spend every point the level earned, spread across STR/AGI/VIT.
        while f.distribute_point(
                random.choice(['strength', 'agility', 'vitality'])):
            pass
        f.hp = f.max_hp
        # 30% chance of some injuries (to test rendering)
        if random.random() < 0.3:
            injury_count = random.randint(1, 3)
            for _ in range(injury_count):
                try:
                    inj_id = data_loader.pick_random_injury(
                        {i["id"] for i in f.injuries})
                    f.injuries.append({"id": inj_id})
                except Exception:
                    break
        eng.fighters.append(f)

    eng.save()
    print(f"[save] after: {len(eng.fighters)} fighters")

    # Verify via reload
    eng2 = GameEngine()
    eng2.SAVE_PATH = real_save
    eng2.load()
    print(f"[verify] reloaded: {len(eng2.fighters)} fighters")
    from collections import Counter
    by_class = Counter(f.fighter_class for f in eng2.fighters)
    print(f"  classes: {dict(by_class)}")
    avg_level = sum(f.level for f in eng2.fighters) / len(eng2.fighters)
    print(f"  avg level: {avg_level:.1f}")
    injured = sum(1 for f in eng2.fighters if f.injuries)
    print(f"  injured: {injured}")
    print(f"  save file size: {os.path.getsize(real_save):,} bytes")


if __name__ == "__main__":
    main()
