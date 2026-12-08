# Build: 3
"""_EquipmentBuildMixin — fighter detail equipment-slot rendering.

Split from fighterbuildmixin.py to keep both files under the 10KB src
limit (CLAUDE.md). Same render path the inventory list uses; empty
slots show a placeholder card that opens the forge equip flow.
"""
from ._screen_imports import *  # noqa: F401,F403
from ._screen_imports import _m  # underscore names skipped by `import *`


class _EquipmentBuildMixin:

    def _build_fighter_equipment(self, grid, f, index, engine):
        """Add equipment slot rows to detail grid.

        Uses the same card style as the main inventory list: `name`,
        `SLOT [RARITY]` subtitle (no "max +N" suffix — that's the detail
        view), and base STR/AGI/VIT stats. No `fighter=` arg and no
        `equipped_on` badge: we're already on this fighter's own page so
        owner info would be redundant.
        """
        from game.slots import SLOTS
        from game.localization import t as tr

        for slot, icon_src in [
            ("weapon", "icons/ic_weapon.png"),
            ("armor", "icons/ic_armor.png"),
            ("accessory", "icons/ic_accessory.png"),
            ("relic", "icons/ic_accessory.png"),
        ]:
            item = f.equipment.get(slot)
            if item:
                def _open_eq(inst, fi=index, s=slot):
                    if not f.available:
                        return
                    Clock.schedule_once(
                        lambda dt: App.get_running_app().open_equipped_detail(fi, s),
                        0.05)

                card = build_item_info_card(
                    item,
                    on_tap=_open_eq if f.available else None,
                )
                grid.add_widget(card)
            else:
                from game.widgets import BaseCard
                empty_card = BaseCard(
                    orientation="horizontal", size_hint_y=None, height=dp(75),
                    padding=[dp(12), dp(8)], spacing=dp(8),
                )
                empty_card.border_color = TEXT_MUTED
                empty_card.add_widget(KvImage(
                    source=icon_src, fit_mode="contain",
                    size_hint=(None, 1), width=dp(32),
                ))
                slot_def = SLOTS.get(slot)
                slot_label = tr(slot_def.label_keys['upper']) if slot_def else slot.upper()
                empty_card.add_widget(empty_card._make_label(
                    f"{slot_label}: {tr('empty_slot')}",
                    sp(11), False, TEXT_MUTED, "left", 1,
                ))
                if f.available:
                    empty_card.bind(on_press=lambda inst, s=slot, fighter=f:
                                    Clock.schedule_once(
                                        lambda dt: self._open_empty_slot(fighter, s),
                                        0.05))
                grid.add_widget(empty_card)

    @staticmethod
    def _open_empty_slot(fighter, slot):
        """Empty-slot tap: take the player to where the slot can be filled."""
        app = App.get_running_app()
        has_free = any(it.get("slot") == slot for it in app.engine.inventory)
        sold_in_forge = any(it.get("slot") == slot for it in _m.ALL_FORGE_ITEMS)
        if not (has_free or sold_in_forge):
            # Nothing to put in the slot (relics only drop from expeditions):
            # show the slot's inventory tab rather than an empty shop tab, and
            # arm no auto-equip target.
            app.open_inventory_tab(slot)
            return
        # Stash the source fighter so the forge's equip flow auto-targets
        # them instead of opening a picker popup. The Fighter itself, not
        # its index; ForgeScreen.on_leave drops it if unused.
        app.pending_equip_target = fighter
        if has_free:
            app.open_inventory_tab(slot, equip_filter="free")
        else:
            app.open_forge_tab(slot)
