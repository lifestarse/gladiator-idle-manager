# Build: 3
"""Regression gate for the ui_helpers audit fixes (2026-12).

Each test pins one defect that shipped:

* bind_hold_repeat kept auto-repeating (spending gold) when the press ended
  without on_release — finger drifted past the scroll threshold or was lifted
  outside the button;
* the minimum_height→height observer was re-bound through a fresh
  ``grid.setter('height')`` partial on every rebuild, so unbind never matched
  and observers piled up on long-lived grids;
* _batch_fill_grid wiped the cache key its caller had just stored, so the
  diamond shop and hunts grids rebuilt on every refresh — and LoreScreen's
  per-tick top-bar update wiped the shop key again before it could hit;
* once those caches hit, a language switch left them on the old language;
* two hits in one frame left an HP bar's track stuck in the flash colour, and
  a flash ended by MinimalBar's own value animation never restored it;
* the indeterminate progress sweep ran 1.5 track widths past its track;
* the language picker let a late download override the player's later choice
  and refused an installed-but-outdated pack offline;
* item icons were looked up relative to the working directory.

Widgets here avoid Label/Image so the checks need no GL texture upload; the
module still needs a Kivy window on import like tests/test_imports.py.
"""
import os
import time

import pytest
from kivy.clock import Clock
from kivy.event import EventDispatcher
from kivy.properties import ListProperty, NumericProperty, StringProperty
from kivy.uix.behaviors import ButtonBehavior
from kivy.uix.gridlayout import GridLayout
from kivy.uix.widget import Widget
from kivy.weakmethod import WeakMethod

from game.widgets import MinimalBar, ScrollSafeButtonMixin
from game.ui_helpers import _layouts
from game.ui_helpers import _combat_animations
from game.ui_helpers import _language_picker as lp
from game.ui_helpers._widgets import item_icon_source
from game.screens.shared import _safe_clear, _safe_rebind

# Fast hold timings so a test runs in well under a second.
_DELAY = 0.02
_INTERVAL = 0.01
_PUMP_SECONDS = 0.25


def _pump(seconds=_PUMP_SECONDS):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        Clock.tick()
        time.sleep(0.002)


class _HoldButton(ScrollSafeButtonMixin, ButtonBehavior, Widget):
    """MinimalButton's touch stack without its label (no GL needed)."""


class _Touch:
    """The slice of MotionEvent that ButtonBehavior and the mixin read."""

    is_mouse_scrolling = False

    def __init__(self, x, y):
        self.pos = (x, y)
        self.ud = {}
        self.grab_current = None
        self.grab_list = []
        self.time_start = time.time()

    @property
    def x(self):
        return self.pos[0]

    @property
    def y(self):
        return self.pos[1]

    def grab(self, widget):
        self.grab_list.append(widget)

    def ungrab(self, widget):
        if widget in self.grab_list:
            self.grab_list.remove(widget)


def _hold(move_dy=0, release_dy=0):
    """Press, optionally drag, hold, release; report steps and finishes."""
    btn = _HoldButton(size=(100, 50), pos=(0, 0), size_hint=(None, None))
    steps, finishes = [0], [0]

    def _step():
        steps[0] += 1
        return True

    def _finish():
        finishes[0] += 1

    _layouts.bind_hold_repeat(btn, _step, _finish,
                              delay=_DELAY, interval=_INTERVAL)
    touch = _Touch(50, 25)
    btn.on_touch_down(touch)
    if move_dy:
        touch.pos = (50, 25 + move_dy)
        touch.grab_current = btn
        btn.on_touch_move(touch)
        touch.grab_current = None
    _pump()  # held: the repeat runs (unless the drag already ended it)
    held_steps = steps[0]
    touch.pos = (50, 25 + release_dy)
    # Window dispatch: the tree pass first, then every grabbing widget.
    btn.on_touch_up(touch)
    for widget in list(touch.grab_list):
        touch.grab_current = widget
        widget.on_touch_up(touch)
        touch.grab_current = None
    released_steps = steps[0]
    _pump()
    return held_steps, released_steps, steps[0], finishes[0]


def test_hold_repeat_normal_release_stops_and_finishes_once():
    held, released, after, finishes = _hold()
    assert held > 1, "holding must auto-repeat"
    assert after == released, "repeat must stop on release"
    assert finishes == 1


def test_hold_repeat_stops_when_finger_drifts_into_a_scroll():
    held, released, after, finishes = _hold(move_dy=40, release_dy=40)
    assert held == 1, "a scroll gesture ends the hold before the repeat starts"
    assert after == released == 1
    assert finishes == 1


