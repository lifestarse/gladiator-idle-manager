# Build: 2
"""Primitive equipment-icon drawing functions (split from generate_icons.py).

Stat/currency icons are drawn by generate_sprites.py into sprites/icons/.
"""

def draw_sword(draw, color, size=64):
    """Sword icon — diagonal blade with crossguard."""
    s = size
    # Blade (thick diagonal line)
    draw.line([(s*0.25, s*0.75), (s*0.75, s*0.15)], fill=color, width=4)
    # Crossguard
    draw.line([(s*0.35, s*0.45), (s*0.65, s*0.55)], fill=color, width=5)
    # Pommel
    draw.ellipse([s*0.18, s*0.72, s*0.32, s*0.86], fill=color)

def draw_shield(draw, color, size=64):
    """Shield icon — rounded top, pointed bottom."""
    s = size
    draw.rounded_rectangle(
        [s*0.18, s*0.10, s*0.82, s*0.55],
        radius=int(s*0.12), fill=color,
    )
    draw.polygon([
        (s*0.18, s*0.50),
        (s*0.82, s*0.50),
        (s*0.50, s*0.90),
    ], fill=color)

def draw_ring(draw, color, size=64):
    """Ring/gem icon — circle with diamond on top."""
    s = size
    # Ring band
    draw.ellipse([s*0.18, s*0.30, s*0.82, s*0.85], outline=color, width=5)
    # Gem on top
    draw.regular_polygon(
        (s*0.50, s*0.25, s*0.14),
        n_sides=4, fill=color, rotation=45,
    )
