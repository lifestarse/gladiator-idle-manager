# Build: 1
"""IAPManager Android billing logic with pyjnius / BillingClient faked.

Covers the monetization-cloud audit fixes: owned purchases are processed
on connect, a purchase already being finished is not handled twice,
listener proxies are held per operation, billing reconnects after a
service disconnect, and the product catalog derives from DIAMOND_BUNDLES.
"""
import sys
import types

import pytest

PURCHASED, PENDING = 1, 2
OK = 0


class _JavaException(Exception):
    pass


class _BRC:
    OK = OK
    USER_CANCELED = 1


class _PurchaseState:
    PURCHASED = PURCHASED
    PENDING = PENDING


class _Builder:
    def __getattr__(self, name):
        return lambda *a, **k: self

    def build(self):
        return object()


class _ParamsCls:
    @staticmethod
    def newBuilder():
        return _Builder()


_CLASSES = {
    "com.android.billingclient.api.BillingClient$BillingResponseCode": _BRC,
    "com.android.billingclient.api.Purchase$PurchaseState": _PurchaseState,
    "com.android.billingclient.api.ConsumeParams": _ParamsCls,
    "com.android.billingclient.api.AcknowledgePurchaseParams": _ParamsCls,
    "com.android.billingclient.api.QueryPurchasesParams": _ParamsCls,
    "com.android.billingclient.api.BillingClient$ProductType": types.SimpleNamespace(INAPP="inapp"),
}


@pytest.fixture
def fake_jnius(monkeypatch):
    mod = types.ModuleType("jnius")
    mod.autoclass = lambda name: _CLASSES[name]
    mod.JavaException = _JavaException
    mod.PythonJavaClass = object
    mod.java_method = lambda sig: (lambda fn: fn)
    monkeypatch.setitem(sys.modules, "jnius", mod)
    return mod


class _List:
    def __init__(self, items):
        self._items = list(items)

    def size(self):
        return len(self._items)

    def get(self, i):
        return self._items[i]


class _Purchase:
    def __init__(self, product_id, token, state=PURCHASED, acked=False):
        self._pid, self._token, self._state, self._acked = product_id, token, state, acked

    def getPurchaseState(self):
        return self._state

    def getProducts(self):
        return _List([self._pid])

    def getPurchaseToken(self):
        return self._token

    def isAcknowledged(self):
        return self._acked


class _Client:
    def __init__(self, owned=()):
        self.consumed, self.acked, self.connects = [], [], 0
        self.owned = list(owned)
        self.listeners = []

    def consumeAsync(self, params, listener):
        self.consumed.append(listener)

    def acknowledgePurchase(self, params, listener):
        self.acked.append(listener)

    def queryPurchasesAsync(self, params, listener):
        self.listeners.append(listener)
        listener.onQueryPurchasesResponse(None, _List(self.owned))

    def startConnection(self, listener):
        self.connects += 1


class _Clock:
    def __init__(self):
        self.events = []

    def schedule_once(self, fn, timeout=0):
        if timeout == 0:
            fn(0)
            return None
        ev = types.SimpleNamespace(fn=fn, timeout=timeout, cancel=lambda: None)
        self.events.append(ev)
        return ev


@pytest.fixture
def mgr(monkeypatch, fake_jnius):
    import game.iap._core as core
    import game.iap.iapandroidinitmixin as init_mx
    import game.iap.iapandroidpurchasemixin as purch_mx
    import game.iap.iapandroidrestoremixin as rest_mx
    clock = _Clock()
    for mod in (init_mx, purch_mx, rest_mx):
        monkeypatch.setattr(mod, "Clock", clock)
    monkeypatch.setattr(core, "platform", "android")
    m = core.IAPManager()
    m._billing_client = _Client()
    m._initialized = True
    m._state_listener = object()
    m.clock = clock
    return m


# ---------- catalog ----------

def test_every_diamond_bundle_is_a_consumable_product():
    from game.diamonds import DIAMOND_BUNDLES
    from game.iap import PRODUCTS
    for bundle in DIAMOND_BUNDLES:
        assert PRODUCTS[bundle["id"]]["consumable"] is True
    gem_products = {k for k, v in PRODUCTS.items() if v["consumable"]}
    assert gem_products == {b["id"] for b in DIAMOND_BUNDLES}
    assert PRODUCTS["remove_ads"]["consumable"] is False


