# Build: 2
"""Widgets — ChipRow: adaptive tab/filter chip row (fills or scrolls)."""
from kivy.effects.scroll import ScrollEffect

from ._imports import *  # noqa: F401,F403
from ._buttons import MinimalButton
from ._labels import measure_text

_CHIP_PAD_DP = 14        # horizontal padding inside one chip
_CHIP_MIN_W_DP = 44
_CHIP_SPACING_DP = 4
_ROW_SIDE_PAD_DP = 2
_ACTIVE_SCROLL_PAD_DP = 10  # breathing room when scrolling the active chip in
_DARK_TEXT = (0.12, 0.09, 0.06, 1)
_LIGHT_FILL_LUMA = 0.55


def _luma(color):
    r, g, b = color[0], color[1], color[2]
    return 0.299 * r + 0.587 * g + 0.114 * b


class ChipRow(ScrollView):
    """Horizontal chip row that never clips its labels.

    If every chip fits at natural width the chips stretch to fill the row
    (segmented-control look). If not, the row scrolls horizontally with
    content-sized chips — replacing the old fixed BoxLayout tabs whose
    labels overlapped ("CommonUncommon…") once translations got long.

    The fill-or-scroll choice is remade whenever the row's width changes:
    set_chips normally runs before the first layout pass, while the width
    is still Kivy's default, so the real decision can only happen later.
    """

    def __init__(self, **kwargs):
        kwargs.setdefault('size_hint_y', None)
        kwargs.setdefault('height', dp(36))
        kwargs.setdefault('do_scroll_x', True)
        kwargs.setdefault('do_scroll_y', False)
        kwargs.setdefault('bar_width', 0)
        kwargs.setdefault('effect_cls', ScrollEffect)
        super().__init__(**kwargs)
        self._box = BoxLayout(spacing=dp(_CHIP_SPACING_DP), size_hint=(None, 1),
                              padding=[dp(_ROW_SIDE_PAD_DP), 0])
        self.add_widget(self._box)
        self._chips = []          # [(button, natural_width)] in display order
        self._active_btn = None
        self._avail_width = None  # fixed width override from set_chips
        self.bind(width=self._layout_chips)

    def set_chips(self, chips, current, on_select, active_color=None,
                  chip_colors=None, font_size=10, avail_width=None):
        """Rebuild the row.

        chips: list of (value, label) pairs.
        current: value of the active chip.
        on_select: callable(value).
        chip_colors: optional {value: rgba} — per-chip accent (e.g. rarity
            colours); used as fill when active and border tint when not.
        avail_width: fixed width to lay out against; default is the row's
            own width, tracked as it changes.
        """
        if active_color is None:
            active_color = ACCENT_RED
        chip_colors = chip_colors or {}
        self._avail_width = avail_width

        self._box.clear_widgets()
        self._chips = []
        self._active_btn = None
        for value, label in chips:
            active = (value == current)
            accent = chip_colors.get(
                value, active_color if active else TEXT_SECONDARY)
            btn = MinimalButton(
                text=str(label), font_size=font_size,
                variant='primary' if active else 'ghost',
                btn_color=list(accent),
            )
            if active and _luma(accent) > _LIGHT_FILL_LUMA:
                btn.text_color = list(_DARK_TEXT)
            btn.bind(on_press=lambda inst, v=value: on_select(v))
            nat_w = max(dp(_CHIP_MIN_W_DP),
                        measure_text(str(label), sp(font_size), bold=True)
                        + dp(_CHIP_PAD_DP) * 2)
            self._chips.append((btn, nat_w))
            self._box.add_widget(btn)
            if active:
                self._active_btn = btn
        self._layout_chips()

    def _layout_chips(self, *args):
        """Stretch the chips across the row if they fit, else size them to
        their text and let the row scroll."""
        if not self._chips:
            return
        avail = self._avail_width if self._avail_width is not None else self.width
        total = (sum(w for _btn, w in self._chips)
                 + dp(_CHIP_SPACING_DP) * (len(self._chips) - 1)
                 + dp(_ROW_SIDE_PAD_DP) * 2)
        fits = total <= avail
        self._box.width = avail if fits else total
        for btn, nat_w in self._chips:
            if fits:
                btn.size_hint_x = 1
            else:
                btn.size_hint_x = None
                btn.width = nat_w
        if not fits and self._active_btn is not None:
            Clock.schedule_once(
                lambda dt, b=self._active_btn: b.parent and self.scroll_to(
                    b, padding=dp(_ACTIVE_SCROLL_PAD_DP), animate=False), 0)
