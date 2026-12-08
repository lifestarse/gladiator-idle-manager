# Build: 1
"""Regression tests for the widgets/kv audit fixes (widgets-kv#0..#11).

Needs a Kivy window (game.widgets imports kivy.core.window through
ui_helpers); on a headless box without one Kivy exits the run with 102.
"""
import pytest


@pytest.fixture(scope="module", autouse=True)
def _fonts():
    from game.localization import _BUNDLED_FONT_FILES, _register_fonts
    _register_fonts(_BUNDLED_FONT_FILES)


class _StubApp:
    """Just enough App for BaseScreen / ExpeditionScreen code paths."""

    def __init__(self, engine=None):
        self.engine = engine
        self.top_bar_calls = 0
        self.toasts = []

    def update_top_bar(self):
        self.top_bar_calls += 1

    def show_toast(self, message):
        self.toasts.append(message)


@pytest.fixture
def stub_app(monkeypatch):
    from kivy.app import App
    app = _StubApp()
    monkeypatch.setattr(App, "get_running_app", staticmethod(lambda: app))
    return app


def _kv_grid():
    from kivy.lang import Builder
    return Builder.load_string(
        "GridLayout:\n"
        "    cols: 1\n"
        "    size_hint_y: None\n"
        "    height: self.minimum_height\n")


# --- widgets-kv#0 / #11: BaseScreen cache lifetime ---------------------------

def test_top_bar_update_keeps_rebuild_keys(stub_app):
    from game.base_screen import BaseScreen
    scr = BaseScreen(name="t")
    assert scr._needs_rebuild(scr, "_roster_key", (1,)) is True
    scr._update_top_bar()
    assert stub_app.top_bar_calls == 1
    # The fast path must survive the per-tick top-bar repaint.
    assert scr._needs_rebuild(scr, "_roster_key", (1,)) is False


def test_screen_entry_drops_rebuild_keys(stub_app):
    from game.base_screen import BaseScreen
    scr = BaseScreen(name="t")
    scr._needs_rebuild(scr, "_roster_key", (1,))
    scr.on_pre_enter()
    assert scr._roster_key is None


# --- widgets-kv#1: grid helpers must not pile up height observers -------------

def test_grid_helpers_do_not_leak_minimum_height_observers():
    from kivy.clock import Clock
    from kivy.uix.widget import Widget
    from game.screens.shared import _safe_clear
    from game.ui_helpers import _batch_fill_grid
    from game.ui_helpers._layouts import grid_batch
    grid = _kv_grid()
    Clock.tick()
    baseline = len(grid.get_property_observers("minimum_height"))
    for _ in range(20):
        _safe_clear(grid)
        Clock.tick()
        _batch_fill_grid(grid, [Widget(size_hint_y=None, height=10)])
        with grid_batch(grid):
            grid.clear_widgets()
            grid.add_widget(Widget(size_hint_y=None, height=7))
        Clock.tick()
    assert len(grid.get_property_observers("minimum_height")) == baseline
    assert grid.height == grid.minimum_height


def test_batch_fill_keeps_only_the_callers_key():
    from kivy.uix.widget import Widget
    from game.ui_helpers import _batch_fill_grid
    grid = _kv_grid()
    grid._dshop_key = "fresh"
    grid._stale_key = "old"
    _batch_fill_grid(grid, [Widget()], keep_key="_dshop_key")
    assert grid._dshop_key == "fresh"
    assert grid._stale_key is None


# --- widgets-kv#2: AutoShrinkLabel base font from kv --------------------------

def test_autoshrink_label_keeps_kv_font_size_on_text_change():
    from kivy.lang import Builder
    from kivy.metrics import sp
    import game.widgets  # noqa: F401  — registers AutoShrinkLabel with Factory
    root = Builder.load_string(
        "BoxLayout:\n"
        "    AutoShrinkLabel:\n"
        "        id: lbl\n"
        "        text: '1.2K'\n"
        "        single_line: True\n"
        "        font_size: '11sp'\n")
    lbl = root.ids.lbl
    lbl.text = "1.3K"
    assert lbl.font_size == pytest.approx(sp(11))


def test_autoshrink_label_text_only_constructor_keeps_default_font():
    from game.widgets import AutoShrinkLabel
    lbl = AutoShrinkLabel(text="hello")
    assert lbl.font_size > 0
    assert lbl._base_font_size == lbl.font_size


# --- widgets-kv#3: MinimalBar initial value -----------------------------------

def test_minimal_bar_constructor_value_sets_fill():
    from game.widgets import MinimalBar
    bar = MinimalBar(value=0.3, size=(200, 10))
    assert bar._display_value == pytest.approx(0.3)
    assert bar._fill_rect.size[0] == pytest.approx(60)


# --- widgets-kv#4: expedition send reports the engine's Result ----------------

def test_expedition_send_toasts_refusal(stub_app, engine, monkeypatch):
    from game.screens.expedition import ExpeditionScreen
    from game.models import Result
    stub_app.engine = engine
    monkeypatch.setattr(engine, "send_on_expedition",
                        lambda fi, eid: Result(False, "no slots", "max_expeditions"))
    scr = ExpeditionScreen(name="expedition")
    monkeypatch.setattr(scr, "refresh_expeditions", lambda: None)
    scr.send(0, "any")
    assert stub_app.toasts == ["no slots"]


# --- widgets-kv#8: kv text_color equal to the old default ---------------------

def test_kv_text_color_primary_wins_on_secondary_button():
    from kivy.lang import Builder
    import game.widgets  # noqa: F401
    from game.theme import TEXT_PRIMARY, ACCENT_BLUE
    root = Builder.load_string(
        "#:import theme game.theme\n"
        "BoxLayout:\n"
        "    MinimalButton:\n"
        "        id: set_\n"
        "        variant: 'secondary'\n"
        "        btn_color: theme.ACCENT_BLUE\n"
        "        text_color: theme.TEXT_PRIMARY\n"
        "    MinimalButton:\n"
        "        id: unset\n"
        "        variant: 'secondary'\n"
        "        btn_color: theme.ACCENT_BLUE\n")
    assert list(root.ids.set_._label.color) == pytest.approx(list(TEXT_PRIMARY))
    assert list(root.ids.unset._label.color) == pytest.approx(list(ACCENT_BLUE))


# --- widgets-kv#9: ChipRow re-decides fill vs scroll on width -----------------

def test_chip_row_fills_once_real_width_arrives():
    from game.widgets import ChipRow
    row = ChipRow()
    row.set_chips([("a", "A"), ("b", "B"), ("c", "C")], "a", lambda v: None)
    row.width = 1000
    assert all(btn.size_hint_x == 1 for btn, _w in row._chips)
    assert row._box.width == 1000
    row.width = 10
    assert all(btn.size_hint_x is None for btn, _w in row._chips)


# --- widgets-kv#10: NavButton caption shrinks to the button width -------------

def test_nav_button_shrinks_long_caption():
    from kivy.metrics import sp
    from game.widgets._nav import NavButton, _NAV_FONT_SP
    from game.widgets import measure_text
    text = "SCHMIEDSCHMIED"
    width = measure_text(text, sp(_NAV_FONT_SP), "PixelFont", bold=True) / 2
    btn = NavButton(text=text, size=(width, 56))
    btn._update()
    assert btn._text_label.font_size < sp(_NAV_FONT_SP)
    short = NavButton(text="PIT", size=(width, 56))
    short._update()
    assert short._text_label.font_size == pytest.approx(sp(_NAV_FONT_SP))
