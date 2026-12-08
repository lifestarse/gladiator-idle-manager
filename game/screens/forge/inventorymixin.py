# Build: 5
"""ForgeScreen _InventoryMixin — extracted from monolithic screen."""
from ._screen_imports import *  # noqa: F401,F403
from game.models import item_power_score


class _InventoryMixin:
    @staticmethod
    def _item_total_stats(item):
        """Best/worst sort key — see game.models.item_power_score."""
        return item_power_score(item)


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