def test_hold_repeat_stops_when_released_outside_the_button():
    _held, released, after, finishes = _hold(release_dy=200)
    assert after == released, "no on_release here, the repeat still must stop"
    assert finishes == 1


def _height_observers(grid):
    # bind() stores plain functions wrapped in a WeakMethod.
    found = []
    for cb in grid.get_property_observers('minimum_height'):
        fn = cb() if isinstance(cb, WeakMethod) else cb
        if fn is _layouts._sync_height_to_minimum:
            found.append(fn)
    return found


@pytest.mark.parametrize("cycle", ["batch_fill", "grid_batch", "safe_clear"])
def test_height_sync_does_not_stack_observers(cycle):
    grid = GridLayout(cols=1, size_hint_y=None)
    for _ in range(5):
        if cycle == "batch_fill":
            _layouts._batch_fill_grid(grid, [Widget()])
        elif cycle == "grid_batch":
            with _layouts.grid_batch(grid):
                grid.clear_widgets()
                grid.add_widget(Widget())
        else:
            _safe_clear(grid)
            grid.add_widget(Widget())
            _safe_rebind(grid)
    _pump(0.02)  # let _safe_clear's scheduled rebind run too
    total = len(grid.get_property_observers('minimum_height'))
    assert len(_height_observers(grid)) == 1
    assert total <= 2, "only kv's rule (if any) and one sync may observe"


def test_batch_fill_keeps_the_callers_cache_key():
    grid = GridLayout(cols=1)
    grid._other_key = ("stale",)
    key = ("shop", 1)
    assert _layouts._needs_rebuild(grid, '_dshop_key', key,
                                   require_children=True)
    _layouts._batch_fill_grid(grid, [Widget()], keep_key='_dshop_key')
    assert grid._other_key is None, "other producers' keys must be wiped"
    assert not _layouts._needs_rebuild(grid, '_dshop_key', key,
                                       require_children=True)


def test_cache_key_follows_the_language(monkeypatch):
    grid = GridLayout(cols=1)
    grid.add_widget(Widget())
    key = ("hunts", 1)
    monkeypatch.setattr(_layouts, "get_language", lambda: "en")
    _layouts._needs_rebuild(grid, '_exp_hunts_key', key, require_children=True)
    assert not _layouts._needs_rebuild(grid, '_exp_hunts_key', key,
                                       require_children=True)
    monkeypatch.setattr(_layouts, "get_language", lambda: "ru")
    assert _layouts._needs_rebuild(grid, '_exp_hunts_key', key,
                                   require_children=True)


def _hunts_screen():
    class _Screen:
        pass
    scr = _Screen()
    scr.ids = {"expedition_grid": GridLayout(cols=1)}
    scr.expedition_tab = "hunts"
    scr.expeditions_data = [{"id": "x"}]
    scr.status_data = []
    scr.fighters_for_send = [{"name": "A", "level": 1, "index": 0},
                             {"name": "B", "level": 1, "index": 1}]
    return scr


def test_hunts_cards_follow_a_roster_change(monkeypatch):
    """Send-popup buttons capture the fighter list, so a roster with the same
    (index, level) pairs but other fighters must rebuild the hunt cards."""
    from game.ui_helpers import _expedition
    built = []

    def fake_card(exp, fighters, screen):
        built.append([f["name"] for f in fighters])
        return Widget()
    monkeypatch.setattr(_expedition, "build_expedition_card", fake_card)
    scr = _hunts_screen()
    _expedition.refresh_expedition_grid(scr)
    _expedition.refresh_expedition_grid(scr)
    assert built == [["A", "B"]], "unchanged roster must hit the cache"
    scr.fighters_for_send = [{"name": "B", "level": 1, "index": 0},
                             {"name": "C", "level": 1, "index": 1}]
    _expedition.refresh_expedition_grid(scr)
    assert built[-1] == ["B", "C"]


def test_invalidate_all_caches_reaches_the_expedition_grid():
    from game.base_screen import BaseScreen
    scr = _hunts_screen()
    grid = scr.ids["expedition_grid"]
    grid.add_widget(Widget())
    grid._exp_hunts_key = ("cached",)

    class _Host:
        ids = scr.ids
    BaseScreen._invalidate_all_caches(_Host())
    assert grid._exp_hunts_key is None


class _FakeApp:
    def __init__(self, engine):
        self.engine = engine

    def update_top_bar(self):
        pass


