"""Generate PNG icon sprites — font glyphs + hand-drawn equipment icons.

Only icons that the game actually loads from `icons/` are generated here.
Stat/currency icons (ic_str, ic_gold, ...) live in `sprites/icons/` and are
produced by generate_sprites.py — do not duplicate them here.

Run: python generate_icons.py
"""
import os
from PIL import Image, ImageDraw, ImageFont
from icon_drawing import draw_sword, draw_shield, draw_ring

_ROOT = os.path.dirname(os.path.abspath(__file__))
FONT_PATH = os.path.join(_ROOT, "fonts", "NotoSansSymbols.ttf")
OUT_DIR = os.path.join(_ROOT, "icons")

SIZE = 64
FONT_SIZE = 48

# Codepoint from a Private Use Area — guaranteed absent from the symbol font,
# so its rendering is the font's .notdef ("tofu") glyph.
NOTDEF_PROBE_CHAR = "\ue000"

# App launcher icon: buildozer.spec reads only icons/icon_512.png
# (icon.filename), and gen_feature_graphic.py / the presplash reuse it.
APP_ICON_SIZES = (512,)
PRESPLASH_SOURCE_ICON = 512
PRESPLASH_SIZE = (720, 1280)
PRESPLASH_ICON_SIZE = 256

# === Font-based icons (nav + action) ===
# Every entry must have a live reference in game/ or kv/
# (guarded by tests/test_icon_generators.py).

ICONS = {
    "ic_play":      "\u25B6",   # right-pointing triangle
    "ic_up":        "\u25B2",   # up triangle
    "ic_down":      "\u25BC",   # down triangle
    # Scripts toolbar — paired with kv-side references in scripts_screen.kv.
    "ic_back":      "\u25c0",   # back-arrow (left-pointing triangle)
    "ic_templates": "\u2630",   # trigram (looks like a stack of templates)
    "ic_log":       "\u2261",   # identical-to (log lines)
    "ic_stop":      "\u25a0",   # square (stop)
    "ic_undo":      "\u21b6",   # anticlockwise top semicircle arrow
    "ic_redo":      "\u21b7",   # clockwise top semicircle arrow
    "ic_dots":      "\u22ee",   # vertical ellipsis — gear menu trigger
}

COLORS = {
    "ic_play":      (100, 255, 100, 255),
    "ic_up":        (100, 200, 255, 255),
    "ic_down":      (100, 200, 255, 255),
    # Scripts toolbar palette: neutral / gold / purple / red.
    # Purple for log matches the Scripts screen accent (app.accent_purple).
    "ic_back":      (180, 180, 200, 255),
    "ic_templates": (255, 200, 60, 255),
    "ic_log":       (180, 100, 255, 255),
    "ic_stop":      (255, 80, 80, 255),
    "ic_undo":      (200, 200, 220, 255),
    "ic_redo":      (200, 200, 220, 255),
    "ic_dots":      (200, 200, 220, 255),
}

DEFAULT_COLOR = (255, 255, 255, 255)

# === Hand-drawn equipment icons ===

DRAWN_ICONS = {
    "ic_weapon":    (draw_sword,     (255, 160, 50, 255)),
    "ic_armor":     (draw_shield,    (100, 150, 255, 255)),
    "ic_accessory": (draw_ring,      (180, 100, 255, 255)),
}

# Live icons/ files that are NOT produced by any generator: hand-made assets
# (different sizes/palette, added in v1.8.0). Keep them under version control —
# regenerating icons/ does not restore them.
HAND_MADE_ICONS = ("ic_check", "ic_close", "ic_plus")


class MissingGlyphError(ValueError):
    """The symbol font has no glyph for an icon's codepoint."""


def has_glyph(font, char):
    """True if *font* renders *char* as a real glyph, not empty or .notdef."""
    mask = font.getmask(char)
    if mask.getbbox() is None:
        return False
    return bytes(mask) != bytes(font.getmask(NOTDEF_PROBE_CHAR))


