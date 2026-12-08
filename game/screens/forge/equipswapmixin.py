# Build: 6
"""ForgeScreen _EquipSwapMixin — extracted from monolithic screen."""
from ._screen_imports import *  # noqa: F401,F403


class _EquipSwapMixin:
    def _show_equipped_detail(self, fighter_idx, item, keep_scroll=False):
        """Detail view for an item currently equipped on a fighter.

        refresh_forge resolves `fighter_idx` by owner identity; list rows
        pass the index their data was built with.
        """
        self._enter_detail_mode()
        engine = App.get_running_app().engine
        if not 0 <= fighter_idx < len(engine.fighters):
            # A list row built before a dismissal — nothing to show.
            self._set_view("inventory_list")
            self._refresh_inventory_grid()
            return
        f = engine.fighters[fighter_idx]
        slot = item.get("slot", "weapon")
        # The two detail payloads are exclusive (see _detail_parent_view).
        self.inv_detail_idx = -1
        self._inv_detail_item = None
        self.eq_detail_fighter = fighter_idx
        self.eq_detail_slot = item.get("slot", "")
        self._eq_detail_owner = f
        self._set_view("equipped_detail")
        self._place_detail_scroll(keep_scroll)
        grid = self.ids.get("forge_grid")
        if not grid:
            return
        _safe_clear(grid)
        # Info card — tap opens a popup that names each stat in plain text
        grid.add_widget(build_item_info_card(
            item, fighter=f, equipped_on=f.name,
            on_tap=lambda *_a, it=item: show_item_stats_popup(it),
        ))
        passive_card = self._build_item_passive_card(item)
        if passive_card:
            grid.add_widget(passive_card)
        desc_card = self._build_description_card(item)
        if desc_card:
            grid.add_widget(desc_card)

        # Unequip button
        unequip_btn = MinimalButton(
            text=t("unequip_btn"), font_size=11,
            btn_color=ACCENT_RED, text_color=TEXT_PRIMARY,
            size_hint_y=None, height=dp(44),
        )
        unequip_btn.bind(on_press=lambda *a, s=slot, owner=f:
                         self._unequip_to_inventory(owner, s))
        grid.add_widget(unequip_btn)

        slot_def = SLOTS.get(slot)
        # Upgradable items: IMPROVE button (any equipment slot)
        if slot_def is not None:
            improve_btn = MinimalButton(
                text=t("improve_btn"), font_size=11,
                btn_color=ACCENT_BLUE, text_color=TEXT_PRIMARY,
                size_hint_y=None, height=dp(46),
            )
            improve_btn.bind(on_press=lambda *a: self._show_item_upgrade(item, f))
            grid.add_widget(improve_btn)

        # Enchant button — slot registry decides eligibility
        if slot_def is not None and slot_def.can_enchant:
            enchant_btn = MinimalButton(
                text=t("tab_enchant"), font_size=11,
                btn_color=ACCENT_PURPLE, text_color=TEXT_PRIMARY,
                size_hint_y=None, height=dp(46),
            )
            enchant_btn.bind(on_press=lambda *a: self._show_enchant_view(item))
            grid.add_widget(enchant_btn)

    def _unequip_to_inventory(self, owner, slot):
        """Unequip `owner`'s `slot` and open the removed item's detail."""
        app = App.get_running_app()
        engine = app.engine
        with engine.state_lock:
            fighter_idx = self._resolve_fighter_idx(engine, owner)
            before = len(engine.inventory)
            result = (engine.unequip_from_fighter(fighter_idx, slot)
                      if fighter_idx >= 0
                      else Result(False, t("item_not_found"), "not_found"))
            # unequip_from_fighter appends the removed item, so it is the
            # new last entry. A name lookup would open the first namesake
            # instead (e.g. a +0 copy of the +7 just removed).
            added_idx = (len(engine.inventory) - 1
                         if len(engine.inventory) > before else -1)
        if not result.ok:
            app.show_toast(result.message or t("not_in_battle"))
            return
        # Stay on forge — show the removed item in inventory now
        self.eq_detail_fighter = -1
        self.eq_detail_slot = ""
        self._eq_detail_owner = None
        if added_idx >= 0:
            self._show_inv_detail(added_idx)
        else:
            self._set_view("inventory_list")
            self.refresh_forge()

    def _equip_inventory_item(self, fighter_idx, item):
        """Equip inventory `item` (by identity) onto a fighter. True on success.

        The inventory index is resolved here, under state_lock together with
        the equip itself: an index captured when a view or popup was built
        can be stale by the time the button is pressed, and the async script
        worker can shift the list between a resolve and the equip.
        """
        app = App.get_running_app()
        engine = app.engine
        if engine.battle_active:
            app.show_toast(t("not_in_battle"))
            return False
        with engine.state_lock:
            inv_idx = self._resolve_inv_idx(engine, item)
            result = (engine.equip_from_inventory(fighter_idx, inv_idx)
                      if inv_idx >= 0 else None)
        if result is None:
            app.show_toast(t("item_not_found"))
            self.refresh_forge()
            return False
        if not result.ok:
            app.show_toast(result.message or t("not_in_battle"))
            return False
        return True

    def _equip_and_refresh(self, fighter_idx, item):
        """Equip the inventory item onto a specific fighter + refresh view."""
        if not self._equip_inventory_item(fighter_idx, item):
            return
        self.inv_detail_idx = -1
        self._inv_detail_item = None
        self._set_view("inventory_list")
        self.refresh_forge()

    def _equip_and_return_to_roster(self, fighter_idx, item):
        """Equip and navigate back to the fighter's Squad detail.

        Used for the empty-slot → inventory → equip flow. The user started
        on Squad; going forward to the forge pushed ("roster", ...) onto
        the nav history, then coming back to Roster would normally push
        ("forge", ...) on top — so Back would take the user INTO the forge
        instead of to the roster list.

        Fix: treat this as a Back action rather than forward navigation.
        Pop the stale ("roster", ...) frame that's already on top of the
        history (that's where we came from), and set _going_back so the
        upcoming screen change doesn't append a new frame. Net result:
        one Back from the Squad detail unwinds to whatever was before the
        user entered roster — exactly what a user who'd pressed Back from
        Forge → Roster detail would expect.
        """
        if not self._equip_inventory_item(fighter_idx, item):
            return
        app = App.get_running_app()
        # Reset forge UI state so when user enters the forge later they
        # land on the shop, not on a stale inventory-detail view.
        self._reset_forge_state()

        # Nav-history cleanup: drop the ("roster", ...) frame we pushed
        # when entering the forge, and mark the incoming screen change as
        # a back-step so it doesn't push ("forge", ...).
        history = getattr(app, '_nav_history', None)
        if history and history[-1][0] == "roster":
            history.pop()
        app._going_back = True

        roster = app.sm.get_screen("roster")
        # `_return_to_list` tells Roster.on_enter that Back should unwind
        # to the roster list (not to whatever is below Roster in nav
        # history). Without this, Back from the fighter detail skips over
        # the list and lands on Arena/Pit.
        roster._pending_state = {
            'detail_index': fighter_idx,
            '_return_to_list': True,
        }
        app.sm.current = "roster"
