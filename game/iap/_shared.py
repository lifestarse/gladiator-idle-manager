# Build: 6
"""
In-App Purchase module.

Products:
- remove_ads: Remove all ads — 100 UAH (~$2.50)
- gems_*: consumable diamond bundles, one per game.diamonds.DIAMOND_BUNDLES

On Android: uses Google Play Billing Library v8 via pyjnius
On iOS: no store integration — purchases are refused (never granted)
On desktop: stub mode (purchases always succeed for testing)
"""

import logging

from kivy.utils import platform
from kivy.clock import Clock

from game.diamonds import DIAMOND_BUNDLES

_log = logging.getLogger(__name__)

# Play Console product IDs are "<prefix><our key>".
PRODUCT_ID_PREFIX = "com.gladiator."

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
        "id": PRODUCT_ID_PREFIX + "remove_ads",
        "name": "Remove Ads",
        "desc": "Remove all banner & interstitial ads forever",
        "price": "100 UAH",
        "price_usd": "$2.50",
        "consumable": False,
    },
    **{
        bundle["id"]: {
            "id": PRODUCT_ID_PREFIX + bundle["id"],
            "consumable": True,
        }
        for bundle in DIAMOND_BUNDLES
    },
}

# Reverse map: Google product ID -> our key
_PRODUCT_ID_TO_KEY = {v["id"]: k for k, v in PRODUCTS.items()}
