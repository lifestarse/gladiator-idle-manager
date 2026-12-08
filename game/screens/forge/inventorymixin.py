# Build: 4
"""ForgeScreen _InventoryMixin — extracted from monolithic screen."""
from ._screen_imports import *  # noqa: F401,F403


class _InventoryMixin:
    @staticmethod
    def _item_total_stats(item):
        """Composite 'power' score used for best/worst sort.

        Returned as a tuple so Python sorts lexicographically:

          1. enchantment flag — ANY enchanted item outranks ANY
             unenchanted one (user request: enchantment beats +25).
          2. power score — base stats × upgrade multiplier,
             capturing the 20%-per-level upgrade mechanic so two
             identical Abyssal Tridents rank +5 > +4 > +2.

        Within each (enchanted / unenchanted) group, higher power wins.
        """
        base = item.get("str", 0) + item.get("agi", 0) + item.get("vit", 0)
        lvl = item.get("upgrade_level", 0)
        power = base * (1 + lvl * UPGRADE_BONUS_PER_LEVEL / 100)
        has_ench = 1 if item.get("enchantment") else 0
        return (has_ench, power)


    def _show_shop_preview(self, item, keep_scroll=False):
        """Show read-only detail view for a shop item (no sell/equip/improve)."""
        self._enter_detail_mode()
        # view_state set to "shop_preview" by refresh_forge caller
        self._place_detail_scroll(keep_scroll)
        grid = self.ids.get("forge_grid")
        if not grid:
            return
        _safe_clear(grid)
        sub = self._item_slot_subtitle(item)

        grid.add_widget(build_item_info_card(
            item, subtitle=sub,
            on_tap=lambda *_a, it=item: show_item_stats_popup(it),
        ))
        passive_card = self._build_item_passive_card(item)
        if passive_card:
            grid.add_widget(passive_card)
        desc_card = self._build_description_card(item)
        if desc_card:
            grid.add_widget(desc_card)

    def _close_shop_preview(self):
        self._preview_item = None
        self.refresh_forge()

    def _close_inv_detail(self):
        self._reset_forge_state(keep_inventory=True)
        self.refresh_forge()
