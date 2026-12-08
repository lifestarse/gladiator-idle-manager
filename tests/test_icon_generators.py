# Build: 1
"""Offline asset generators (generate_icons.py, icon_drawing.py,
gen_feature_graphic.py) stay importable, side-effect free on import and in
sync with the icons the game actually loads from icons/."""
import os
import re

import pytest
from PIL import Image, ImageDraw, ImageFont

import gen_feature_graphic
import generate_icons
import icon_drawing

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# "icons/ic_x.png" but not "sprites/icons/ic_x.png"
_ICON_REF_RE = re.compile(r"(?<![\w/])icons/(ic_[a-z_]+)\.png")
_SCAN_DIRS = ("game", "kv")
_SCAN_EXTS = (".py", ".kv")


def _referenced_root_icons():
    names = set()
    for top in _SCAN_DIRS:
        for dirpath, _dirs, files in os.walk(os.path.join(ROOT, top)):
            for fname in files:
                if fname.endswith(_SCAN_EXTS):
                    with open(os.path.join(dirpath, fname), encoding="utf-8") as fh:
                        names.update(_ICON_REF_RE.findall(fh.read()))
    return names


def _generated_names():
    return set(generate_icons.ICONS) | set(generate_icons.DRAWN_ICONS)


def test_generator_only_produces_live_icons():
    dead = _generated_names() - _referenced_root_icons()
    assert not dead, f"generate_icons.py would recreate unused icons: {sorted(dead)}"


def test_every_live_icon_has_a_source():
    sources = _generated_names() | set(generate_icons.HAND_MADE_ICONS)
    orphan = _referenced_root_icons() - sources
    assert not orphan, f"icons/ files with no generator or hand-made entry: {sorted(orphan)}"


def test_hand_made_icons_are_committed():
    for name in generate_icons.HAND_MADE_ICONS:
        assert os.path.isfile(os.path.join(ROOT, "icons", f"{name}.png")), name


def test_no_duplicate_with_sprite_icons():
    sprite_icons = {os.path.splitext(f)[0]
                    for f in os.listdir(os.path.join(ROOT, "sprites", "icons"))}
    assert not (_generated_names() & sprite_icons)


def test_all_font_icons_have_real_glyphs():
    font = ImageFont.truetype(generate_icons.FONT_PATH, generate_icons.FONT_SIZE)
    missing = [n for n, ch in generate_icons.ICONS.items()
               if not generate_icons.has_glyph(font, ch)]
    assert not missing


def test_has_glyph_detects_notdef_tofu():
    """U+2601 (cloud) is absent from NotoSansSymbols: FreeType draws a
    non-empty .notdef box, which a plain getbbox() check misses."""
    font = ImageFont.truetype(generate_icons.FONT_PATH, generate_icons.FONT_SIZE)
    assert not generate_icons.has_glyph(font, "\u2601")
    assert generate_icons.has_glyph(font, "\u25B6")


def test_generate_font_icons_raises_on_missing_glyph(monkeypatch, tmp_path):
    monkeypatch.setattr(generate_icons, "OUT_DIR", str(tmp_path))
    monkeypatch.setattr(generate_icons, "ICONS", {"ic_cloud": "\u2601"})
    with pytest.raises(generate_icons.MissingGlyphError):
        generate_icons.generate_font_icons()
    assert not os.listdir(tmp_path)


@pytest.mark.parametrize("name", sorted(generate_icons.DRAWN_ICONS))
def test_drawn_icons_render(name):
    draw_fn, color = generate_icons.DRAWN_ICONS[name]
    img = Image.new("RGBA", (generate_icons.SIZE, generate_icons.SIZE), (0, 0, 0, 0))
    draw_fn(ImageDraw.Draw(img), color, generate_icons.SIZE)
    assert img.getbbox() is not None
    assert getattr(icon_drawing, draw_fn.__name__) is draw_fn


def test_app_icon_sizes_include_buildozer_icon():
    with open(os.path.join(ROOT, "buildozer.spec"), encoding="utf-8") as fh:
        spec = fh.read()
    m = re.search(r"^icon\.filename\s*=.*icons/icon_(\d+)\.png", spec, re.M)
    assert m and int(m.group(1)) in generate_icons.APP_ICON_SIZES
    assert generate_icons.PRESPLASH_SOURCE_ICON in generate_icons.APP_ICON_SIZES


def test_feature_graphic_uses_bundled_truetype_font():
    title, sub = gen_feature_graphic.load_fonts()
    assert isinstance(title, ImageFont.FreeTypeFont)
    assert title.size == gen_feature_graphic.TITLE_FONT_SIZE
    assert sub.size == gen_feature_graphic.SUB_FONT_SIZE


def test_feature_graphic_fails_loudly_without_fonts(tmp_path):
    with pytest.raises(FileNotFoundError):
        gen_feature_graphic.load_fonts((str(tmp_path / "nope.ttf"),))
