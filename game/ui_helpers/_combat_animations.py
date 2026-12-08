# Build: 3
"""ui_helpers._combat_animations — flash effects for battle cards."""
from kivy.animation import Animation

from ._imports import *  # noqa: F401,F403


# How long the damage tint stays on an HP bar's empty track.
_HP_FLASH_DURATION = 0.15


def flash_hp_bar(bar_widget, flash_color=ACCENT_RED):
    """Flash a bar red briefly to show damage taken.

    Reaches into ``bar_widget._bar`` — the MinimalBar every arena viewclass
    exposes under that name (game/ui_helpers/_arena_cell.py).

    The colour to restore is remembered on the bar (``_flash_base``) rather
    than read back from it: a second hit in the same frame would otherwise
    capture the flash colour itself as "original" and leave the track red
    once both animations finished. A new flash replaces the running one.
    """
    if not hasattr(bar_widget, '_bar') or bar_widget._bar is None:
        return
    bar = bar_widget._bar
    running = getattr(bar, '_flash_anim', None)
    if running is not None:
        running.cancel(bar)
    else:
        bar._flash_base = list(bar.bg_color)
    flash = list(flash_color)
    bar.bg_color = flash
    anim = Animation(duration=_HP_FLASH_DURATION)

    def _restore(*_args):
        if getattr(bar, '_flash_anim', None) is not anim:
            return
        bar._flash_anim = None
        bar.bg_color = bar._flash_base

    anim.bind(on_complete=_restore)
    bar._flash_anim = anim
    anim.start(bar)


def set_hp_bar_bg(bar, bg_color, keep_flash):
    """Repaint an HP bar's track colour without fighting a running flash.

    Pooled arena views repaint on every refresh — usually the very next
    frame after the hit that started the flash. For the same unit the new
    colour becomes the one the flash restores; a view rebound to another
    unit drops the flash, which belonged to the previous one.
    """
    running = getattr(bar, '_flash_anim', None)
    if running is not None:
        if keep_flash:
            bar._flash_base = list(bg_color)
            return
        bar._flash_anim = None
        running.cancel(bar)
    bar.bg_color = list(bg_color)
