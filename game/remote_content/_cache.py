# Build: 4
"""On-device cache for remote content, plus the safe-mode marker.

Patches fetched during a run are applied on the NEXT launch, never mid-session.
Startup therefore reads only this cache: no network in the critical path, the
same content offline as online, and no chance of a screen being rebuilt under a
half-applied patch while the player is looking at it.

The safe-mode marker is what makes that survivable. A bad patch published to
GitHub would otherwise reach every player at once and brick them, with a Play
release — hours of review — as the only remedy. Instead:

    startup: marker present?  -> last run died while patched, drop the cache
             else             -> write marker, apply patches
    UI built successfully     -> clear marker

so a fatal patch heals itself. Dropping the cache alone would not be enough:
the same launch's background sync would see no cached revision and fetch the
very same patch again, so every other launch would crash until a new revision
is published. Each surviving marker therefore counts a STRIKE against the
revisions that were cached when the launch died, and a revision with
STRIKES_TO_QUARANTINE strikes in a row is quarantined: sync() refuses to cache
it again. A single strike only costs one bundled launch and a re-download — a
marker also survives a launch the OS killed in its first seconds, which is not
the patch's fault — and a launch that survives its patches clears the count.
A new revision of the same patch is not affected.
"""
from __future__ import annotations

import json
import logging
import time

from game.storage import user_data_dir

_log = logging.getLogger(__name__)

CACHE_PREFIX = ".gladiator_content_"
CACHE_SUFFIX = ".json"
MARKER_NAME = ".gladiator_content_applying"
# {cache name: [revision, strikes]} — patched launches in a row that died with
# this revision cached. No .json suffix on purpose, like the marker: it must
# survive discard_all() and must not count as a cached patch.
QUARANTINE_NAME = ".gladiator_content_quarantine"
STRIKES_TO_QUARANTINE = 2


def _path(name):
    return user_data_dir() / f"{CACHE_PREFIX}{name}{CACHE_SUFFIX}"


def cache_files():
    """Every cache file on disk, the manifest included."""
    return user_data_dir().glob(f"{CACHE_PREFIX}*{CACHE_SUFFIX}")


def read(name, ttl_s=None):
    """Return a cached payload, or None if absent, unreadable or stale.

    ttl_s=None means "no expiry" — content caches are replaced by revision
    comparison against the manifest, not by age. The manifest itself passes a
    TTL so a dead upstream is retried rather than trusted forever.
    """
    path = _path(name)
    if not path.exists():
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            wrapper = json.load(handle)
    except (json.JSONDecodeError, OSError) as exc:
        _log.warning("[remote] unreadable cache %s: %s", path.name, exc)
        return None
    if not isinstance(wrapper, dict):
        return None
    if ttl_s is not None:
        age = time.time() - wrapper.get("_cached_at", 0)
        # A negative age means the cache was written while the clock ran ahead
        # (players move it forward for offline progress, then back). Trusting
        # it would freeze the cache until real time caught up with that stamp.
        if age < 0 or age > ttl_s:
            return None
    return wrapper.get("payload")


def write(name, payload, revision=None):
    """Persist a payload. Silent on failure — the cache is an optimisation."""
    try:
        with open(_path(name), "w", encoding="utf-8") as handle:
            json.dump({"_cached_at": time.time(), "_revision": revision,
                       "payload": payload}, handle, ensure_ascii=False)
    except OSError as exc:
        _log.warning("[remote] failed to write cache %s: %s", name, exc)


def revision(name):
    """The revision stored alongside a cached payload, or None."""
    path = _path(name)
    if not path.exists():
        return None
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle).get("_revision")
    except (json.JSONDecodeError, OSError, AttributeError):
        return None


def discard(name):
    """Delete one cached payload. Silent when it is already gone."""
    try:
        _path(name).unlink(missing_ok=True)
    except OSError as exc:
        _log.warning("[remote] could not discard cache %s: %s", name, exc)


def discard_all():
    """Delete every cached patch. Used when the previous launch died patched."""
    dropped = 0
    try:
        for path in cache_files():
            try:
                path.unlink()
                dropped += 1
            except OSError:
                pass
    except OSError as exc:
        _log.warning("[remote] could not enumerate caches: %s", exc)
    if dropped:
        _log.warning("[remote] discarded %d cached patches after a bad launch", dropped)
    return dropped


def _quarantine_path():
    return user_data_dir() / QUARANTINE_NAME


def _strikes():
    """{cache name: [revision, strikes]}; malformed records are ignored."""
    path = _quarantine_path()
    if not path.exists():
        return {}
    try:
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
    except (json.JSONDecodeError, OSError) as exc:
        _log.warning("[remote] unreadable quarantine list: %s", exc)
        return {}
    if not isinstance(data, dict):
        return {}
    return {name: list(record) for name, record in data.items()
            if isinstance(record, list) and len(record) == 2
            and isinstance(record[1], int)}


def _write_strikes(strikes):
    try:
        with open(_quarantine_path(), "w", encoding="utf-8") as handle:
            json.dump(strikes, handle)
    except OSError as exc:
        _log.warning("[remote] could not write quarantine list: %s", exc)


def record_strike():
    """Count a strike against the revision of every cached patch.

    Called before discard_all() when the marker survived a launch. A strike
    against the same revision as last time adds to its count; a different
    revision starts over at one. Only entries that carry a revision count —
    the manifest is cached without one and is not a patch.
    """
    strikes = _strikes()
    try:
        for path in cache_files():
            name = path.name[len(CACHE_PREFIX):-len(CACHE_SUFFIX)]
            rev = revision(name)
            if rev is None:
                continue
            previous = strikes.get(name)
            count = previous[1] + 1 if previous and previous[0] == rev else 1
            strikes[name] = [rev, count]
    except OSError as exc:
        _log.warning("[remote] could not enumerate caches: %s", exc)
    _write_strikes(strikes)
    return strikes


def forget_strikes(survived):
    """Clear the count of each {cache name: revision} a launch survived."""
    strikes = _strikes()
    cleared = [name for name, rev in survived.items()
               if name in strikes and strikes[name][0] == rev]
    if not cleared:
        return
    for name in cleared:
        del strikes[name]
    _write_strikes(strikes)


def is_quarantined(name, rev):
    """True if this exact revision died with STRIKES_TO_QUARANTINE launches."""
    record = _strikes().get(name)
    return (rev is not None and record is not None and record[0] == rev
            and record[1] >= STRIKES_TO_QUARANTINE)


def _marker():
    return user_data_dir() / MARKER_NAME


def crashed_while_patched():
    """True if the marker from the previous launch is still there."""
    return _marker().exists()


def mark_applying():
    """Raise the marker before touching game state with remote content."""
    try:
        _marker().write_text(str(time.time()), encoding="utf-8")
    except OSError as exc:
        # Cannot raise the marker => cannot guarantee recovery => the caller
        # treats this as "do not apply", which is the safe direction.
        _log.warning("[remote] could not write safe-mode marker: %s", exc)
        return False
    return True


def clear_marker():
    """Lower the marker once the app has reached a working UI."""
    try:
        _marker().unlink(missing_ok=True)
    except OSError as exc:
        _log.warning("[remote] could not clear safe-mode marker: %s", exc)
