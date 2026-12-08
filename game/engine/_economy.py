# Build: 3
"""GameEngine _EconomyMixin — extracted from monolithic engine.py."""
from game.engine._shared import *  # noqa: F401,F403
from game.engine._shared import _m, _log, _ach_module


class _EconomyMixin:
    def _diamond_item_cost(self, item):
        """Current diamond price of a DIAMOND_SHOP item — the one pricing
        rule shared by the shop listing and the purchase."""
        iid = item["id"]
        if iid == "heal_all_injuries_diamond":
            total = sum(f.injury_count for f in self.fighters if f.alive)
            return DIAMOND_HEAL_COST_PER_INJURY * max(1, total)
        if iid == "revive_token":
            # item["cost"] is the price per dead fighter, min one fighter.
            dead = sum(1 for f in self.fighters if not f.alive)
            return item["cost"] * max(1, dead)
        if iid == "extra_expedition_slot":
            return EXPEDITION_SLOT_BASE_COST * (2 ** self.extra_expedition_slots)
        return item["cost"]

    def get_diamond_shop(self):
        result = []
        for item in DIAMOND_SHOP:
            iid = item["id"]
            cost = self._diamond_item_cost(item)
            affordable = self.diamonds >= cost
            entry = {**item, "cost": cost}
            if iid == "heal_all_injuries_diamond":
                affordable = affordable and any(
                    f.injury_count for f in self.fighters if f.alive)
            elif iid == "revive_token":
                affordable = affordable and any(not f.alive for f in self.fighters)
            elif iid == "extra_expedition_slot":
                n = self.extra_expedition_slots
                if n > 0:
                    entry["desc"] = item["desc"] + f" [{t('level_n', n=n)}]"
            entry["affordable"] = affordable
            result.append(entry)
        return result

    def buy_diamond_item(self, item_id):
        item = next((i for i in DIAMOND_SHOP if i["id"] == item_id), None)
        if not item:
            return Result(False, t("not_found_err"), "not_found")

        if item_id == "name_change":
            # Special: don't charge yet — UI will show popup, then call
            # rename_fighter (which charges). Refuse up front when the
            # player cannot afford it, so the popup never opens for a
            # rename that is bound to fail.
            if self.diamonds < RENAME_COST_DIAMONDS:
                return Result(False, t("not_enough_diamonds"), "not_enough_diamonds")
            return Result(True, "", "name_change")

        cost = self._diamond_item_cost(item)

        if item_id == "revive_token":
            dead = [f for f in self.fighters if not f.alive]
            if not dead:
                return Result(False, t("no_dead_fighters"), "no_dead")
            if self.diamonds < cost:
                return Result(False, t("not_enough_diamonds"), "not_enough_diamonds")
            self.diamonds -= cost
            for f in dead:
                f.alive = True
                f.injuries = []
                f.hp = f.max_hp
            # The roster lives again: a defeat popup still pending from the
            # wipe must not end the run the player just paid to save.
            self._pending_reset = False
            self._mark_dirty()
            self.save()
            return Result(True, t("revived_all_msg", n=len(dead)))

        if item_id == "heal_all_injuries_diamond":
            total_injuries = sum(f.injury_count for f in self.fighters if f.alive)
            if total_injuries == 0:
                return Result(False, t("no_injuries"), "no_injuries")
            if self.diamonds < cost:
                return Result(False, t("not_enough_diamonds"), "not_enough_diamonds")
            self.diamonds -= cost
            # Premium cure: unlike the gold heal_all_injuries, this one also
            # removes permanent injuries (the item promises ALL injuries).
            for f in self.fighters:
                if f.alive and f.injuries:
                    f.injuries = []
                    if f.hp > f.max_hp:
                        f.hp = f.max_hp
            self.total_injuries_healed += total_injuries
            self._mark_dirty()
            self.save()
            return Result(True, t("all_injuries_healed", n=total_injuries))

        if item_id == "extra_expedition_slot":
            if self.diamonds < cost:
                return Result(False, t("not_enough_diamonds"), "not_enough_diamonds")
            self.diamonds -= cost
            self.extra_expedition_slots += 1
            self.save()
            return Result(True, t("expedition_slots", n=1 + self.extra_expedition_slots))

        if item_id == "golden_armor":
            if self.diamonds < cost:
                return Result(False, t("not_enough_diamonds"), "not_enough_diamonds")
            self.diamonds -= cost
            legendary_ids = ["blade_of_ruin", "dragonscale", "crown_of_ash"]
            for lid in legendary_ids:
                itm = next((i for i in _m.ALL_FORGE_ITEMS if i["id"] == lid), None)
                if itm:
                    self.inventory.append(dict(itm))
            self.save()
            return Result(True, t("golden_set_bought"))

        # Every DIAMOND_SHOP id has its own branch above; an id without one
        # is a data/code mismatch — refuse rather than take diamonds for
        # an item that does nothing.
        _log.warning("[ENGINE] diamond item %r has no purchase handler", item_id)
        return Result(False, t("not_found_err"), "not_found")

    def should_show_interstitial(self):
        if self.ads_removed:
            return False
        return self.wins > 0 and self.wins % 5 == 0

    def should_show_banner(self):
        return not self.ads_removed

    def purchase_remove_ads(self):
        self.ads_removed = True

    def purchase_diamonds(self, bundle_id):
        bundle = next((b for b in DIAMOND_BUNDLES if b["id"] == bundle_id), None)
        if bundle:
            self.diamonds += bundle["diamonds"]
            return Result(True, t("diamonds_earned", n=bundle['diamonds']))
        return Result(False, "", "not_found")

    def restore_purchases(self, purchase_ids: list[str]):
        for pid in purchase_ids:
            if pid == "remove_ads": self.ads_removed = True
