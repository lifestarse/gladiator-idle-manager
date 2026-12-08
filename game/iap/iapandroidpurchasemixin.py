# Build: 5
"""IAPManager _IapAndroidPurchaseMixin — purchase flow."""
from ._shared import *  # noqa: F401,F403
from ._shared import _log, _PRODUCT_ID_TO_KEY


class _IapAndroidPurchaseMixin:
    def _on_purchases_updated(self, response_code, purchases):
        """Handle purchase result from Google Play."""
        from jnius import autoclass

        BRC = autoclass(
            "com.android.billingclient.api.BillingClient$BillingResponseCode"
        )

        if response_code == BRC.OK and purchases is not None:
            for i in range(purchases.size()):
                purchase = purchases.get(i)
                self._handle_purchase(purchase)
        elif response_code == BRC.USER_CANCELED:
            _log.info("[IAP] User canceled purchase")
            self._fire_failure("User canceled")
        else:
            _log.error("[IAP] Purchase failed, code=%s", response_code)
            self._fire_failure(f"Error code: {response_code}")

    def _is_consumable(self, product_id):
        """Check if a product is consumable (diamonds etc)."""
        key = _PRODUCT_ID_TO_KEY.get(product_id)
        if key and key in PRODUCTS:
            return PRODUCTS[key].get("consumable", False)
        return False

    def _handle_purchase(self, purchase):
        """Acknowledge or consume and deliver a purchase.

        Reached from onPurchasesUpdated and from queryPurchasesAsync
        (process_owned_purchases / restore), so the same purchase can arrive
        twice; an in-flight consume/ack for its token makes the second a
        no-op (Play itself rejects a second consume of one token).
        """
        from jnius import autoclass

        PurchaseState = autoclass(
            "com.android.billingclient.api.Purchase$PurchaseState"
        )

        state = purchase.getPurchaseState()
        if state != PurchaseState.PURCHASED:
            _log.info("[IAP] Purchase not in PURCHASED state: %s", state)
            return

        # Get the product IDs from purchase
        products = purchase.getProducts()
        product_id = products.get(0) if products.size() > 0 else None
        token = purchase.getPurchaseToken()
        if (f"consume:{token}" in self._live_listeners
                or f"ack:{token}" in self._live_listeners):
            _log.info("[IAP] Purchase already being finished: %s", product_id)
            return

        if self._is_consumable(product_id):
            # Consumable: must call consumeAsync to allow re-purchase
            self._consume_purchase(purchase, product_id)
        elif not purchase.isAcknowledged():
            # Non-consumable: acknowledge
            self._acknowledge_purchase(purchase, product_id)
        else:
            # Already acknowledged — just deliver
            self._deliver_product(product_id)

    def _consume_purchase(self, purchase, product_id):
        """Consume a consumable purchase (diamonds) so it can be bought again."""
        from jnius import autoclass, PythonJavaClass, java_method

        ConsumeParams = autoclass(
            "com.android.billingclient.api.ConsumeParams"
        )
        token = purchase.getPurchaseToken()
        params = (
            ConsumeParams.newBuilder()
            .setPurchaseToken(token)
            .build()
        )
        manager = self
        key = f"consume:{token}"

        class _ConsumeListener(PythonJavaClass):
            __javainterfaces__ = [
                "com/android/billingclient/api/"
                "ConsumeResponseListener"
            ]
            __javacontext__ = "app"

            @java_method(
                "(Lcom/android/billingclient/api/BillingResult;"
                "Ljava/lang/String;)V"
            )
            def onConsumeResponse(self_inner, billing_result, token):
                try:
                    code = billing_result.getResponseCode()
                except Exception as e:
                    _log.warning("[IAP] onConsumeResponse error: %s", e)
                    code = -1
                Clock.schedule_once(
                    lambda dt: manager._on_consumed(product_id, code, key), 0,
                )

        self._billing_client.consumeAsync(
            params, self._hold_listener(key, _ConsumeListener())
        )

    def _on_consumed(self, product_id, response_code, listener_key):
        self._release_listener(listener_key)
        from jnius import autoclass
        OK = autoclass(
            "com.android.billingclient.api.BillingClient$BillingResponseCode"
        ).OK
        if response_code == OK:
            _log.info("[IAP] Purchase consumed: %s", product_id)
            self._deliver_product(product_id)
        else:
            # The purchase stays owned-but-unconsumed in Play; the next
            # process_owned_purchases (resume / next launch) retries it.
            _log.error("[IAP] Consume failed: %s", response_code)
            self._fire_failure(f"Consume error: {response_code}")

    def _acknowledge_purchase(self, purchase, product_id):
        """Acknowledge a non-consumable purchase (remove ads)."""
        from jnius import autoclass, PythonJavaClass, java_method

        AcknowledgePurchaseParams = autoclass(
            "com.android.billingclient.api.AcknowledgePurchaseParams"
        )
        token = purchase.getPurchaseToken()
        params = (
            AcknowledgePurchaseParams.newBuilder()
            .setPurchaseToken(token)
            .build()
        )
        manager = self
        key = f"ack:{token}"

        class _AckListener(PythonJavaClass):
            __javainterfaces__ = [
                "com/android/billingclient/api/"
                "AcknowledgePurchaseResponseListener"
            ]
            __javacontext__ = "app"

            @java_method(
                "(Lcom/android/billingclient/api/BillingResult;)V"
            )
            def onAcknowledgePurchaseResponse(
                self_inner, billing_result
            ):
                try:
                    code = billing_result.getResponseCode()
                except Exception as e:
                    _log.warning("[IAP] onAcknowledgePurchaseResponse error: %s", e)
                    code = -1
                Clock.schedule_once(
                    lambda dt: manager._on_acknowledged(
                        product_id, code, key
                    ),
                    0,
                )

        self._billing_client.acknowledgePurchase(
            params, self._hold_listener(key, _AckListener())
        )

    def _on_acknowledged(self, product_id, response_code, listener_key):
        self._release_listener(listener_key)
        from jnius import autoclass

        OK = autoclass(
            "com.android.billingclient.api.BillingClient$BillingResponseCode"
        ).OK
        if response_code == OK:
            _log.info("[IAP] Purchase acknowledged: %s", product_id)
            self._deliver_product(product_id)
        else:
            _log.error("[IAP] Acknowledge failed: %s", response_code)
            self._fire_failure(f"Acknowledge error: {response_code}")

    def _deliver_product(self, product_id):
        """Deliver the product and call success callback."""
        key = _PRODUCT_ID_TO_KEY.get(product_id)
        if key and key in self._purchase_callbacks:
            on_success, _ = self._purchase_callbacks.pop(key)
            if on_success:
                on_success()
            _log.info("[IAP] Delivered: %s", key)
        else:
            # No session callback: the purchase completed outside the UI
            # flow — found by process_owned_purchases (queryPurchasesAsync on
            # connect/resume: a pending payment that cleared while the app
            # was closed, or a consume interrupted by a crash) or by restore.
            # Play does NOT re-send those via onPurchasesUpdated by itself.
            # A consumable has already been consumed at this point — if we
            # only log, the player paid and got nothing. Grant directly.
            self._deliver_without_callback(key, product_id)

    def _deliver_without_callback(self, key, product_id):
        """Grant a purchase straight on the engine when no UI callback exists."""
        try:
            from kivy.app import App
            app = App.get_running_app()
            engine = getattr(app, "engine", None)
            if engine is None or not key:
                _log.error("[IAP] Delivered (no callback, no engine): %s", product_id)
                return
            if key == "remove_ads":
                if engine.ads_removed:
                    return  # already granted — owned purchase seen on connect
                engine.purchase_remove_ads()
                from game.ads import ad_manager
                ad_manager.hide_banner()
            else:
                result = engine.purchase_diamonds(key)
                if not result.ok:
                    _log.error("[IAP] Fallback delivery: unknown bundle %s", key)
                    return
            engine.save_async()
            _log.info("[IAP] Delivered without session callback: %s", key)
        except Exception as e:
            _log.error("[IAP] Fallback delivery failed for %s: %s", product_id, e)

    def _fire_failure(self, reason):
        """Call failure callback for the most recent purchase attempt."""
        if self._pending_purchase and self._pending_purchase in self._purchase_callbacks:
            _, on_failure = self._purchase_callbacks.pop(self._pending_purchase)
            if on_failure:
                on_failure(reason)
        self._pending_purchase = None

    def _purchase_android(self, product, on_success, on_failure):
        """Launch billing flow on Android."""
        try:
            from jnius import autoclass

            PythonActivity = autoclass("org.kivy.android.PythonActivity")
            BillingFlowParams = autoclass(
                "com.android.billingclient.api.BillingFlowParams"
            )
            ProductDetailsParams = autoclass(
                "com.android.billingclient.api.BillingFlowParams"
                "$ProductDetailsParams"
            )
            ArrayList = autoclass("java.util.ArrayList")

            detail = self._product_details.get(product["id"])
            if detail is None:
                # Through _fire_failure so the session callbacks stored by
                # purchase() are dropped too, not left pending.
                self._fire_failure("Product not available — try again later")
                return

            pdp = (
                ProductDetailsParams.newBuilder()
                .setProductDetails(detail)
                .build()
            )

            pdp_list = ArrayList()
            pdp_list.add(pdp)

            params = (
                BillingFlowParams.newBuilder()
                .setProductDetailsParamsList(pdp_list)
                .build()
            )

            activity = PythonActivity.mActivity
            result = self._billing_client.launchBillingFlow(activity, params)
            code = result.getResponseCode()
            _log.info("[IAP] launchBillingFlow code=%s", code)

        except Exception as e:
            _log.error("[IAP] Android purchase error: %s", e)
            self._fire_failure(str(e))
