# Build: 4
"""ui_helpers._combat_animations — flash effects for battle cards."""
from kivy.clock import Clock

from ._imports import *  # noqa: F401,F403


# How long the damage tint stays on an HP bar's empty track.
_HP_FLASH_DURATION = 0.15


def _cancel_flash(bar):
    """Drop the pending restore of a running flash; True if there was one."""
    event = getattr(bar, '_flash_event', None)
    if event is None:
        return False
    event.cancel()
    bar._flash_event = None
    return True


def flash_hp_bar(bar_widget, flash_color=ACCENT_RED):
    """Flash a bar red briefly to show damage taken.

    Reaches into ``bar_widget._bar`` — the MinimalBar every arena viewclass
    exposes under that name (game/ui_helpers/_arena_cell.py).

    The colour to restore is remembered on the bar (``_flash_base``) rather
    than read back from it: a second hit in the same frame would otherwise
    capture the flash colour itself as "original" and leave the track red
    once both flashes ended. A new flash replaces the running one.

    The restore is a Clock event kept on the bar (``_flash_event``), not
    the on_complete of a property-less Animation: MinimalBar._animate calls
    Animation.cancel_all(bar, '_display_value') on every value change, and
    for an Animation with no properties that cancels it outright without
    firing on_complete — the arena's refresh sets the HP value in the same
    frame as the hit, so the track stayed red for good.
    """
    if not hasattr(bar_widget, '_bar') or bar_widget._bar is None:
        return
    bar = bar_widget._bar
    if not _cancel_flash(bar):
        bar._flash_base = list(bar.bg_color)
    bar.bg_color = list(flash_color)

    def _restore(_dt):
        bar._flash_event = None
        bar.bg_color = bar._flash_base

    bar._flash_event = Clock.schedule_once(_restore, _HP_FLASH_DURATION)


def set_hp_bar_bg(bar, bg_color, keep_flash):
    """Repaint an HP bar's track colour without fighting a running flash.

    Pooled arena views repaint on every refresh — usually the very next
    frame after the hit that started the flash. For the same unit the new
    colour becomes the one the flash restores; a view rebound to another
    unit drops the flash, which belonged to the previous one.
    """
    if keep_flash and getattr(bar, '_flash_event', None) is not None:
        bar._flash_base = list(bg_color)
        return
    _cancel_flash(bar)
    bar.bg_color = list(bg_color)
