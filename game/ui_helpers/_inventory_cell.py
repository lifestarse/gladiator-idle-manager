# Build: 6
"""InventoryCardView — inventory grid cell (RecycleView viewclass)."""
from ._imports import *  # noqa: F401,F403
from ._item_cell import ITEM_INFO_CARD_H, ItemInfoCardMixin, fit_width_label
from ._layouts import _bind_long_tap

_INVENTORY_ICON_SIZE = dp(40)


class InventoryCardView(ItemInfoCardMixin, RecycleDataViewBehavior, BoxLayout):
    """RecycleView viewclass for inventory item cards."""

    def __init__(self, **kwargs):
        kwargs.setdefault('orientation', 'vertical')
        kwargs.setdefault('size_hint_y', None)
        kwargs.setdefault('height', ITEM_INFO_CARD_H)
        super().__init__(**kwargs)
        self._iid = ''
        self._mode = 'inv'      # 'inv' or 'equip'
        self._idx = 0           # inv_idx or fighter_idx
        self._slot = ''         # needed for equipped detail lookup
        self._forge_screen = None

        self.add_widget(self._build_item_info(_INVENTORY_ICON_SIZE,
                                              size_hint_y=1))
        # Row 2 extra: who wears it — added in refresh_view_attrs when set.
        self._eq_lbl = fit_width_label(font_size=sp(11), bold=True,
                                       color=list(ACCENT_CYAN), halign="left")

        _bind_long_tap(self._info, lambda w: self._on_tap())

    def refresh_view_attrs(self, rv, index, data):
        self._iid = data.get('iid', '')
        self._mode = data.get('mode', 'inv')
        self._idx = data.get('idx', 0)
        self._slot = data.get('slot', '')
        self._forge_screen = data.get('_forge')
        self._refresh_item_info(data)

        # Row 2 equipped_on — add/remove label as needed
        eq_on = data.get('equipped_on', '')
        if self._eq_lbl.parent is None and eq_on:
            self._row2.add_widget(self._eq_lbl)
        elif self._eq_lbl.parent and not eq_on:
            self._row2.remove_widget(self._eq_lbl)
        self._eq_lbl.text = eq_on

    def _on_tap(self):
        if not self._forge_screen:
            return
        if self._mode == 'inv':
            self._forge_screen._show_inv_detail(self._idx)
        elif self._mode == 'equip':
            # Look up the live item dict from engine
            from kivy.app import App
            f = App.get_running_app().engine.fighters[self._idx]
            item = f.equipment.get(self._slot)
            if item:
                self._forge_screen._show_equipped_detail(self._idx, item)
