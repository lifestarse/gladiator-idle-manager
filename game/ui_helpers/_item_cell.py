# Build: 1
"""ui_helpers._item_cell — the item info card shared by the item list cells.

ForgeCardView (shop) and InventoryCardView (inventory) show the same
three-row card — name | +level | [enchantment] | passive stars, then
slot/rarity, then the stat icons — and used to carry two copies of it.
Both now build and refresh it through ItemInfoCardMixin; each cell only
adds what is its own (the buy button, the "equipped on" label).
"""
from ._imports import *  # noqa: F401,F403
from ._widgets import item_icon_source


# Height of the item info card. Also the RecycleView row height of the
# inventory list (kv/forge_screen.kv default_size) and the base of the
# forge shop row, so it must not move without them.
ITEM_INFO_CARD_H = dp(75)

_ITEM_CARD_PADDING = [dp(10), dp(8)]
_ITEM_CARD_SPACING = dp(8)
_ITEM_ROW_SPACING = dp(4)
_ITEM_STAT_ROW_SPACING = dp(8)
_ITEM_LEVEL_W = dp(28)
_ITEM_STAT_ICON_W = dp(16)
# size_hint_y of rows 1-3 inside the text column.
_ITEM_ROW1_HINT = 0.35
_ITEM_ROW2_HINT = 0.25
_ITEM_ROW3_HINT = 0.40

_STAT_ICONS = (
    ("s", "sprites/icons/ic_str.png"),
    ("a", "sprites/icons/ic_agi.png"),
    ("v", "sprites/icons/ic_vit.png"),
)


def fit_width_label(**kwargs):
    """AutoShrinkLabel whose width follows its rendered text."""
    kwargs.setdefault('size_hint_x', None)
    kwargs.setdefault('width', 1)
    lbl = AutoShrinkLabel(**kwargs)
    lbl.bind(texture_size=lambda w, ts: setattr(w, 'width', ts[0]))
    return lbl


class ItemInfoCardMixin:
    """Builds and refreshes the shared item info card of an RV item cell.

    Exposes ``self._info`` (the BaseCard, for the cell to place and bind
    taps on) and ``self._row2`` (for cell-specific extras).
    """

    def _build_item_info(self, icon_size, **card_kwargs):
        from game.widgets import BaseCard
        self._item_icon_size = icon_size
        self._info = BaseCard(
            orientation="horizontal", padding=list(_ITEM_CARD_PADDING),
            spacing=_ITEM_CARD_SPACING, **card_kwargs,
        )
        self._item_icon = Image(
            fit_mode="contain", size_hint=(None, None),
            size=(icon_size, icon_size), pos_hint={'center_y': 0.5},
        )
        self._info.add_widget(self._item_icon)
        col = BoxLayout(orientation="vertical", spacing=_ITEM_ROW_SPACING)
        self._info.add_widget(col)

        # Row 1: name | level | enchantment | passive stars
        row1 = BoxLayout(size_hint_y=_ITEM_ROW1_HINT, spacing=_ITEM_ROW_SPACING)
        self._name_lbl = fit_width_label(font_size=sp(12), bold=True,
                                         halign="left")
        self._level_lbl = fit_width_label(
            font_size=sp(10), bold=True, color=list(ACCENT_GOLD),
            halign="left", width=_ITEM_LEVEL_W,
        )
        self._ench_lbl = fit_width_label(font_size=sp(11), bold=True,
                                         color=list(ACCENT_PURPLE),
                                         halign="left")
        # One star per passive. Width follows the text like its siblings,
        # so an item without passives contributes nothing and the row is
        # unchanged.
        self._passive_lbl = fit_width_label(font_size=sp(11), bold=True,
                                            color=list(ACCENT_AMBER),
                                            halign="left")
        for lbl in (self._name_lbl, self._level_lbl, self._ench_lbl,
                    self._passive_lbl):
            row1.add_widget(lbl)
        col.add_widget(row1)

        # Row 2: slot/rarity (cells append their own extras)
        self._row2 = BoxLayout(size_hint_y=_ITEM_ROW2_HINT,
                               spacing=_ITEM_ROW_SPACING)
        self._sr_lbl = fit_width_label(font_size=sp(11),
                                       color=list(TEXT_MUTED), halign="left")
        self._row2.add_widget(self._sr_lbl)
        col.add_widget(self._row2)

        # Row 3: stat icons — one label+icon pair per stat, plus "—"
        self._row3 = BoxLayout(size_hint_y=_ITEM_ROW3_HINT,
                               spacing=_ITEM_STAT_ROW_SPACING)
        self._stat_widgets = {}
        for key, icon_src in _STAT_ICONS:
            lbl = fit_width_label(font_size=sp(10), bold=True,
                                  color=list(ACCENT_GREEN), halign="left",
                                  valign="middle")
            ico = Image(source=icon_src, fit_mode="contain",
                        size_hint=(None, 1), width=_ITEM_STAT_ICON_W)
            self._stat_widgets[key] = (lbl, ico)
        self._no_stat_lbl = AutoShrinkLabel(
            text="—", font_size=sp(10), color=list(TEXT_MUTED), halign="left",
        )
        col.add_widget(self._row3)
        return self._info

    def _refresh_item_info(self, data):
        """Fill the card from an RV data dict; returns the rarity colour."""
        rcolor = list(data.get('rarity_color', TEXT_PRIMARY))
        self._info.border_color = rcolor

        src = item_icon_source(data.get('slot', ''), data.get('rarity', ''))
        self._item_icon.source = src
        self._item_icon.opacity = 1 if src else 0
        self._item_icon.width = self._item_icon_size if src else 0

        self._name_lbl.text = data.get('name', '')
        self._name_lbl.color = rcolor
        lvl = data.get('upgrade_level', 0)
        self._level_lbl.text = f"+{lvl}" if lvl > 0 else ""
        self._ench_lbl.text = data.get('ench_display', '')
        self._passive_lbl.text = data.get('passive_mark', '')
        self._sr_lbl.text = data.get('slot_rarity_text', '')

        # Stats row — clear and re-add only the stats that are > 0
        self._row3.clear_widgets()
        shown = False
        for key, _icon in _STAT_ICONS:
            value = data.get(key, 0)
            if value > 0:
                lbl, ico = self._stat_widgets[key]
                lbl.text = fmt_num(value)
                self._row3.add_widget(lbl)
                self._row3.add_widget(ico)
                shown = True
        if not shown:
            self._row3.add_widget(self._no_stat_lbl)
        return rcolor