def test_lore_refresh_keeps_the_diamond_shop(engine, monkeypatch):
    """The real refresh_lore path, top-bar update included, must hit the
    shop's cache; a cost change must still rebuild it."""
    from kivy.app import App
    from game.screens.lore import LoreScreen
    from game.ui_helpers import _diamond

    monkeypatch.setattr(App, "get_running_app",
                        staticmethod(lambda: _FakeApp(engine)))
    # Cards are Label-based; a bare Widget keeps the test GL-free.
    monkeypatch.setattr(_diamond, "build_diamond_shop_card",
                        lambda item, screen: Widget())
    screen = LoreScreen()
    grid = GridLayout(cols=1)
    screen.ids["lore_grid"] = grid
    screen.lore_tab = "shop"

    screen.refresh_lore()
    cards = list(grid.children)
    assert cards
    screen.refresh_lore()
    assert all(a is b for a, b in zip(grid.children, cards))

    engine.extra_expedition_slots += 1  # scales that item's cost
    screen.refresh_lore()
    assert not any(a is b for a, b in zip(grid.children, cards))


class _Bar(Widget):
    bg_color = ListProperty([0, 0, 0, 1])


class _AnimatedBar(_Bar):
    """MinimalBar's value animation without its canvas (no GL needed)."""

    value = NumericProperty(1.0)
    _display_value = NumericProperty(1.0)
    _animate = MinimalBar._animate

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.bind(value=self._animate)


class _BarHost:
    def __init__(self):
        self._bar = _Bar()


def test_double_flash_restores_the_original_track_colour():
    host = _BarHost()
    base = [0.1, 0.2, 0.3, 1]
    host._bar.bg_color = base
    _combat_animations.flash_hp_bar(host)
    _combat_animations.flash_hp_bar(host)
    _pump(_combat_animations._HP_FLASH_DURATION * 3)
    assert list(host._bar.bg_color) == base


def test_flash_restores_after_the_bar_animates_its_value():
    """Arena refresh repaints and sets the HP value in the hit's frame;
    MinimalBar._animate then cancels every animation on the bar."""
    host = _BarHost()
    host._bar = _AnimatedBar()
    base = [0.2, 0.2, 0.2, 1]
    host._bar.bg_color = base
    _combat_animations.flash_hp_bar(host)
    _combat_animations.set_hp_bar_bg(host._bar, base, keep_flash=True)
    host._bar.value = 0.5
    _pump(_combat_animations._HP_FLASH_DURATION * 3)
    assert list(host._bar.bg_color) == base


def test_rebinding_to_another_unit_drops_the_flash():
    host = _BarHost()
    _combat_animations.flash_hp_bar(host)
    other = [0.4, 0.4, 0.4, 1]
    _combat_animations.set_hp_bar_bg(host._bar, other, keep_flash=False)
    _pump(_combat_animations._HP_FLASH_DURATION * 3)
    assert list(host._bar.bg_color) == other


def test_repaint_during_flash_becomes_the_restored_colour():
    host = _BarHost()
    host._bar.bg_color = [0, 0, 0, 1]
    _combat_animations.flash_hp_bar(host)
    repaint = [0.5, 0.5, 0.5, 1]
    _combat_animations.set_hp_bar_bg(host._bar, repaint, keep_flash=True)
    _pump(_combat_animations._HP_FLASH_DURATION * 3)
    assert list(host._bar.bg_color) == repaint


def test_progress_pulse_stays_on_its_track():
    bar = lp._ProgressBar(size_hint=(None, None), size=(200, 3), pos=(10, 0))
    bar._fraction = None
    step = 1 / lp.PULSE_FPS
    for _ in range(int(lp.PULSE_PERIOD * 3 / (step * lp.PULSE_SPEED))):
        bar._advance_pulse(step)
        left = bar._fill.pos[0]
        right = left + bar._fill.size[0]
        assert bar.x - 1e-6 <= left and right <= bar.right + 1e-6


def test_item_icon_source_does_not_depend_on_cwd(tmp_path, monkeypatch):
    item_icon_source.cache_clear()
    monkeypatch.chdir(tmp_path)
    src = item_icon_source("weapon", "common")
    assert src and os.path.isabs(src) and os.path.exists(src)
    assert item_icon_source("nonsense_slot", "common") == ""
    item_icon_source.cache_clear()


def test_enchant_text_has_a_single_source(engine):
    import game.models as _m
    from game.ui_helpers import (enchant_description, enchant_display_name,
                                 enchant_tag)
    assert _m.ENCHANTMENT_TYPES, "engine wiring must load enchantments"
    for ench_id, data in _m.ENCHANTMENT_TYPES.items():
        assert enchant_display_name(ench_id) == data["name"]
        assert enchant_description(ench_id) == data.get("description", "")
        assert enchant_tag(ench_id) == f"[{data['name']}]"
    assert enchant_tag("") == ""
    assert enchant_display_name("holy_mist") == "Holy Mist"