# ---------- owned purchases on connect (#6 / lens-security#3) ----------

def test_billing_connect_processes_owned_purchases(mgr, monkeypatch):
    mgr._billing_client.owned = [
        _Purchase("com.gladiator.gems_500", "t-gems"),
        _Purchase("com.gladiator.remove_ads", "t-ads"),
        _Purchase("com.gladiator.gems_100", "t-pend", state=PENDING),
    ]
    monkeypatch.setattr(mgr, "_query_product_details", lambda: None)
    mgr._initialized = False
    mgr._on_billing_setup(OK)
    client = mgr._billing_client
    assert len(client.consumed) == 1          # unconsumed gems finished
    assert len(client.acked) == 1             # unacknowledged remove_ads
    assert "consume:t-gems" in mgr._live_listeners
    assert "ack:t-ads" in mgr._live_listeners
    assert not any(k.startswith("query:") for k in mgr._live_listeners)


def test_consumed_owned_purchase_is_credited_without_callback(mgr, monkeypatch):
    delivered = []
    monkeypatch.setattr(mgr, "_deliver_without_callback",
                        lambda key, pid: delivered.append(key))
    mgr._billing_client.owned = [_Purchase("com.gladiator.gems_1000", "t1")]
    mgr.process_owned_purchases()
    mgr._on_consumed("com.gladiator.gems_1000", OK, "consume:t1")
    assert delivered == ["gems_1000"]
    assert mgr._live_listeners == {}


def test_purchase_in_flight_is_not_handled_twice(mgr):
    p = _Purchase("com.gladiator.gems_100", "dup")
    mgr._handle_purchase(p)
    mgr._handle_purchase(p)   # e.g. onPurchasesUpdated after the resume query
    assert len(mgr._billing_client.consumed) == 1


def test_concurrent_consumes_keep_every_listener(mgr):
    mgr._handle_purchase(_Purchase("com.gladiator.gems_100", "a"))
    mgr._handle_purchase(_Purchase("com.gladiator.gems_500", "b"))
    assert {"consume:a", "consume:b"} <= set(mgr._live_listeners)


def test_restore_finishes_and_reports(mgr):
    mgr._billing_client.owned = [
        _Purchase("com.gladiator.remove_ads", "ra", acked=True),
        _Purchase("com.gladiator.gems_2500", "g"),
    ]
    got = []
    mgr.restore_purchases(got.append)
    assert got == [["remove_ads", "gems_2500"]]
    assert len(mgr._billing_client.consumed) == 1


# ---------- reconnect (#7) ----------

def test_disconnect_schedules_reconnect_with_backoff(mgr):
    from game.iap import BILLING_RECONNECT_DELAY_INITIAL_S
    mgr._on_billing_disconnected()
    assert mgr._initialized is False
    assert len(mgr.clock.events) == 1
    ev = mgr.clock.events[0]
    assert ev.timeout == BILLING_RECONNECT_DELAY_INITIAL_S
    mgr._on_billing_disconnected()          # already scheduled → no duplicate
    assert len(mgr.clock.events) == 1
    ev.fn(0)
    assert mgr._billing_client.connects == 1
    mgr._on_billing_setup(-1)               # reconnect attempt failed
    assert mgr.clock.events[-1].timeout == 2 * BILLING_RECONNECT_DELAY_INITIAL_S


def test_reconnect_skipped_when_library_reconnected_first(mgr):
    mgr._on_billing_disconnected()
    mgr._initialized = True
    mgr.clock.events[0].fn(0)
    assert mgr._billing_client.connects == 0


def test_ios_refuses_purchases(monkeypatch):
    import game.iap._core as core
    monkeypatch.setattr(core, "platform", "ios")
    m = core.IAPManager()
    m.init()
    granted, failed = [], []
    m.purchase("gems_100", lambda: granted.append(1), failed.append)
    assert granted == [] and failed
