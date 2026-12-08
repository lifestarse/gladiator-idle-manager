# Build: 10
"""ui_helpers._forge — RV data adapters + forge grid refresh.

build_forge_card() / _get_card_cache() and the legacy GridLayout branch of
refresh_forge_grid() were removed in the 2026-08 redesign wave 0 cleanup:
forge_rv is always present in kv/forge_screen.kv, so the fallback never ran.
(forge_grid itself is alive — it hosts the detail/upgrade/enchant views.)
"""
from ._imports import *  # noqa: F401,F403
from ._item_card import enchant_tag
from game.passives import passive_marker


# ============================================================
#  FORGE — RecycleView data adapters
# ============================================================
#
# ForgeCardView (shop) and InventoryCardView (inventory) render the same
# item card (ui_helpers._item_cell); _item_card_rv_data builds the part of
# their data dict that card needs, each adapter adds its cell's own keys.


def _item_card_rv_data(item, forge_screen):
    """Data keys of the shared item info card (see ItemInfoCardMixin)."""
    from game.models import calc_item_stats, item_display_name

    rarity = item.get("rarity", "common")
    slot = item.get("slot", "?")
    s, a, v = calc_item_stats(item)
    return {
        '_forge': forge_screen,
        'slot': slot,
        'rarity': rarity,
        'name': item_display_name(item),
        'rarity_color': list(RARITY_COLORS.get(rarity, TEXT_PRIMARY)),
        'upgrade_level': item.get('upgrade_level', 0),
        'ench_display': enchant_tag(item.get("enchantment", "")),
        'passive_mark': passive_marker(item),
        'slot_rarity_text': (f"{t('slot_' + slot + '_upper')} "
                             f"[{t('rarity_' + rarity + '_upper')}]"),
        's': s, 'a': a, 'v': v,
    }


def _inventory_item_to_rv_data(source, idx, item, fighter_name, forge_screen):
    """Convert inventory/equipped item to InventoryCardView data dict."""
    data = _item_card_rv_data(item, forge_screen)
    data.update({
        'iid': item.get('id', ''),
        'mode': source,  # 'inv' or 'equip'
        'idx': idx,
        'equipped_on': fighter_name or '',
    })
    return data


def _forge_item_to_rv_data(item, forge_screen):
    """Convert engine forge item dict to ForgeCardView data dict."""
    data = _item_card_rv_data(item, forge_screen)
    data.update({
        'iid': item['id'],
        'affordable': item.get('affordable', False),
        'buy_text': t('buy_btn_price', price=fmt_num(item['cost'])),
    })
    return data


def refresh_forge_grid(forge_screen):
    """Populate the forge shop RecycleView (forge_rv).

    The explicit refresh_from_data() is deliberate: ListProperty skips the
    change event when the new list compares equal to the old one, so a
    plain assignment would not re-lay the RV out. The workaround for the
    "tabs but no items" shop after entering Forge from Lore's blog_detail
    ("rv.data = [] first, then the real list") worked only through such a
    forced refresh — RecycleView coalesces every data refresh into one
    deferred refresh_views pass, so the empty list itself never reached the
    layout and was dropped. The forced pass costs nothing extra when the
    data did change.
    """
    rv = forge_screen.ids.get("forge_rv")
    if rv is None:
        return
    rv.data = [_forge_item_to_rv_data(i, forge_screen)
               for i in forge_screen.forge_items]
    rv.refresh_from_data()