# ---------- language picker ----------

class _FakePopup(EventDispatcher):
    """Popup stand-in: no window, but the same on_dismiss contract."""
    __events__ = ("on_dismiss",)

    def __init__(self, **kwargs):
        super().__init__()
        self.content = kwargs.get("content")
        self.open_count = 0
        self.dismissed = False

    def open(self, *args):
        self.open_count += 1

    def dismiss(self, *args):
        if not self.dismissed:
            self.dismissed = True
            self.dispatch("on_dismiss")

    def on_dismiss(self):
        pass


class _FakeButton(ButtonBehavior, Widget):
    text = StringProperty("")

    def __init__(self, **kwargs):
        for key in ("btn_color", "font_size", "text_color", "icon_source"):
            kwargs.pop(key, None)
        super().__init__(**kwargs)


class _FakeLabel(Widget):
    text = StringProperty("")
    text_size = ListProperty([None, None])

    def __init__(self, **kwargs):
        for key in ("font_size", "color", "halign", "valign"):
            kwargs.pop(key, None)
        super().__init__(**kwargs)


class _FakeProgressBar(Widget):
    def set_fraction(self, fraction):
        pass

    def stop(self):
        pass


class _DeferredThread:
    """Thread stand-in: the test decides when each worker runs."""
    started = []

    def __init__(self, target, name=None, daemon=None):
        self.target, self.name = target, name

    def start(self):
        _DeferredThread.started.append(self)


@pytest.fixture
def picker(monkeypatch):
    """open_language_picker with every network/window edge stubbed."""
    from game import remote_content
    _DeferredThread.started = []
    state = {"statuses": {}, "download_ok": {}, "installed": set()}
    monkeypatch.setattr(lp, "Popup", _FakePopup)
    monkeypatch.setattr(lp, "MinimalButton", _FakeButton)
    monkeypatch.setattr(lp, "Label", _FakeLabel)
    monkeypatch.setattr(lp, "_ProgressBar", _FakeProgressBar)
    monkeypatch.setattr(lp.threading, "Thread", _DeferredThread)
    monkeypatch.setattr(remote_content, "pack_statuses",
                        lambda: dict(state["statuses"]))
    monkeypatch.setattr(remote_content, "offered_languages",
                        lambda: [(c, c) for c in state["statuses"]])
    monkeypatch.setattr(remote_content, "download_pack",
                        lambda code, on_progress=None:
                        state["download_ok"].get(code, False))
    monkeypatch.setattr(remote_content.packs, "is_installed",
                        lambda code: code in state["installed"])

    def _open():
        chosen = []
        popup = lp.open_language_picker(chosen.append, refresh_manifest=False)
        return popup, chosen

    def _press(popup, code):
        content = popup.content.children[0]
        row = next(r for r in content.children if r.code == code)
        row.button.dispatch("on_press")

    def _run_workers():
        while _DeferredThread.started:
            _DeferredThread.started.pop(0).target()
        _pump(0.02)

    state.update(open=_open, press=_press, run=_run_workers)
    return state


def test_late_download_does_not_override_a_later_choice(picker):
    picker["statuses"].update({"ru": "not_installed", "uk": "installed"})
    picker["download_ok"]["ru"] = True
    popup, chosen = picker["open"]()
    picker["press"](popup, "ru")   # slow download starts
    picker["press"](popup, "uk")   # player changes their mind
    picker["run"]()                # ru lands afterwards
    assert chosen == ["uk"]


def test_download_finishing_after_close_is_not_applied(picker):
    picker["statuses"]["ru"] = "not_installed"
    picker["download_ok"]["ru"] = True
    popup, chosen = picker["open"]()
    picker["press"](popup, "ru")
    popup.dismiss()                # player closed the More-screen picker
    picker["run"]()
    assert chosen == []


def test_installed_pack_with_update_is_selectable_offline(picker):
    picker["statuses"]["ru"] = "update"
    picker["installed"].add("ru")  # offline: download fails, old pack stays
    popup, chosen = picker["open"]()
    picker["press"](popup, "ru")
    picker["run"]()
    assert chosen == ["ru"]


def test_failed_download_of_missing_pack_keeps_picker_open(picker):
    picker["statuses"]["ru"] = "not_installed"
    popup, chosen = picker["open"]()
    picker["press"](popup, "ru")
    picker["run"]()
    assert chosen == [] and not popup.dismissed
