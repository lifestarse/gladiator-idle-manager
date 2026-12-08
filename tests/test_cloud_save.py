# Build: 2
"""CloudSaveManager logic with Drive HTTP and Google Play Services faked.

Covers the monetization-cloud audit fixes: no empty-snapshot uploads, a
failed Drive lookup is never reported as "no cloud save", 401 → token
renewal, serialized uploads, sign-out dropping the autosync consent, and
on_auto_connected firing only for the silent startup sign-in.
"""
import io
import threading
import time
from urllib.error import HTTPError

import pytest


class _ImmediateClock:
    """Runs scheduled callbacks inline (no Kivy event loop in tests)."""

    @staticmethod
    def schedule_once(fn, timeout=0):
        fn(0)


@pytest.fixture
def mgr(monkeypatch):
    import game.cloud_save.cloudiomixin as cio
    import game.cloud_save.cloudauthmixin as cauth
    from game.cloud_save import CloudSaveManager
    monkeypatch.setattr(cio, "Clock", _ImmediateClock)
    monkeypatch.setattr(cauth, "Clock", _ImmediateClock)
    m = CloudSaveManager()
    m._initialized = True
    m._token = "tok-1"
    return m


def _http_error(code):
    return HTTPError("https://drive", code, "err", {}, io.BytesIO(b""))


def _wait(predicate, timeout=2.0):
    end = time.time() + timeout
    while time.time() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return False


SNAPSHOT = {"schema_version": 1, "saved_at": 123.0, "gold": 5}


# ---------- #0: empty snapshot never uploaded / applied ----------

def test_upload_refuses_empty_snapshot(mgr, monkeypatch):
    from game.cloud_save import NOTHING_TO_UPLOAD
    sent = []
    monkeypatch.setattr(mgr, "_send", lambda *a, **k: sent.append(a))
    results = []
    mgr.upload_save({}, lambda ok, msg: results.append((ok, msg)))
    assert results == [(False, NOTHING_TO_UPLOAD)]
    time.sleep(0.05)
    assert sent == []


def test_download_rejects_non_save_payload(mgr, monkeypatch):
    from game.cloud_save import INVALID_CLOUD_SAVE
    mgr._file_id = "f1"
    monkeypatch.setattr(mgr, "_send", lambda *a, **k: b"{}")
    results = []
    mgr.download_save(lambda ok, r: results.append((ok, r)))
    assert _wait(lambda: results)
    assert results == [(False, INVALID_CLOUD_SAVE)]


def test_download_accepts_legacy_save_without_schema_keys(mgr, monkeypatch):
    # Cloud saves uploaded by old releases have neither schema_version nor
    # saved_at; the engine migrates them as version 0.
    mgr._file_id = "f1"
    legacy = b'{"gold": 5, "fighters": []}'
    monkeypatch.setattr(mgr, "_send", lambda *a, **k: legacy)
    results = []
    mgr.download_save(lambda ok, r: results.append((ok, r)))
    assert _wait(lambda: results)
    assert results == [(True, {"gold": 5, "fighters": []})]


def test_legacy_cloud_save_applies(engine):
    # What _adopt_cloud does with a downloaded pre-schema save.
    engine.load(data={"gold": 777, "fighters": []})
    assert not getattr(engine, "_load_failed", False)
    assert engine.gold == 777


# ---------- #2: lookup failure != "no cloud save" ----------

def test_download_lookup_error_is_not_no_cloud_save(mgr, monkeypatch):
    from game.cloud_save import NO_CLOUD_SAVE

    def boom(*a, **k):
        raise TimeoutError("timed out")
    monkeypatch.setattr(mgr, "_send", boom)
    results = []
    mgr.download_save(lambda ok, r: results.append((ok, r)))
    assert _wait(lambda: results)
    ok, reason = results[0]
    assert ok is False
    assert reason != NO_CLOUD_SAVE


def test_download_confirmed_empty_is_no_cloud_save(mgr, monkeypatch):
    from game.cloud_save import NO_CLOUD_SAVE
    monkeypatch.setattr(mgr, "_send", lambda *a, **k: b'{"files": []}')
    results = []
    mgr.download_save(lambda ok, r: results.append((ok, r)))
    assert _wait(lambda: results)
    assert results == [(False, NO_CLOUD_SAVE)]


def test_upload_does_not_create_file_when_lookup_fails(mgr, monkeypatch):
    calls = []

    def send(token, url, timeout, data=None, method=None, content_type=None):
        calls.append(url)
        raise _http_error(503)
    monkeypatch.setattr(mgr, "_send", send)
    ok, _msg = mgr._upload_blocking(SNAPSHOT)
    assert ok is False
    assert len(calls) == 1  # only the lookup — no multipart create
    assert "uploadType=multipart" not in calls[0]


# ---------- #5: 401 → renew token once and retry ----------

def test_401_renews_token_and_retries(mgr, monkeypatch):
    tokens = []

    def send(token, url, timeout, data=None, method=None, content_type=None):
        tokens.append(token)
        if token == "tok-1":
            raise _http_error(401)
        return b'{"files": [{"id": "f9"}]}'

    def refresh(stale):
        assert stale == "tok-1"
        mgr._token = "tok-2"
        return True
    monkeypatch.setattr(mgr, "_send", send)
    monkeypatch.setattr(mgr, "_refresh_token", refresh)
    assert mgr._find_save_file() == "f9"
    assert tokens == ["tok-1", "tok-2"]


def test_second_401_drops_session(mgr, monkeypatch):
    from game.cloud_save import CloudAuthExpired
    mgr.autosync_uploads = True

    def send(*a, **k):
        raise _http_error(401)

    def refresh(stale):
        mgr._token = "tok-2"
        return True
    monkeypatch.setattr(mgr, "_send", send)
    monkeypatch.setattr(mgr, "_refresh_token", refresh)
    with pytest.raises(CloudAuthExpired):
        mgr._find_save_file()
    assert mgr.is_connected is False
    assert mgr.autosync_uploads is False


