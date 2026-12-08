# Build: 3
"""_InventoryGridMixin — heavy _refresh_inventory_grid method."""
from ._screen_imports import *  # noqa: F401,F403


class _InventoryGridMixin:
    def _refresh_inventory_grid(self):
        grid = self.ids.get("forge_grid")
        if not grid:
            return
        # view_state is "inventory_list" here; derived flags (including
        # _show_inv_tabs=True) have already been set by on_view_state.
        engine = App.get_running_app().engine

        # Inventory tab buttons — in fixed box above scroll (rebuild only on tab change)
        tabs_box = self.ids.get("inv_tabs_box")
        tabs_key = ("inv", self.inventory_tab, self.inventory_rarity_filter,
                    self.inventory_equip_filter, self.inventory_sort, get_language())
        if tabs_box and self._needs_rebuild(self, '_tabs_box_key', tabs_key):
            tabs_box.clear_widgets()
            slot_tabs = [(s, t(k)) for s, k in [
                ("weapon", "tab_weapon"), ("armor", "tab_armor"),
                ("accessory", "tab_accessory"), ("relic", "tab_relic"), ("shard", "tab_shard"),
            ]]
            tabs_box.add_widget(build_tab_row(slot_tabs, self.inventory_tab, self.set_inventory_tab))

            if self.inventory_tab != "shard":
                rarity_tabs = [(r, t(k)) for r, k in [
                    ("all", "filter_all"), ("common", "filter_common"),
                    ("uncommon", "filter_uncommon"), ("rare", "filter_rare"),
                    ("epic", "filter_epic"), ("legendary", "filter_legendary"),
                ]]
                tabs_box.add_widget(build_tab_row(
                    rarity_tabs, self.inventory_rarity_filter, self.set_rarity_filter,
                    active_color=ACCENT_GOLD, height=dp(30),
                    chip_colors=RARITY_COLORS,
                ))
                equip_tabs = [
                    ("all", t("filter_all")),
                    ("free", t("filter_free")),
                    ("equipped", t("filter_equipped")),
                ]
                tabs_box.add_widget(build_tab_row(
                    equip_tabs, self.inventory_equip_filter, self.set_equip_filter,
                    active_color=ACCENT_CYAN, height=dp(30),
                ))
                sort_icon = "icons/ic_down.png" if self.inventory_sort == "best" else "icons/ic_up.png"
                sort_label = t("sort_best") if self.inventory_sort == "best" else t("sort_worst")
                sort_btn = MinimalButton(
                    text=sort_label, font_size=11, variant="secondary",
                    btn_color=ACCENT_BROWN, text_color=TEXT_PRIMARY,
                    size_hint_y=None, height=dp(30),
                    icon_source=sort_icon,
                )
                sort_btn.bind(on_press=self.toggle_inventory_sort)
                tabs_box.add_widget(sort_btn)

        # Shard tab — show shard counts. Render goes to forge_grid (the
        # legacy ScrollView), NOT to inventory_rv (which virtualizes item
        # cards of a different shape). So we have to force the layout to
        # hide the inventory RV and expose forge_grid. Without this, the
        # inventory RV kept its stale data from the previous tab (e.g.
        # 'relic' items would continue to show under the 'Осколки' tab).
        if self.inventory_tab == "shard":
            # Flip flags: hide inventory RV, expose forge_grid's ScrollView.
            # refresh_forge re-applies _VIEW_FLAGS unconditionally next
            # entry, so these overrides are effectively scoped to this
            # shard-tab pass.
            self._inventory_rv_active = False
            self._forge_rv_active = False
            # Wipe stale data so nothing shows through if the RV layout
            # pass lags behind our flag change.
            inv_rv = self.ids.get("inventory_rv")
            if inv_rv is not None:
                inv_rv.data = []

            tiers = range(1, SHARD_TIER_COUNT + 1)
            shard_key = (get_language(),) + tuple(engine.shards.get(t_, 0) for t_ in tiers)
            if not self._needs_rebuild(self, '_shard_grid_key', shard_key, require_children=True):
                return
            _safe_clear(grid)
            for tier in tiers:
                shard_card = BaseCard(
                    orientation="horizontal", size_hint_y=None, height=dp(48),
                    padding=[dp(12), dp(6)], spacing=dp(8),
                )
                shard_card.border_color = ACCENT_GOLD
                shard_card.add_text_row(
                    (shard_display_name(tier), sp(11), True, ACCENT_GOLD, 0.6),
                    (f"x {engine.shards.get(tier, 0)}", sp(11), True, TEXT_PRIMARY, 0.4),
                )
                grid.add_widget(shard_card)
            return

        # Non-shard tab — make sure inventory RV is back on if we just
        # came from the shard tab (flags above were force-flipped).
        self._inventory_rv_active = True

        # Build unified list: ("inv", inv_idx, item, None) or ("equip", fighter_idx, item, fighter_name)
        eq_filter = self.inventory_equip_filter
        items_list = []
        if eq_filter != "equipped":
            for idx, item in enumerate(engine.inventory):
                if item.get("slot") == self.inventory_tab:
                    if self.inventory_rarity_filter == "all" or item.get("rarity") == self.inventory_rarity_filter:
                        items_list.append(("inv", idx, item, None))
        if eq_filter != "free":
            for fi, f in enumerate(engine.fighters):
                if f.alive:
                    eq = f.equipment.get(self.inventory_tab)
                    if eq:
                        if self.inventory_rarity_filter == "all" or eq.get("rarity") == self.inventory_rarity_filter:
                            items_list.append(("equip", fi, eq, f.name))

        reverse = self.inventory_sort == "best"
        items_list.sort(key=lambda x: self._item_total_stats(x[2]), reverse=reverse)

        # The list renders through inventory_rv (always declared in
        # kv/forge_screen.kv); _inventory_rv_active is already True via
        # view_state="inventory_list".
        inv_rv = self.ids.get("inventory_rv")
        if inv_rv is None:
            return
        from game.ui_helpers import _inventory_item_to_rv_data
        inv_rv.data = [
            _inventory_item_to_rv_data(src, idx, item, fn, self)
            for src, idx, item, fn in items_list
        ]
