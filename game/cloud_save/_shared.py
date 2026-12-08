# Build: 9
"""
Google Drive cloud save — works on Android via Google Sign-In + REST API.

All Java (pyjnius) calls happen on the main thread.
Only HTTP requests (Drive API) run in background threads.
"""

import logging

_log = logging.getLogger(__name__)
import json
import time
import ssl
import threading
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from urllib.parse import urlencode
from kivy.utils import platform
from kivy.clock import Clock

# Build SSL context. certifi is a required dependency (see buildozer.spec) — it
# provides a CA bundle for Android, where Python can't reliably find system certs.
# If certifi is missing, fall back to system certs; do NOT disable verification,
# since this path transmits the Google OAuth token and cloud save data.
try:
    import certifi
    _ssl_ctx = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    _ssl_ctx = ssl.create_default_context()

CLOUD_SAVE_FILENAME = "gladiator_idle_save.json"
# OAuth scope the cloud save needs: the app's hidden Drive appData folder.
DRIVE_APPDATA_SCOPE = "https://www.googleapis.com/auth/drive.appdata"
# startActivityForResult request code for the cloud sign-in intent. Distinct
# from the leaderboard's codes (game/leaderboard/_shared.py: 9001, 9002).
RC_CLOUD_SIGN_IN = 9003
DRIVE_FILES_URL = "https://www.googleapis.com/drive/v3/files"
DRIVE_UPLOAD_URL = "https://www.googleapis.com/upload/drive/v3/files"
DRIVE_APPDATA_SCOPE = "https://www.googleapis.com/auth/drive.appdata"

FIND_TIMEOUT_S = 15
TRANSFER_TIMEOUT_S = 30
HTTP_UNAUTHORIZED = 401

# on_done(False, NO_CLOUD_SAVE) from download_save means Drive ANSWERED and
# the appDataFolder holds no save. Callers may seed the cloud from local on
# this result only — a failed lookup (timeout, 5xx, DNS, expired token)
# reports its own error instead, because seeding after a failed lookup
# overwrote real cloud saves once the network came back.
NO_CLOUD_SAVE = "No cloud save found"
NOTHING_TO_UPLOAD = "Nothing to upload"
INVALID_CLOUD_SAVE = "Invalid cloud save"
UPLOAD_FAILED = "Upload failed"

# Keys every real save snapshot carries (persistencesnapshotmixin). An
# empty {} — what engine.save() returns while saving is blocked after a
# failed load — must never reach the cloud or be applied from it.
REQUIRED_SAVE_KEYS = ("schema_version", "saved_at")

# Keys present in every save format ever uploaded to the cloud (since the
# first cloud-save build). Cloud files written by older releases lack
# REQUIRED_SAVE_KEYS — the engine migrates them as schema version 0 — so
# a download is only checked against these.
LEGACY_SAVE_KEYS = ("gold", "fighters")


class CloudAuthExpired(Exception):
    """The Drive token was rejected and could not be renewed."""


# Everything a Drive round-trip can raise: URLError/HTTPError/timeouts are
# OSError, a truncated body is HTTPException, bad JSON is ValueError, a
# response without the expected key is KeyError.
CLOUD_IO_ERRORS = (OSError, HTTPException, ValueError, KeyError, CloudAuthExpired)


def _has_keys(data, keys) -> bool:
    return isinstance(data, dict) and all(k in data for k in keys)


def is_valid_save_payload(data) -> bool:
    """True if `data` is a current save snapshot (upload check), not an
    empty stub."""
    return _has_keys(data, REQUIRED_SAVE_KEYS)


def is_valid_cloud_save(data) -> bool:
    """True if a downloaded cloud file is a save of any schema version."""
    return _has_keys(data, LEGACY_SAVE_KEYS)


def _mask_email(email):
    """Mask email for logs: "alice@example.com" -> "a***@example.com"."""
    if not email or "@" not in email:
        return "<empty>"
    local, _, domain = email.partition("@")
    if not local:
        return "***@" + domain
    return local[0] + "***@" + domain


# Google Sign-In ApiException status codes we recognize (see CommonStatusCodes
# and GoogleSignInStatusCodes). Returned as substrings inside Java exception
# messages, e.g. "ApiException: 12501: Sign in cancelled".
def classify_signin_error(exc):
    """Map a sign-in / token exception to a localization key.

    Returned key matches a translation entry in data/languages/{en,ru}.json.
    Order matters: more specific patterns first.
    """
    msg = str(exc).lower()
    name = type(exc).__name__.lower()
    if "12501" in msg or "cancel" in msg:
        return "cloud_err_cancelled"
    if "12502" in msg or "currently_in_progress" in msg or "in progress" in msg:
        return "cloud_err_in_progress"
    if "userrecoverable" in name or "userrecoverable" in msg:
        return "cloud_err_recoverable"
    if "developererror" in msg or "developer_error" in msg or " 10:" in msg:
        return "cloud_err_config"
    if "permission denied" in msg or "blocked" in msg or "security" in name:
        return "cloud_err_blocked"
    if (
        "network" in msg or "unreachable" in msg or "connection" in msg
        or "timeout" in msg or "timed out" in msg
        or "ioerror" in name or "ioexception" in msg or " 7:" in msg
    ):
        return "cloud_err_network"
    return "cloud_err_generic"