def test_refresh_token_network_error_keeps_session(mgr):
    class _Activity:
        pass

    class _AuthUtil:
        @staticmethod
        def clearToken(activity, token):
            raise OSError("java.io.IOException: network unreachable")

    class _Act:
        mActivity = _Activity()

    mgr._java = {"GoogleAuthUtil": _AuthUtil, "PythonActivity": _Act}
    mgr._account = object()
    assert mgr._refresh_token("tok-1") is False
    assert mgr.is_connected is True  # offline is not "auth lost"


# ---------- lens-complexity#4: uploads serialized, newest wins ----------

def test_uploads_never_overlap_and_create_one_file(mgr, monkeypatch):
    lock = threading.Lock()
    state = {"active": 0, "max_active": 0, "creates": 0, "patches": 0}
    release = threading.Event()

    def send(token, url, timeout, data=None, method=None, content_type=None):
        with lock:
            state["active"] += 1
            state["max_active"] = max(state["max_active"], state["active"])
        try:
            release.wait(1.0)
            if "uploadType=multipart" in url:
                state["creates"] += 1
                return b'{"id": "new-file"}'
            if method == "PATCH":
                state["patches"] += 1
                return b"{}"
            return b'{"files": []}'
        finally:
            with lock:
                state["active"] -= 1
    monkeypatch.setattr(mgr, "_send", send)
    done = []
    for i in range(3):
        mgr.upload_save(dict(SNAPSHOT, gold=i), lambda ok, msg: done.append(ok))
    release.set()
    assert _wait(lambda: len(done) == 3)
    assert state["max_active"] == 1
    assert state["creates"] == 1
    assert done == [True, True, True]


# ---------- #3 / lens#4: sign-out drops autosync consent ----------

def test_sign_out_resets_autosync_uploads(mgr):
    mgr.autosync_uploads = True
    mgr._file_id = "f1"
    mgr.sign_out()
    assert mgr.autosync_uploads is False
    assert mgr.is_connected is False
    assert mgr._file_id is None


# ---------- #4: on_auto_connected only for silent sign-in ----------

def _token_java():
    class _AuthUtil:
        @staticmethod
        def getToken(activity, account, scope):
            return "tok-new"

    class _Act:
        mActivity = object()

    return {"GoogleAuthUtil": _AuthUtil, "PythonActivity": _Act}


class _Account:
    def getAccount(self):
        return "acct"

    def getEmail(self):
        return "a@b.c"


@pytest.mark.parametrize("silent, expected", [(True, 1), (False, 0)])
def test_on_auto_connected_only_on_silent_sign_in(mgr, silent, expected):
    mgr._java = _token_java()
    fired = []
    mgr.on_auto_connected = lambda: fired.append(1)
    mgr._fetch_token(_Account(), on_success=lambda: None, silent=silent)
    assert mgr._token == "tok-new"
    assert len(fired) == expected


# ---------- engine side ----------

def test_save_async_returns_written_snapshot(engine):
    import json as _json
    data = engine.save_async()
    assert data["saved_at"] == engine.last_saved_at
    assert _wait(lambda: engine._save_async_worker._thread is None)
    with open(engine.SAVE_PATH, encoding="utf-8") as f:
        assert _json.load(f)["saved_at"] == data["saved_at"]


def test_save_async_blocked_returns_none(engine):
    engine._load_failed = True
    assert engine.save_async() is None


def test_loaded_saved_at_survives_snapshots(engine):
    """The startup "cloud newer" guard compares against loaded_saved_at;
    last_saved_at is re-stamped by every snapshot and can't serve."""
    engine.load(data=dict(engine._build_save_data(), saved_at=1000.0))
    assert engine.loaded_saved_at == 1000.0
    engine._build_save_data()
    assert engine.last_saved_at > 1000.0
    assert engine.loaded_saved_at == 1000.0


# ---------- LatestOnlyWorker ----------

def test_latest_only_worker_coalesces_and_fires_every_callback():
    from game.common.coalescing import LatestOnlyWorker
    gate = threading.Event()
    started = threading.Event()
    ran = []

    def job(payload):
        started.set()
        gate.wait(1.0)
        ran.append(payload)
        return payload

    worker = LatestOnlyWorker(job, name="test")
    got = []
    worker.submit(1, got.append)
    assert started.wait(1.0)       # job 1 running
    worker.submit(2, got.append)   # queued
    worker.submit(3, got.append)   # replaces 2
    gate.set()
    assert _wait(lambda: len(got) == 3)
    assert ran == [1, 3]
    assert got == [1, 3, 3]


def test_latest_only_worker_survives_raising_job():
    from game.common.coalescing import LatestOnlyWorker
    calls = []

    def job(payload):
        if payload == "bad":
            raise RuntimeError("dictionary changed size during iteration")
        return payload

    worker = LatestOnlyWorker(job, name="test", failure_result="FAILED")
    worker.submit("bad", calls.append)
    assert _wait(lambda: calls == ["FAILED"])
    worker.submit("good", calls.append)
    assert _wait(lambda: calls == ["FAILED", "good"])


def test_upload_unserializable_snapshot_reports_failure(mgr, monkeypatch):
    sent = []
    monkeypatch.setattr(mgr, "_send", lambda *a, **k: sent.append(a))
    results = []
    bad = dict(SNAPSHOT, junk=object())
    mgr.upload_save(bad, lambda ok, msg: results.append((ok, msg)))
    assert _wait(lambda: results)
    assert results[0][0] is False
    assert sent == []
