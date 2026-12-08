# Build: 3
"""ForgeScreen _UpgradeMixin — extracted from monolithic screen."""
from ._screen_imports import *  # noqa: F401,F403


class _UpgradeMixin:
    @staticmethod
    def _fighter_target_total(fighter, target):
        """Current totalized final stat on fighter for a given target."""
        if target == "atk":
            return fighter.attack
        if target == "def":
            return fighter.defense
        if target == "hp":
            return fighter.max_hp
        return 0

    def _build_upgrade_comparison_card(self, item, fighter, engine):
        """Build the stat-comparison BaseCard for an upgrade screen.

        Driven entirely by the SlotDef registry — per-slot branching collapses
        into a loop over slot.upgrade_targets, and the numbers come from the
        same Fighter methods the stat pipeline uses.
        """
        slot_id = item.get("slot", "weapon")
        slot_def = SLOTS.get(slot_id)
        if slot_def is None:
            # Non-equipment fallback (shouldn't reach the upgrade screen, but
            # leave a safe path in case data drifts).
            slot_def = SLOTS["weapon"]

        is_relic = (slot_def.id == "relic")
        rcolor = RARITY_COLORS.get(item.get("rarity", "common"), TEXT_PRIMARY)
        current_lvl = item.get("upgrade_level", 0)
        max_lvl = get_max_upgrade(item)

        # Every row has a fixed height, so the card sizes itself to them;
        # a hand-counted row total drifted from the real one and let the
        # rows spill over the Upgrade button below.
        comp_card = BC(
            orientation="vertical", size_hint_y=None,
            padding=[dp(12), dp(8)], spacing=dp(2),
        )
        comp_card.bind(minimum_height=comp_card.setter("height"))
        comp_card.border_color = rcolor
        comp_card.add_label(item_display_name(item), font_size=sp(11), bold=True,
                            color=rcolor, halign="center", height=dp(30))

        def _info_row(label, value, color=TEXT_SECONDARY):
            return comp_card.add_text_row(
                (label, sp(6), False, TEXT_MUTED, 0.5),
                (str(value), sp(7), True, color, 0.5),
                height=dp(30),
            )

        def _pool_display(stat_names):
            return "+".join(s.upper() for s in stat_names)

        def _breakdown(level, label_prefix):
            pct = level * UPGRADE_BONUS_PER_LEVEL
            div_s = f"/{slot_def.split_divisor}" if slot_def.split_divisor > 1 else ""
            # No fighter context → compact summary describing the formula.
            if not fighter:
                if is_relic:
                    # Compact single-line summary for relics (they list all 3).
                    _info_row(
                        f"{label_prefix} {t('bonus_label')}",
                        f"{pct}%{div_s} → ATK+DEF+HP",
                        ACCENT_GREEN,
                    )
                    return
                for target in slot_def.upgrade_targets:
                    mult = slot_def.mult_for(target)
                    mult_s = f"x{int(mult)}" if mult != 1.0 else ""
                    target_label = self._TARGET_LABELS.get(target, target.upper())
                    _info_row(
                        f"{label_prefix} {t('bonus_label')}",
                        f"{pct}% ({_pool_display(slot_def.pool_for(target))}){mult_s} → {target_label}",
                        ACCENT_GREEN,
                    )
                return

            # Fighter context → show pool value, computed bonus, running total.
            for target in slot_def.upgrade_targets:
                bonus = fighter.slot_upgrade_bonus_at(slot_def.id, target, level)
                mult = slot_def.mult_for(target)
                mult_s = f" x{int(mult)}" if mult != 1.0 else ""
                target_label = self._TARGET_LABELS.get(target, target.upper())
                if is_relic:
                    _info_row(
                        f"{label_prefix} {target_label} ({pct}%{div_s})",
                        f"+{bonus}",
                        ACCENT_GREEN,
                    )
                else:
                    _info_row(
                        f"{label_prefix} ({pct}% {_pool_display(slot_def.pool_for(target))}{mult_s})",
                        f"+{bonus} {target_label}",
                        ACCENT_GREEN,
                    )
                    total_val = self._fighter_target_total(fighter, target)
                    total_disp = fmt_def(total_val) if target == "def" else total_val
                    _info_row(
                        f"{t('total_label')} {target_label}",
                        total_disp,
                        ACCENT_GOLD,
                    )

        # Context rows above the breakdown: the fighter's stats each pool
        # sums (relics list three pools and keep the compact layout).
        if fighter and not is_relic:
            if "atk" in slot_def.upgrade_targets:
                strength = fighter.total_strength
                _info_row(f"STR ({strength}) x{FIGHTER_ATK_PER_STR}",
                          strength * FIGHTER_ATK_PER_STR, ACCENT_RED)
            for target in slot_def.upgrade_targets:
                pool = slot_def.pool_for(target)
                parts = "+".join(str(fighter.stat_pool((s,))) for s in pool)
                _info_row(_pool_display(pool),
                          f"{parts}={fighter.stat_pool(pool)}", TEXT_SECONDARY)

        # Base row: every primary stat the item carries — items mix them
        # (a weapon with VIT, an accessory with STR+AGI and no VIT).
        base_label_key = slot_def.label_keys.get("base", "")
        base_label = t(base_label_key) if base_label_key else ""
        item_str, item_agi, item_vit = calc_item_stats(item)
        _info_row(base_label, f"STR+{item_str} AGI+{item_agi} VIT+{item_vit}",
                  TEXT_PRIMARY)
        _breakdown(current_lvl, f"+{current_lvl}")

        if current_lvl < max_lvl:
            next_lvl = current_lvl + 1
            comp_card.add_widget(AutoShrinkLabel(
                text=f"--- +{next_lvl} ---", font_size="11sp",
                color=ACCENT_GOLD, halign="center", size_hint_y=None, height=dp(30),
            ))
            _breakdown(next_lvl, f"+{next_lvl}")
            tier, count = get_upgrade_tier(next_lvl)
            count *= slot_def.shard_multiplier
            have = engine.shards.get(tier, 0)
            cost_text = f"{count}x {shard_display_name(tier)}"
            _info_row(t("cost_label"),
                      f"{cost_text} ({t('have_label')}: {have})",
                      ACCENT_GREEN if have >= count else ACCENT_RED)
        else:
            comp_card.add_widget(AutoShrinkLabel(
                text=f"MAX +{max_lvl}", font_size="11sp", bold=True,
                color=ACCENT_GOLD, halign="center", size_hint_y=None, height=dp(30),
            ))
        return comp_card

    def _show_item_upgrade(self, item, fighter=None):
        """Universal upgrade screen for any equipment slot.

        Back returns to the detail it was opened from (_detail_parent_view).
        """
        self._enter_detail_mode()
        self._set_view("upgrade")
        grid = self.ids.get("forge_grid")
        if not grid:
            return
        _safe_clear(grid)
        engine = App.get_running_app().engine
        slot_id = item.get("slot", "weapon")
        slot_def = SLOTS.get(slot_id)
        current_lvl = item.get("upgrade_level", 0)
        max_lvl = get_max_upgrade(item)

        grid.add_widget(self._build_upgrade_comparison_card(item, fighter, engine))

        if current_lvl < max_lvl:
            tier, count = get_upgrade_tier(current_lvl + 1)
            if slot_def is not None:
                count *= slot_def.shard_multiplier
            have = engine.shards.get(tier, 0)
            can_upgrade = have >= count
            upg_btn = MinimalButton(
                text=f"{t('upgrade_btn')} +{current_lvl + 1}", font_size=11,
                btn_color=ACCENT_GREEN if can_upgrade else BTN_DISABLED,
                text_color=BG_DARK if can_upgrade else TEXT_MUTED,
                size_hint_y=None, height=dp(46),
            )
            def _do_upgrade(inst, w=item, f=fighter):
                # Shards are shared with the async script worker.
                with engine.state_lock:
                    result = engine.upgrade_item(w)
                if result.ok:
                    self._sparkle_effect(inst)
                    self._show_item_upgrade(w, f)
                else:
                    App.get_running_app().show_toast(result.message)
            upg_btn.bind(on_press=_do_upgrade)
            grid.add_widget(upg_btn)
