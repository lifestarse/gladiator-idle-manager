# Build: 5
"""IAPManager _IapAndroidRestoreMixin — query owned purchases."""
from ._shared import *  # noqa: F401,F403
# _PRODUCT_ID_TO_KEY is an underscore name, so `import *` skips it — the
# restore callback below needs it explicitly or it NameErrors on every
# queried purchase (restore-purchases silently broken).
from ._shared import _log, _PRODUCT_ID_TO_KEY


class _IapAndroidRestoreMixin:
    def _query_owned_purchases(self, on_result):
        """queryPurchasesAsync(INAPP) → on_result(list of Purchase) on the
        Kivy thread; [] on any failure."""
        try:
            from jnius import autoclass, PythonJavaClass, java_method

            QueryPurchasesParams = autoclass(
                "com.android.billingclient.api.QueryPurchasesParams"
            )
            ProductType = autoclass(
                "com.android.billingclient.api.BillingClient$ProductType"
            )

            params = (
                QueryPurchasesParams.newBuilder()
                .setProductType(ProductType.INAPP)
                .build()
            )

            manager = self  # closure ref
            key = self._next_listener_key("query")

            class _PurchasesCb(PythonJavaClass):
                __javainterfaces__ = [
                    "com/android/billingclient/api/PurchasesResponseListener"
                ]
                __javacontext__ = "app"

                @java_method(
                    "(Lcom/android/billingclient/api/BillingResult;"
                    "Ljava/util/List;)V"
                )
                def onQueryPurchasesResponse(
                    self_inner, billing_result, purchases
                ):
                    items = manager._purchase_list(purchases)
                    Clock.schedule_once(
                        lambda dt: manager._on_owned_purchases(
                            key, items, on_result
                        ),
                        0,
                    )

            self._billing_client.queryPurchasesAsync(
                params, self._hold_listener(key, _PurchasesCb())
            )

        except Exception as e:
            # JNI boundary (autoclass / Java exceptions); same as before.
            _log.error("[IAP] Query purchases failed: %s", e)
            on_result([])

    def _purchase_list(self, purchases):
        """Java List<Purchase> → Python list (read on the billing thread)."""
        try:
            if purchases is None:
                return []
            return [purchases.get(i) for i in range(purchases.size())]
        except Exception as e:
            # JNI boundary: a broken list reads as "nothing owned".
            _log.error("[IAP] Error reading purchases: %s", e)
            return []

    def _on_owned_purchases(self, listener_key, purchases, on_result):
        self._release_listener(listener_key)
        on_result(purchases)

    def _handle_owned_purchases(self, purchases):
        """Finish every owned purchase (consume / acknowledge / deliver)."""
        from jnius import JavaException

        for purchase in purchases:
            try:
                self._handle_purchase(purchase)
            except JavaException as e:
                # One broken purchase must not block the rest (or crash
                # the Clock callback this runs in).
                _log.error("[IAP] Owned purchase not processed: %s", e)

    def _restore_android(self, on_restored):
        """Restore button: finish anything left unfinished (so a stuck
        diamond bundle is credited, not just remove_ads) and report the
        owned product keys."""
        def _on_result(purchases):
            self._handle_owned_purchases(purchases)
            on_restored(self._restore_collect_keys(purchases))
        self._query_owned_purchases(_on_result)

    def _restore_collect_keys(self, purchases):
        """Map an owned purchase list to our product keys (PURCHASED only)."""
        from jnius import autoclass, JavaException

        purchased = autoclass(
            "com.android.billingclient.api.Purchase$PurchaseState"
        ).PURCHASED
        restored = []
        for purchase in purchases:
            try:
                if purchase.getPurchaseState() != purchased:
                    continue
                products = purchase.getProducts()
                for j in range(products.size()):
                    key = _PRODUCT_ID_TO_KEY.get(products.get(j))
                    if key:
                        restored.append(key)
            except JavaException as e:
                _log.error("[IAP] Error reading purchase: %s", e)
        return restored
