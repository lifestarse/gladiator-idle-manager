# Build: 1
"""The pixel font's codepoint set, shared by every glyph gate.

PressStart2P has no fallback on device: a codepoint it lacks renders as a
tofu square. The gates that hold that line (translations, event-log labels,
item-passive markers) all read the cmap through here. fontTools is a test
dependency (requirements-dev.txt); without it the gates fail with an install
hint instead of skipping, because a skipped gate is a gate nobody runs.
"""
import functools
import os

import pytest

PROJ_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PIXEL_FONT_PATH = os.path.join(PROJ_ROOT, "fonts", "PressStart2P-Regular.ttf")


@functools.lru_cache(maxsize=None)
def pixel_font_cmap():
    """Frozen set of every codepoint PressStart2P maps to a glyph."""
    try:
        from fontTools.ttLib import TTFont
    except ModuleNotFoundError:
        pytest.fail("fontTools is not installed, so the PressStart2P glyph "
                    "gates cannot run: pip install -r requirements-dev.txt",
                    pytrace=False)
    return frozenset(TTFont(PIXEL_FONT_PATH).getBestCmap())
