# Build: 2
"""_ScrollMixin — per-tab list scroll memory and detail-page scroll placement."""
from ._screen_imports import *  # noqa: F401,F403


class _ScrollMixin:
    def _scroll_key(self):
        if self.show_inventory:
            return f"inv_{self.inventory_tab}_{self.inventory_rarity_filter}"
        return f"shop_{self.forge_tab}_{self.shop_rarity_filter}"

    def _list_scroller(self):
        """The scroller showing the current list.

        Shop and inventory lists live in their RecycleViews; forge_scroll is
        collapsed then (see kv/forge_screen.kv) and only shows a list on the
        shard tab, where both RV flags are off.
        """
        if self._forge_rv_active:
            return self.ids.get("forge_rv")
        if self._inventory_rv_active:
            return self.ids.get("inventory_rv")
        return self.ids.get("forge_scroll")

    def _save_scroll(self):
        sv = self._list_scroller()
        if sv:
            self._scroll_positions[self._scroll_key()] = sv.scroll_y

    def _restore_scroll(self):
        sv = self._list_scroller()
        if sv:
            pos = self._scroll_positions.get(self._scroll_key(), 1.0)
            Clock.schedule_once(lambda dt: setattr(sv, 'scroll_y', pos), 0)

    def _place_detail_scroll(self, keep):
        """Top of the page for a fresh detail, current offset for a redraw.

        The redraw rebuilds forge_grid, so the offset is put back on the next
        frame, after the layout has the new content height — set now, it
        would be clamped against the stale one.
        """
        sv = self.ids.get("forge_scroll")
        if not sv:
            return
        if keep:
            y = sv.scroll_y
            Clock.schedule_once(lambda dt: setattr(sv, 'scroll_y', y), 0)
        else:
            sv.scroll_y = 1
