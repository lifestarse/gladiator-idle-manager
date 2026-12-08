# Build: 10
"""BaseScreen — unified base class for all game screens."""

from kivy.uix.screenmanager import Screen
from kivy.app import App
from game.ui_helpers import _invalidate_grid_cache, _needs_rebuild as _needs_rebuild_impl


class BaseScreen(Screen):
    """Common base for Arena, Roster, Forge, Expedition, Lore, More screens.

    Provides a single _update_top_bar() method so every screen doesn't
    duplicate the same lines, and owns the lifetime of the screen's
    rebuild-cache keys (see _invalidate_all_caches).
    """

    def _update_top_bar(self):
        """Repaint the shared TopBar (gold / diamonds live on the App).

        Must not touch the screen's rebuild caches: every refresh_* calls
        this first, so wiping the keys here would defeat every
        _needs_rebuild fast path on every tick.
        """
        App.get_running_app().update_top_bar()

    def on_pre_enter(self, *args):
        """Entering a screen drops its rebuild caches.

        While the screen was hidden the engine (and possibly the language)
        changed in ways its keys do not encode, so the first refresh after
        entry must rebuild from scratch. Subclasses overriding this must
        call super().
        """
        self._invalidate_all_caches()

    def refresh(self):
        """Redraw this screen from engine state — the per-tick entry point.

        App._idle_tick calls exactly this method on the current screen once a
        second, and nothing else. A screen with per-tick content MUST override
        it; leaving the default no-op in place makes that screen look frozen
        with no exception and no log line. Each screen delegates to its own
        long-standing public refresh_* name, which the kv files and the other
        screens still call directly.
        """

    def on_back_pressed(self):
        """Handle hardware back button. Return True if handled internally,
        False to let the app navigate to the previous screen."""
        return False

    def _invalidate_all_caches(self):
        """Wipe all _*_key caches on self and on every widget with a kv id.

        Grids keep their own keys (e.g. lore_grid._dshop_key), so walking
        self.ids covers them without a hand-maintained list of grid ids.
        """
        _invalidate_grid_cache(self)
        for widget in self.ids.values():
            _invalidate_grid_cache(widget)

    def _get_grid(self, grid_id):
        return self.ids.get(grid_id)

    # Implementation lives in ui_helpers._layouts next to its counterpart
    # _invalidate_grid_cache. Moving it back onto this class would force
    # ui_helpers to import base_screen again and reclose an import cycle.
    # staticmethod keeps every `self._needs_rebuild(...)` call site working.
    _needs_rebuild = staticmethod(_needs_rebuild_impl)
