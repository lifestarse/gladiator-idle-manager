# Build: 3
"""IAPManager core."""
from ._shared import *  # noqa: F401,F403
from ._shared import _log
from .iapandroidmixin import _IapAndroidMixin


class IAPManager(_IapAndroidMixin):
    def __init__(self):
        self._billing_client = None
        self._initialized = False
        self._purchase_callbacks = {}  # product_id -> (on_success, on_failure)
        self._product_details = {}     # product_id -> ProductDetails Java object
        self._pending_purchase = None
        # Strong refs to in-flight pyjnius listener proxies, keyed per
        # operation ("consume:<token>", "query:<n>", ...). A proxy that loses
        # its last Python reference before Java calls back is collected —
        # one shared attribute per listener kind dropped the first of two
        # concurrent consumes. The key doubles as the in-flight marker.
        self._live_listeners = {}
        self._listener_seq = 0
        self._reconnect_delay = BILLING_RECONNECT_DELAY_INITIAL_S
        self._reconnect_event = None

    def init(self):
        if platform == "android":
            self._init_android()
        elif platform == "ios":
            # No StoreKit integration exists: purchase() refuses on a store
            # platform while uninitialized, so nothing is ever granted free.
            _log.warning("[IAP] iOS store not implemented — purchases disabled")
            self._initialized = False
        else:
            _log.info("[IAP] Desktop stub mode — purchases auto-succeed")
            self._initialized = False

    def purchase(self, product_key, on_success, on_failure=None):
        """
        Initiate purchase flow.
        product_key: "remove_ads" or a DIAMOND_BUNDLES id
        on_success: callback() on successful purchase
        on_failure: callback(reason) on failure
        """
        product = PRODUCTS.get(product_key)
        if not product:
            if on_failure:
                on_failure("Unknown product")
            return

        if not self._initialized:
            if platform in ("android", "ios"):
                # Real store platform with billing NOT connected (offline at
                # launch, signed-out Play Store, billing setup failure). The
                # desktop stub below used to run first here and auto-granted
                # paid products for free on production devices. Never grant —
                # fail so the UI can tell the user to retry.
                _log.warning(
                    "[IAP] purchase %r refused: billing not initialized",
                    product_key,
                )
                if on_failure:
                    on_failure("Billing unavailable — try again later")
                return
            # Stub mode — auto succeed (desktop testing only)
            _log.info("[IAP] Stub purchase: %s", product_key)
            if on_success:
                on_success()
            return

        # Store callbacks
        self._purchase_callbacks[product_key] = (on_success, on_failure)
        self._pending_purchase = product_key
        self._purchase_android(product, on_success, on_failure)

    def restore_purchases(self, on_restored):
        """
        Restore previously purchased items.
        on_restored: callback(list_of_product_keys)
        """
        if not self._initialized or platform != "android":
            _log.info("[IAP] Stub: nothing to restore")
            on_restored([])
            return
        self._restore_android(on_restored)

    def process_owned_purchases(self):
        """Finish purchases Play holds for us but never re-sends on its own:
        a pending payment that completed while the app was closed, or a
        purchase whose consume/acknowledge was interrupted (process killed,
        network error). Unacknowledged purchases are refunded by Google
        after 3 days, and an unconsumed bundle blocks buying it again.
        Called on billing connect and on app resume; no-op off Android."""
        if not self._initialized or platform != "android":
            return
        self._query_owned_purchases(self._handle_owned_purchases)

    def _next_listener_key(self, kind):
        self._listener_seq += 1
        return f"{kind}:{self._listener_seq}"

    def _hold_listener(self, key, listener):
        self._live_listeners[key] = listener
        return listener

    def _release_listener(self, key):
        self._live_listeners.pop(key, None)

    def get_products(self):
        return PRODUCTS
