# Build: 4
"""CloudSaveManager _CloudIOMixin — Drive appDataFolder upload/download."""
from ._shared import *  # noqa: F401,F403
from ._shared import _ssl_ctx
from ._shared import _log

# multipart/related boundary for the create-file request.
_MULTIPART_BOUNDARY = "gladiator_boundary_123"


class _CloudIOMixin:
    # --- HTTP with token renewal ---

    def _send(self, token, url, timeout, data=None, method=None, content_type=None):
        headers = {"Authorization": f"Bearer {token}"}
        if content_type:
            headers["Content-Type"] = content_type
        req = Request(url, data=data, headers=headers, method=method)
        with urlopen(req, timeout=timeout, context=_ssl_ctx) as resp:
            return resp.read()

    def _request(self, url, timeout, data=None, method=None, content_type=None):
        """One Drive call; returns the response body (bytes).

        Google access tokens live ~1 hour. On HTTP 401 the token is renewed
        once (_refresh_token) and the call retried; if that fails the
        session is dropped (_on_auth_lost) and CloudAuthExpired raised, so
        a long session no longer fails every upload silently while the UI
        still reports "connected".
        """
        token = self._token
        try:
            return self._send(token, url, timeout, data, method, content_type)
        except HTTPError as exc:
            if exc.code != HTTP_UNAUTHORIZED:
                raise
        if not self._refresh_token(token):
            raise CloudAuthExpired("Drive token renewal failed")
        try:
            return self._send(self._token, url, timeout, data, method, content_type)
        except HTTPError as exc:
            if exc.code == HTTP_UNAUTHORIZED:
                self._on_auth_lost()
                raise CloudAuthExpired("Drive rejected the renewed token") from exc
            raise

    def _find_save_file(self):
        """Save file ID in appDataFolder, or None if Drive has no save.

        Request errors propagate: "lookup failed" must never be mistaken for
        "no cloud save" (callers seed the cloud from local on the latter).
        """
        if self._file_id:
            return self._file_id
        params = urlencode({
            "spaces": "appDataFolder",
            "q": f"name='{CLOUD_SAVE_FILENAME}'",
            "fields": "files(id,name)",
            # Duplicates left by older builds' concurrent creates: always
            # pick the newest instead of an arbitrary one.
            "orderBy": "modifiedTime desc",
            "pageSize": "1",
        })
        body = self._request(f"{DRIVE_FILES_URL}?{params}", FIND_TIMEOUT_S)
        files = json.loads(body.decode("utf-8")).get("files", [])
        if files:
            self._file_id = files[0]["id"]
            return self._file_id
        return None

    # --- Upload ---

    def upload_save(self, save_data, on_done=None):
        """Upload save to Drive appDataFolder.

        Uploads run one at a time on a LatestOnlyWorker: a newer snapshot
        replaces a queued older one, so concurrent callers (30s autosave,
        on_stop, manual button) can neither create duplicate files nor
        finish out of order. `on_done(ok, msg)` runs on the Kivy thread.
        """
        if not self._initialized or not self._token:
            self._set_status()
            if on_done:
                on_done(False, "Not connected")
            return
        if not is_valid_save_payload(save_data):
            # engine.save() returns {} while saving is blocked after a failed
            # load — uploading that would replace the (possibly only intact)
            # cloud copy with an empty save.
            _log.warning("[CloudSave] Upload refused: not a save snapshot")
            if on_done:
                on_done(False, NOTHING_TO_UPLOAD)
            return
        callback = None
        if on_done:
            def callback(result, cb=on_done):
                Clock.schedule_once(lambda dt: cb(*result), 0)
        self._upload_worker.submit(save_data, callback)

    def _upload_blocking(self, save_data):
        """LatestOnlyWorker job: one upload. Returns (ok, message)."""
        if not self._initialized:
            # Signed out (or auth lost) while this snapshot was queued.
            return False, "Not connected"
        try:
            content = json.dumps(save_data).encode("utf-8")
        except (TypeError, ValueError) as exc:
            # A value json can't serialize (or a circular reference).
            _log.warning("[CloudSave] Upload refused: unserializable save: %s", exc)
            err = str(exc)
            Clock.schedule_once(
                lambda dt, e=err: self._set_status("cloud_failed", reason=e), 0)
            return False, err
        try:
            file_id = self._find_save_file()
            if file_id:
                self._request(
                    f"{DRIVE_UPLOAD_URL}/{file_id}?uploadType=media",
                    TRANSFER_TIMEOUT_S, data=content, method="PATCH",
                    content_type="application/json",
                )
            else:
                self._create_save_file(content)
        except CLOUD_IO_ERRORS as exc:
            _log.info("[CloudSave] Upload error: %s", exc)
            err = str(exc)
            Clock.schedule_once(
                lambda dt, e=err: self._set_status("cloud_failed", reason=e), 0)
            return False, err
        Clock.schedule_once(lambda dt: self._set_status("cloud_uploaded"), 0)
        return True, "Saved!"

    def _create_save_file(self, content):
        boundary = _MULTIPART_BOUNDARY
        metadata = json.dumps({
            "name": CLOUD_SAVE_FILENAME,
            "parents": ["appDataFolder"],
        }).encode("utf-8")
        body = (
            f"--{boundary}\r\n"
            f"Content-Type: application/json; charset=UTF-8\r\n\r\n"
        ).encode() + metadata + (
            f"\r\n--{boundary}\r\n"
            f"Content-Type: application/json\r\n\r\n"
        ).encode() + content + f"\r\n--{boundary}--".encode()
        resp = self._request(
            f"{DRIVE_UPLOAD_URL}?uploadType=multipart&fields=id",
            TRANSFER_TIMEOUT_S, data=body,
            content_type=f"multipart/related; boundary={boundary}",
        )
        self._file_id = json.loads(resp.decode("utf-8")).get("id")

    # --- Download ---

    def download_save(self, on_done=None):
        """Download save from Drive. `on_done(ok, dict_or_message)` runs on
        the Kivy thread; (False, NO_CLOUD_SAVE) only when Drive confirmed
        there is no save file."""
        if not self._initialized or not self._token:
            if on_done:
                on_done(False, "Not connected")
            return

        def _do_download():
            try:
                file_id = self._find_save_file()
                if file_id:
                    body = self._request(
                        f"{DRIVE_FILES_URL}/{file_id}?alt=media",
                        TRANSFER_TIMEOUT_S,
                    )
                    data = json.loads(body.decode("utf-8"))
            except CLOUD_IO_ERRORS as exc:
                err = str(exc)
                _log.info("[CloudSave] Download error: %s", exc)
                Clock.schedule_once(
                    lambda dt, e=err: self._set_status("cloud_failed", reason=e), 0
                )
                if on_done:
                    Clock.schedule_once(lambda dt, e=err: on_done(False, e), 0)
                return
            if not file_id:
                result = (False, NO_CLOUD_SAVE)
            elif not is_valid_cloud_save(data):
                _log.warning("[CloudSave] Cloud file is not a save snapshot")
                Clock.schedule_once(
                    lambda dt: self._set_status(
                        "cloud_failed", reason=INVALID_CLOUD_SAVE), 0
                )
                result = (False, INVALID_CLOUD_SAVE)
            else:
                Clock.schedule_once(
                    lambda dt: self._set_status("cloud_loaded"), 0
                )
                result = (True, data)
            if on_done:
                Clock.schedule_once(lambda dt, r=result: on_done(*r), 0)

        threading.Thread(target=_do_download, daemon=True).start()
