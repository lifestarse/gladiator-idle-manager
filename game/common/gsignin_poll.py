# Build: 2
"""Shared Clock-based poll for Google Sign-In result.

Both CloudSaveManager (Drive appData OAuth) and LeaderboardManager
(Play Games SSO) need the same post-intent poll: they `startActivityForResult`
a sign-in Intent, then wait for the account to appear via
`GoogleSignIn.getLastSignedInAccount()`. A background thread + sleep would
block the app teardown / pause path; using Kivy's Clock keeps the poll on
the main thread and lets the caller cancel it through the returned event.

getLastSignedInAccount() is shared by every GoogleSignInOptions in the app:
it returns whatever account signed in last, whatever scopes it was granted.
An account that was ALREADY there (signed in for the other service) would
satisfy a bare non-None check on the very first tick, while the picker or
the consent screen is still open. So callers pass the scopes they need and
the poll only accepts an account that holds them (account_has_scopes).

The two callers differ only in what they do on success (fetch Drive token
vs. stash `self._account`), so this helper takes `on_found` / `on_timeout`
callbacks and nothing more. Each caller owns its own `self._signing_in`
flag — the helper is stateless, which keeps it safe to import from either
side without a back-reference cycle.
"""
import logging

from kivy.clock import Clock

_log = logging.getLogger(__name__)

# What a jnius call into Play Services can raise: JavaException for a Java
# throw or an unmatched signature, TypeError/AttributeError for a Python-side
# argument or class mismatch. jnius exists only on Android.
try:
    from jnius import JavaException
    _JNI_FAULTS = (JavaException, TypeError, AttributeError)
except ImportError:
    _JNI_FAULTS = (TypeError, AttributeError)


def account_has_scopes(google_sign_in, account, scopes):
    """True/False: `account` was granted every Scope in `scopes`.

    None when the check itself could not run (an old Play Services without
    GoogleSignIn.hasPermissions, a jnius signature mismatch) — the caller
    then decides, typically by accepting the account as before.
    """
    if account is None:
        return False
    if any(scope is None for scope in scopes):
        return None  # the Scope class never loaded: nothing to check against
    try:
        return bool(google_sign_in.hasPermissions(account, *scopes))
    except _JNI_FAULTS as exc:
        _log.warning("[SignIn] scope check unavailable: %s", exc)
        return None


def poll_signed_in_account(google_sign_in, activity, on_found, on_timeout,
                           scopes=(), max_attempts=30, interval=1.0,
                           label="SignIn"):
    """Poll `getLastSignedInAccount(activity)` via Clock until it is usable.

    Args:
      google_sign_in: GoogleSignIn Java class (``self._java["GoogleSignIn"]``).
      activity: Android activity (``self._java["PythonActivity"].mActivity``).
      on_found(account): fired on the main thread with the signed-in account.
      on_timeout(): fired on the main thread if no account appears in time.
      scopes: Scope objects the account must hold to count as signed in.
        An account without them keeps the poll running (the user may still
        be on the consent screen). Empty = any account.
      max_attempts: number of poll ticks before giving up (default 30).
      interval: seconds between polls (default 1.0 → ~30 s total).
      label: short tag included in poll-error logs so you can tell
        "CloudSave" vs "Leaderboard" apart in logcat.

    Returns the ClockEvent: `.cancel()` stops the poll (sign-out, app stop).
    The poll stops itself on success or timeout; a jnius error on a tick is
    logged and the poll continues — one hiccup must not abort the wait.
    """
    attempts = [0]

    def _tick(dt):
        attempts[0] += 1
        if attempts[0] > max_attempts:
            event.cancel()
            on_timeout()
            return
        try:
            acc = google_sign_in.getLastSignedInAccount(activity)
        except _JNI_FAULTS as exc:
            # jnius can raise if the sign-in intent hasn't finished yet.
            _log.warning("[%s] Sign-in poll error: %s", label, exc)
            return
        if acc is None:
            return
        if scopes and account_has_scopes(google_sign_in, acc, scopes) is False:
            # Signed in, but not (yet) for this service.
            return
        event.cancel()
        on_found(acc)

    event = Clock.schedule_interval(_tick, interval)
    return event
