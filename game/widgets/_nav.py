# Build: 5
"""Widgets — NavBar, NavButton, TouchPanel."""
from ._imports import *  # noqa: F401,F403
from ._scroll import ScrollSafeButtonMixin  # noqa: F401
from ._labels import measure_text

# Level-locked nav tab: dimmer than plain inactive, so "not here yet" reads
# differently from "not selected".
_NAV_LOCKED = (0.38, 0.34, 0.42, 1)
_NAV_LOCKED_ICON = (0.30, 0.28, 0.34, 1)
# Caption font: design size, floor when shrinking a long translation to the
# button width, and a safety margin so the fitted text never touches the edge.
_NAV_FONT_SP = 9
_NAV_MIN_FONT_SP = 5
_NAV_FIT_SAFETY = 0.95


class NavBar(BoxLayout):
    """Navigation bar — set active_screen to highlight the current tab."""
    active_screen = StringProperty("arena")

    def _sync_font_sizes(self, *args):
        """Make all NavButton labels use the same (smallest) font_size."""
        buttons = [c for c in self.children if isinstance(c, NavButton)]
        if not buttons:
            return
        min_fs = min(b._text_label.font_size for b in buttons)
        for b in buttons:
            b._text_label.font_size = min_fs


class NavButton(ScrollSafeButtonMixin, ButtonBehavior, Widget):
    """Bottom nav icon button with PNG icon sprite."""

    text = StringProperty("")
    icon = StringProperty("")          # kept for compat but unused now
    icon_source = StringProperty("")   # path to PNG icon
    is_active = BooleanProperty(False)
    # Gated by player level: icon dims further and the caption is replaced
    # by the required level. The button stays visible on purpose — a locked
    # tab the player can see is a progression hook; a hidden one is nothing.
    locked = BooleanProperty(False)
    lock_level = NumericProperty(0)

    # ScrollSafeButtonMixin handles scroll protection

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._icon_img = Image(
            fit_mode="contain",
        )
        self._text_label = Label(
            text=self.text,
            font_size=sp(_NAV_FONT_SP),
            font_name='PixelFont',
            halign="center",
            valign="top",
            bold=True,
        )
        self.add_widget(self._icon_img)
        self.add_widget(self._text_label)
        self.bind(pos=self._update, size=self._update,
                  is_active=self._update, text=self._update,
                  icon_source=self._update, locked=self._update,
                  lock_level=self._update)
        self._measured = ("", 0)  # (caption, natural width at the design size)
        Clock.schedule_once(self._update, 0)

    def _update(self, *args):
        color = NAV_ACTIVE if self.is_active else NAV_INACTIVE
        if self.locked:
            color = _NAV_LOCKED
        if self.icon_source:
            self._icon_img.source = self.icon_source
            if self.locked:
                self._icon_img.color = _NAV_LOCKED_ICON
            else:
                self._icon_img.color = (
                    [1, 1, 1, 1] if self.is_active else [0.5, 0.5, 0.5, 1])
        ico_size = min(self.width * 0.7, self.height * 0.55)
        self._icon_img.size = (ico_size, ico_size)
        self._icon_img.pos = (
            self.center_x - ico_size / 2,
            self.y + self.height * 0.35,
        )

        # Locked tabs advertise the level that opens them instead of a name
        # the player cannot use yet. ASCII-only: PixelFont has no lock glyph.
        caption = f"LV {self.lock_level}" if self.locked else self.text
        self._text_label.text = caption
        self._text_label.color = list(color)
        self._text_label.pos = (self.x, self.y)
        self._text_label.size = (self.width, self.height * 0.38)
        self._text_label.text_size = (self.width, self.height * 0.38)
        # Auto-shrink the caption to the button width. The rendered texture
        # cannot tell us about overflow — text_size clamps it to the width
        # and wraps mid-word instead — so measure the unwrapped caption.
        if self.width > 0:
            natural = self._natural_caption_width(caption)
            base_fs = sp(_NAV_FONT_SP)
            if natural > self.width:
                self._text_label.font_size = max(
                    sp(_NAV_MIN_FONT_SP),
                    base_fs * self.width / natural * _NAV_FIT_SAFETY)
            else:
                self._text_label.font_size = base_fs
        # Sync all NavButton font sizes to smallest in parent NavBar.
        if isinstance(self.parent, NavBar):
            Clock.unschedule(self.parent._sync_font_sizes)
            Clock.schedule_once(self.parent._sync_font_sizes, 0)

    def _natural_caption_width(self, caption):
        """Unwrapped width of *caption* at the design size, cached per text
        (_update runs on every pos/size change)."""
        if self._measured[0] != caption:
            self._measured = (caption, measure_text(
                caption, sp(_NAV_FONT_SP), self._text_label.font_name,
                bold=True))
        return self._measured[1]


class TouchPanel(BoxLayout):
    """Panel that guarantees touch isolation between switchable views.

    - Active (disabled=False): consumes all touches within bounds, even empty
      areas, so touches never bleed through to sibling panels.
    - Inactive (disabled=True): silently blocks touches within its bounds
      without dispatching to any child.
    """

    def on_touch_down(self, touch):
        if not self.collide_point(*touch.pos):
            return False
        if not self.disabled:
            super().on_touch_down(touch)
        return True
