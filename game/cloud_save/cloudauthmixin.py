# Build: 9
"""CloudSaveManager _CloudAuthMixin."""
from ._shared import *  # noqa: F401,F403
from ._shared import _log, _mask_email, classify_signin_error
from game.common import account_has_scopes, poll_signed_in_account


class _CloudAuthMixin:
    def _build_gso(self):
        """Build GoogleSignInOptions with Drive scope (must run on main thread)."""
        GSO = self._java["GoogleSignInOptions"]
        GSOBuilder = self._java["GSOBuilder"]
        Scope = self._java["Scope"]

        drive_scope = Scope(DRIVE_APPDATA_SCOPE)
        self._drive_scope = drive_scope
        return (
            GSOBuilder(GSO.DEFAULT_SIGN_IN)
            .requestEmail()
            .requestScopes(drive_scope)
            .build()
        )

    def _check_existing_account(self):
        """Check if user is already signed in (main thread)."""
        try:
            GoogleSignIn = self._java["GoogleSignIn"]
            activity = self._java["PythonActivity"].mActivity
            account = GoogleSignIn.getLastSignedInAccount(activity)
            # The last account may have signed in for Play Games only (the
            # leaderboard's GSO): without the Drive scope a silent getToken
            # can only fail, so treat it as "sign-in required".
            if (account is not None and account_has_scopes(
                    GoogleSignIn, account, (self._drive_scope,)) is False):
                _log.info("[CloudSave] Signed-in account lacks the Drive scope")
                account = None
            if account is not None:
                self.user_email = account.getEmail() or ""
                # Clear any stale status while the OAuth token is fetched;
                # "Connected" lands when the background fetch succeeds.
                self._set_status()
                # Get token in background (only uses GoogleAuthUtil — already loaded)
                threading.Thread(
                    target=self._fetch_token, args=(account,),
                    kwargs={"silent": True}, daemon=True,
                ).start()
            else:
                self._set_status()
        except Exception as exc:
            _log.info("[CloudSave] Account check failed: %s", exc)
            self._set_status()

    def _get_token(self, account):
        """Blocking GoogleAuthUtil.getToken — background threads only."""
        activity = self._java["PythonActivity"].mActivity
        return self._java["GoogleAuthUtil"].getToken(
            activity, account.getAccount(), f"oauth2:{DRIVE_APPDATA_SCOPE}"
        )

    def _fetch_token(self, account, on_success=None, on_failure=None, silent=False):
        """Get OAuth2 token (background thread — only uses pre-loaded classes).

        `silent` marks the startup path (_check_existing_account): only that
        one fires on_auto_connected. An interactive sign-in has its own
        on_success flow with a confirmation dialog; running the silent-path
        sync next to it downloaded twice and could arm autosync uploads
        before the user answered that dialog.
        """
        try:
            token = self._get_token(account)
            self._token = token
            self._account = account
            self._initialized = True
            email = account.getEmail() or ""
            _log.info("[CloudSave] Got auth token for %s", _mask_email(email))
            # NB: no local `from kivy.clock import Clock` here — a conditional
            # local import shadows the module-level Clock for the WHOLE
            # function, so the silent sign-in path (on_success=None) crashed
            # with UnboundLocalError below and on_auto_connected never fired.
            if on_success:
                Clock.schedule_once(lambda dt: on_success(), 0)
            Clock.schedule_once(lambda dt: self._set_status("cloud_connected"), 0)
            if silent and self.on_auto_connected:
                Clock.schedule_once(lambda dt: self.on_auto_connected(), 0.5)
        except Exception as exc:
            err_key = classify_signin_error(exc)
            _log.info("[CloudSave] Token error (%s): %s", err_key, exc)
            Clock.schedule_once(
                lambda dt, k=err_key: self._set_status(k), 0
            )
            if on_failure:
                Clock.schedule_once(lambda dt: on_failure(err_key), 0)

    def sign_in(self, on_success=None, on_failure=None):
        """Start interactive Google Sign-In (main thread for intent, bg for token)."""
        if platform != "android" or not self._java or not self._gso:
            if on_failure:
                on_failure("cloud_err_unavailable")
            return

        if self._signing_in:
            if on_failure:
                on_failure("cloud_err_in_progress")
            return
        self._signing_in = True

        try:
            GoogleSignIn = self._java["GoogleSignIn"]
            activity = self._java["PythonActivity"].mActivity
            client = GoogleSignIn.getClient(activity, self._gso)

            # Launch sign-in intent (non-blocking, on main thread)
            sign_in_intent = client.getSignInIntent()
            activity.startActivityForResult(sign_in_intent, RC_CLOUD_SIGN_IN)

            def _on_found(acc):
                self._sign_in_poll = None
                self.user_email = acc.getEmail() or ""
                self._signing_in = False
                threading.Thread(
                    target=self._fetch_token,
                    args=(acc, on_success, on_failure),
                    daemon=True,
                ).start()

            def _on_timeout():
                # Polling timed out without an account appearing. Most common
                # cause is the user dismissing the picker; less commonly a
                # silent failure inside Play Services. We can't tell apart
                # without onActivityResult, so report cancellation and let
                # the user retry.
                self._sign_in_poll = None
                self._signing_in = False
                self._set_status("cloud_err_cancelled")
                if on_failure:
                    on_failure("cloud_err_cancelled")

            # Only an account holding the Drive scope counts: an account
            # already signed in (e.g. for Play Games) would otherwise end the
            # poll on its first tick, while the consent screen is still open.
            self._sign_in_poll = poll_signed_in_account(
                google_sign_in=GoogleSignIn, activity=activity,
                on_found=_on_found, on_timeout=_on_timeout,
                scopes=(self._drive_scope,), label="CloudSave",
            )

        except Exception as exc:
            self._signing_in = False
            err_key = classify_signin_error(exc)
            _log.info("[CloudSave] Sign-in error (%s): %s", err_key, exc)
            self._set_status(err_key)
            if on_failure:
                on_failure(err_key)

    def _refresh_token(self, stale_token):
        """Renew an access token Drive rejected with 401 (background thread).

        Returns True when a usable token is in place. Serialized so the
        upload worker and a download thread don't both renew: whoever comes
        second sees the token already changed and just retries with it.
        """
        with self._token_lock:
            if self._token and self._token != stale_token:
                return True
            account = self._account
            if account is None or not self._java:
                return False
            try:
                activity = self._java["PythonActivity"].mActivity
                # getToken hands back its cached (expired) token until it
                # is cleared.
                self._java["GoogleAuthUtil"].clearToken(activity, stale_token)
                self._token = self._get_token(account)
                _log.info("[CloudSave] Drive token renewed")
                return True
            except Exception as exc:
                # JNI boundary: GoogleAuthUtil reports failures as Java
                # exceptions (jnius.JavaException), not Python types.
                err_key = classify_signin_error(exc)
                _log.info("[CloudSave] Token renewal failed (%s): %s", err_key, exc)
                if err_key != "cloud_err_network":
                    # Revoked / needs user action — offline is not a
                    # reason to drop the session.
                    self._on_auth_lost()
                return False

    def _on_auth_lost(self):
        """Drive access is gone for good: ask the user to sign in again
        instead of failing every autosave upload behind a "connected" UI."""
        Clock.schedule_once(
            lambda dt: self._end_session(), 0
        )

    def _end_session(self):
        """Forget the signed-in session, including the consent to stream
        autosaves up: the next sign-in (possibly another account, or one
        whose cloud moved on meanwhile) must decide that again rather than
        overwrite that account's cloud save on the next 30s tick."""
        self._token = None
        self._initialized = False
        self._file_id = None
        self._account = None
        self.user_email = ""
        self.autosync_uploads = False
        self._set_status()

    def sign_out(self, on_done=None):
        """Sign out of Google account."""
        if self._sign_in_poll is not None:
            self._sign_in_poll.cancel()
            self._sign_in_poll = None
            self._signing_in = False
        if platform != "android" or not self._java or not self._gso:
            self._end_session()
            if on_done:
                on_done()
            return
        try:
            GoogleSignIn = self._java["GoogleSignIn"]
            activity = self._java["PythonActivity"].mActivity
            client = GoogleSignIn.getClient(activity, self._gso)
            client.signOut()
        except Exception as exc:
            _log.info("[CloudSave] Sign-out error: %s", exc)
        self._end_session()
        if on_done:
            Clock.schedule_once(lambda dt: on_done(), 0)

    @property
    def is_connected(self):
        return self._initialized
