# Build: 6
"""
In-App Purchase module.

Products:
- remove_ads: Remove all ads
- gems_*: diamond bundles, generated from game.diamonds.DIAMOND_BUNDLES

Prices are not defined here — the store owns them.

On Android: uses Google Play Billing Library v8 via pyjnius
On iOS: uses StoreKit via pyobjus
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


# --- Product definitions ---
PRODUCTS = {
    "remove_ads": {
        "id": STORE_PRODUCT_PREFIX + "remove_ads",
        "name": "Remove Ads",
        "desc": "Remove all banner & interstitial ads forever",
        "consumable": False,
    },
    **{bundle["id"]: _bundle_product(bundle) for bundle in DIAMOND_BUNDLES},
}

# Reverse map: Google/Apple product ID -> our key
_PRODUCT_ID_TO_KEY = {v["id"]: k for k, v in PRODUCTS.items()}