def render_font_icon(font, char, color):
    """Render *char* centred on a transparent SIZE x SIZE canvas."""
    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    bbox = draw.textbbox((0, 0), char, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    x = (SIZE - tw) // 2 - bbox[0]
    y = (SIZE - th) // 2 - bbox[1]
    draw.text((x, y), char, fill=color, font=font)
    return img


def generate_font_icons():
    """Render ICONS; fail loudly on a glyph the font does not have."""
    font = ImageFont.truetype(FONT_PATH, FONT_SIZE)
    missing = [f"{name} (U+{ord(char):04X})" for name, char in ICONS.items()
               if not has_glyph(font, char)]
    if missing:
        raise MissingGlyphError(
            f"{os.path.basename(FONT_PATH)} has no glyph for: {', '.join(missing)}")
    for name, char in ICONS.items():
        img = render_font_icon(font, char, COLORS.get(name, DEFAULT_COLOR))
        img.save(os.path.join(OUT_DIR, f"{name}.png"), "PNG")
        print(f"OK: {name}.png")


def generate_drawn_icons():
    """Render DRAWN_ICONS with the primitives from icon_drawing."""
    for name, (draw_fn, color) in DRAWN_ICONS.items():
        img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
        draw_fn(ImageDraw.Draw(img), color, SIZE)
        img.save(os.path.join(OUT_DIR, f"{name}.png"), "PNG")
        print(f"OK: {name}.png (drawn)")


# === App icon (512x512 for Google Play + buildozer) ===

def generate_app_icon():
    """Generate app launcher icon — gladiator helmet silhouette on dark bg."""
    for sz in APP_ICON_SIZES:
        img = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        s = sz

        # Dark background circle
        draw.ellipse([0, 0, s, s], fill=(13, 13, 18, 255))

        # Gold border
        draw.ellipse([2, 2, s-2, s-2], outline=(255, 200, 60, 255), width=max(2, s//64))

        # Gladiator helmet (stylized)
        gold = (255, 200, 60, 255)
        dark_gold = (180, 140, 40, 255)

        # Helmet dome
        cx, cy = s * 0.5, s * 0.35
        rx, ry = s * 0.28, s * 0.22
        draw.ellipse([cx-rx, cy-ry, cx+rx, cy+ry], fill=gold)

        # Face plate / visor
        draw.rectangle([s*0.28, s*0.38, s*0.72, s*0.62], fill=gold)

        # Eye slit
        draw.rectangle([s*0.32, s*0.44, s*0.68, s*0.50], fill=(13, 13, 18, 255))

        # Nose guard (vertical line)
        w = max(2, s//32)
        draw.rectangle([s*0.48, s*0.38, s*0.52, s*0.58], fill=dark_gold)

        # Crest (mohawk plume on top)
        crest_pts = [
            (s*0.45, s*0.18),
            (s*0.50, s*0.06),
            (s*0.55, s*0.18),
        ]
        draw.polygon(crest_pts, fill=(255, 80, 60, 255))

        # Cheek guards
        draw.polygon([
            (s*0.22, s*0.45),
            (s*0.28, s*0.38),
            (s*0.28, s*0.62),
            (s*0.22, s*0.58),
        ], fill=dark_gold)
        draw.polygon([
            (s*0.78, s*0.45),
            (s*0.72, s*0.38),
            (s*0.72, s*0.62),
            (s*0.78, s*0.58),
        ], fill=dark_gold)

        # Crossed swords below
        sword_color = (200, 200, 220, 255)
        lw = max(2, s//48)
        draw.line([(s*0.25, s*0.90), (s*0.75, s*0.65)], fill=sword_color, width=lw)
        draw.line([(s*0.75, s*0.90), (s*0.25, s*0.65)], fill=sword_color, width=lw)

        fname = f"icon_{sz}.png"
        path = os.path.join(OUT_DIR, fname)
        img.save(path, "PNG")
        print(f"OK: {fname} (app icon)")


# === Presplash screen (720x1280 portrait, icon centered on dark bg) ===

def generate_presplash():
    """Generate presplash.png — app icon centered on dark background."""
    W, H = PRESPLASH_SIZE
    BG = (13, 13, 18, 255)
    img = Image.new("RGBA", (W, H), BG)

    # Load the 512 icon and paste it centered
    icon_path = os.path.join(OUT_DIR, f"icon_{PRESPLASH_SOURCE_ICON}.png")
    icon = Image.open(icon_path).convert("RGBA")
    icon = icon.resize((PRESPLASH_ICON_SIZE, PRESPLASH_ICON_SIZE), Image.LANCZOS)
    x = (W - PRESPLASH_ICON_SIZE) // 2
    y = (H - PRESPLASH_ICON_SIZE) // 2
    img.paste(icon, (x, y), icon)

    path = os.path.join(_ROOT, "presplash.png")
    img.save(path, "PNG")
    print(f"OK: presplash.png ({W}x{H})")


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    generate_font_icons()
    generate_drawn_icons()
    print(f"\nDone! {len(ICONS) + len(DRAWN_ICONS)} icons generated in {OUT_DIR}")
    generate_app_icon()
    print("App icons generated!")
    generate_presplash()
    print("Presplash generated!")


if __name__ == "__main__":
    main()
