# Build: 7
"""
In-App Purchase module.

Products:
- remove_ads: Remove all ads
- gems_*: consumable diamond bundles, generated from game.diamonds.DIAMOND_BUNDLES

Prices are not defined here — the store owns them.

On Android: uses Google Play Billing Library v8 via pyjnius
On iOS: no store integration — purchases are refused (never granted)
On desktop: stub mode (purchases always succeed for testing)
"""

import logging

from kivy.utils import platform
from kivy.clock import Clock

from game.diamonds import DIAMOND_BUNDLES

_log = logging.getLogger(__name__)

# Store product id = this prefix + our product key.
STORE_PRODUCT_PREFIX = "com.gladiator."


def _bundle_product(bundle):
    """Store product entry for a diamond bundle from game.diamonds."""
    name = f"{bundle['diamonds']} Diamonds"
    if bundle.get("bonus_pct"):
        name += f" (+{bundle['bonus_pct']}%)"
    return {
        "id": STORE_PRODUCT_PREFIX + bundle["id"],
        "name": name,
        "desc": f"{bundle['diamonds']} diamonds",
        "consumable": True,
    }


# Billing service reconnect backoff (seconds), doubled per failed attempt.
BILLING_RECONNECT_DELAY_INITIAL_S = 2.0
BILLING_RECONNECT_DELAY_MAX_S = 300.0

# --- Product definitions ---
# Diamond bundles are derived from DIAMOND_BUNDLES — the catalog the shop UI
# renders and engine.purchase_diamonds credits from. A second hand-kept list
# here could drift: a bundle missing on either side is either unbuyable or
# charged-and-consumed with nothing credited.
PRODUCTS = {
    "remove_ads": {
        "id": STORE_PRODUCT_PREFIX + "remove_ads",
        "name": "Remove Ads",
        "desc": "Remove all banner & interstitial ads forever",
        "consumable": False,
    },
    **{bundle["id"]: _bundle_product(bundle) for bundle in DIAMOND_BUNDLES},
}

# Reverse map: Google product ID -> our key
_PRODUCT_ID_TO_KEY = {v["id"]: k for k, v in PRODUCTS.items()}
