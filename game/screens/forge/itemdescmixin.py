# Build: 8
"""_ItemDescMixin — split off to keep file under 10KB."""
from ._screen_imports import *  # noqa: F401,F403


class _ItemDescMixin:
    def _add_gated_forge_button(self, grid, feature, text, btn_color, on_open):
        """Add an IMPROVE / Enchant entry button behind a FEATURE_UNLOCKS gate.

        Locked, it stays visible and tappable (muted, labelled with the
        unlock level) and the tap explains the lock — the same contract as
        the gated nav tabs. The gate is re-checked at tap time, and the
        engine action refuses on its own too, so a stale view cannot bypass it.
        """
        engine = App.get_running_app().engine
        if engine.is_unlocked(feature):
            label, color, text_color = text, btn_color, TEXT_PRIMARY
        else:
            label = f"{text} ({t('locked_lv', n=engine.unlock_level_for(feature))})"
            color, text_color = BTN_DISABLED, TEXT_MUTED
        btn = MinimalButton(
            text=label, font_size=11,
            btn_color=color, text_color=text_color,
            size_hint_y=None, height=dp(46),
        )

        def _press(*_a):
            locked = engine.feature_lock_result(feature)
            if locked is not None:
                App.get_running_app().show_toast(locked.message)
                return
            on_open()
        btn.bind(on_press=_press)
        grid.add_widget(btn)

    @staticmethod
    def _resolve_inv_idx(engine, item):
        """Fresh inventory index of `item` by identity, or -1 if it left
        the inventory (sold/equipped, e.g. by an on_tick script) while the
        view that captured the original index sat open. Indexes captured
        at view-build time must not be trusted at action time."""
        for i, it in enumerate(engine.inventory):
            if it is item:
                return i
        return -1

    @staticmethod
    def _resolve_fighter_idx(engine, fighter):
        """Current roster index of `fighter` by identity, or -1 if gone."""
        for i, f in enumerate(engine.fighters):
            if f is fighter:
                return i
        return -1

    def _resolve_inv_detail_idx(self, engine):
        """Fresh index of the item the inventory detail is about.

        Falls back to the stored index only when no identity is known yet
        (a legacy open_item_detail(inv_idx) entry); _show_inv_detail then
        records the identity for every later refresh.
        """
        if self._inv_detail_item is None:
            return self.inv_detail_idx
        return self._resolve_inv_idx(engine, self._inv_detail_item)

    def _resolve_equipped_detail(self, engine):
        """(fighter_idx, item) the equipped detail is about, or (-1, None).

        The owner's identity wins over eq_detail_fighter: a dismissal while
        the user was away shifts indexes, and a bare index would then show
        (or crash on) somebody else's slot.
        """
        if self._eq_detail_owner is not None:
            fighter_idx = self._resolve_fighter_idx(engine, self._eq_detail_owner)
        else:
            fighter_idx = self.eq_detail_fighter
        if not 0 <= fighter_idx < len(engine.fighters):
            return -1, None
        item = engine.fighters[fighter_idx].equipment.get(self.eq_detail_slot)
        if not item:
            return -1, None
        return fighter_idx, item

    @staticmethod
    def _build_item_passive_card(item):
        """BaseCard listing the item's passive slots, or None if it has none.

        Sits above the description card in every item detail view, so a passive
        is visible without tapping through to the stats popup — it is the
        reason to pick one item over another, and burying it behind a tap made
        it invisible.

        Every authored slot renders its rule line — unlocked ones in amber,
        locked ones dimmed with the +N threshold appended (see
        game/passives/_render.py:render_slots).

        Header in PixelFont (it is a heading, and carries the amber BBCode from
        item_passive_header), rules and flavour in BodyFont — the split
        game/app/_shared.py:51 documents: PressStart2P at 11sp turns a sentence
        into a wall of noise.
        """
        from kivy.uix.label import Label

        # Gated on authored data (any slot, active or still locked), not on
        # the prose and not on "currently active only" — render_slots already
        # returns [] for an item with nothing authored (relics until their
        # passives are written), so this is the same "item id present in
        # COMPILED_PASSIVES" check the design settled on.
        slot_rows = render_slots(item)
        if not slot_rows:
            return None

        pad = dp(12)
        card = BC(orientation="vertical", size_hint_y=None, height=dp(50),
                  padding=[pad, dp(8)], spacing=dp(4))

        header = Label(
            text=t("item_passive_header"), font_size="10sp",
            font_name="PixelFont", markup=True,
            halign="left", valign="top", size_hint_y=None,
        )
        lines = []
        for row_text, unlocked, _threshold in slot_rows:
            hexcolor = bbcode_hex(ACCENT_AMBER if unlocked else TEXT_MUTED)
            lines.append(f"[color={hexcolor}]• {row_text}[/color]")
        body_text = "\n".join(lines)
        special = item.get("special_effect", "")
        if special:
            body_text = f"{body_text}\n\n{special}"
        body = Label(
            text=body_text, font_size="11sp", font_name="BodyFont",
            color=TEXT_SECONDARY, markup=True, halign="left", valign="top",
            size_hint_y=None,
        )

        def _fit(lbl):
            lbl.bind(width=lambda inst, w: setattr(inst, "text_size", (w, None)))
            lbl.bind(texture_size=lambda inst, ts: setattr(inst, "height", ts[1]))

        for lbl in (header, body):
            _fit(lbl)
            card.add_widget(lbl)

        # Card height follows its children. Both labels are size_hint_y=None,
        # so BoxLayout will not do it for us.
        def _resize(*_a):
            card.height = header.height + body.height + dp(16) + dp(4)
        header.bind(height=_resize)
        body.bind(height=_resize)
        return card

    @staticmethod
    def _build_description_card(item):
        """Return a BaseCard with item description text, or None if no description."""
        from kivy.uix.label import Label
        desc = item.get("description", "")
        if not desc:
            return None
        pad = dp(12)
        card = BC(orientation="vertical", size_hint_y=None, height=dp(50),
                  padding=[pad, dp(8)])
        lbl = Label(
            text=desc, font_size="11sp", color=TEXT_MUTED,
            halign="left", valign="top",
            size_hint_y=None,
        )
        lbl.bind(width=lambda inst, w: setattr(inst, "text_size", (w, None)))
        lbl.bind(texture_size=lambda inst, ts: setattr(inst, "height", ts[1]))
        lbl.bind(height=lambda inst, h: setattr(card, "height", h + dp(16)))
        card.add_widget(lbl)
        return card

    def _item_slot_subtitle(self, item):
        """Return the '[SLOT] [RARITY] (max +N)' subtitle, or None if not equipment."""
        slot = item.get("slot", "?")
        if slot not in SLOTS:
            return None
        rarity = item.get("rarity", "common")
        max_upg = get_max_upgrade(item)
        return (f"{t(SLOTS[slot].label_keys['upper'])} "
                f"[{t('rarity_' + rarity + '_upper')}] "
                f"{t('item_max_upgrade', n=max_upg)}")

    def _show_inv_detail(self, inv_idx, keep_scroll=False):
        """Show detail view for a single inventory item."""
        self._enter_detail_mode()
        engine = App.get_running_app().engine
        if not 0 <= inv_idx < len(engine.inventory):
            self.inv_detail_idx = -1
            self._inv_detail_item = None
            self._set_view("inventory_list")
            self._refresh_inventory_grid()
            return
        item = engine.inventory[inv_idx]
        # The two detail payloads are exclusive: _detail_parent_view (Back
        # from upgrade/enchant) decides by which one is set.
        self.eq_detail_fighter = -1
        self.eq_detail_slot = ""
        self._eq_detail_owner = None
        self.inv_detail_idx = inv_idx
        self._inv_detail_item = item
        self._set_view("inventory_detail")
        self._place_detail_scroll(keep_scroll)
        grid = self.ids.get("forge_grid")
        if not grid:
            return
        _safe_clear(grid)

        slot = item.get("slot", "?")
        slot_def = SLOTS.get(slot)
        sub = self._item_slot_subtitle(item)

        # Info card — tap opens a popup that names each stat in plain text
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

        # Action buttons row: Sell + Equip
        action_row = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(8),
                               padding=[0, dp(4)])
        sell_price = item.get("cost", 0) // 2
        sell_btn = MinimalButton(
            text=t("sell_btn", price=fmt_num(sell_price)), font_size=11,
            btn_color=ACCENT_GOLD, text_color=BG_DARK,
            icon_source="sprites/icons/ic_gold.png",
        )
        def _sell(*a, it=item):
            # Resolve + sell as one step against the async script worker,
            # which can move the inventory between the two.
            with engine.state_lock:
                idx = self._resolve_inv_idx(engine, it)
                if idx >= 0:
                    engine.sell_inventory_item(idx)
            if idx < 0:
                App.get_running_app().show_toast(t("item_not_found"))
            self.inv_detail_idx = -1
            self._inv_detail_item = None
            self._set_view("inventory_list")
            self.refresh_forge()
        sell_btn.bind(on_press=_sell)
        action_row.add_widget(sell_btn)

        equip_btn = MinimalButton(
            text=t("equip_btn"), font_size=11,
            btn_color=ACCENT_GREEN, text_color=BG_DARK,
        )
        equip_btn.bind(on_press=lambda *a: self._show_equip_fighter_popup(item))
        action_row.add_widget(equip_btn)
        grid.add_widget(action_row)

        # Upgradable items: IMPROVE button (any equipment slot is upgradable)
        if slot_def is not None:
            self._add_gated_forge_button(
                grid, "forge_upgrade", t("improve_btn"), ACCENT_BLUE,
                lambda: self._show_item_upgrade(item))

        # Enchant button (per slot registry)
        if slot_def is not None and slot_def.can_enchant:
            self._add_gated_forge_button(
                grid, "forge_enchant", t("tab_enchant"), ACCENT_PURPLE,
                lambda: self._show_enchant_view(item))

