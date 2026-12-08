# Build: 7
"""Remote content overlay — ship text and balance fixes without a Play release.

WHAT THIS IS NOT: a code updater. Nothing here downloads or executes Python.
Google Play forbids an app updating itself outside Play's own mechanism, and
the game's content is data-driven anyway, so patching JSON covers the cases
worth covering. Code changes ship through Play.

Two guarantees shape the whole design:

1. **Bundled content is always present and always valid.** A patch is an
   overlay on top of it, never a replacement. Every failure mode — offline,
   host down, malformed JSON, hostile JSON, a build too old for the patch —
   lands on the bundled file, which is exactly what ships in the APK today.

2. **A patch fetched now applies on the NEXT launch.** Startup reads only the
   local cache, so there is no network in the critical path, no difference
   between offline and online behaviour, and no screen being rebuilt underneath
   the player mid-session.

Guarantee 2 is what makes a bad patch survivable. See _cache.py for the
safe-mode marker: if a launch dies while patched, the next one throws the cache
away, counts a strike against the revisions it held and comes up bundled. A
revision that kills two patched launches in a row is quarantined. A fatal patch
costs two launches instead of bricking every install until a Play release
clears review.

Which patches apply is decided ONCE per process, at the first content load:
the cache is checked against the cached manifest (min_app/max_app and
withdrawing an entry must still work after an APK update has moved the build),
stale files are dropped, and the survivors are held in memory. A later
load_all() in the same session (a language switch) re-applies that same
snapshot and never re-reads the cache or the manifest, which the background
sync may be rewriting at that very moment.

Patching is opt-in per process. Only the app arms it (arm_patching()), so tests
and the headless tools that import game.localization never apply a cached patch
and never raise the safe-mode marker in the developer's home directory.

Wiring:
    game/localization.py       calls patch_language() as each file loads
    game/data_loader/_core.py  calls patch_gamedata() before the tier indexes
    game/app/_core.py          calls arm_patching() before loading content,
                               confirm_healthy() once the UI is up and on
                               a clean exit,
                               and sync_async() to warm the cache for next time
"""
from __future__ import annotations

import logging
import threading

from . import _cache, _http, _manifest, _net, gamedata, languages, packs

_log = logging.getLogger(__name__)

# Single kill-switch, mirroring the ADS_ENABLED pattern: flip to False and the
# game behaves exactly as it did before this package existed.
REMOTE_CONTENT_ENABLED = True

# Same GitHub Pages site that already serves scripts-library.json and the
# privacy policy. Free CDN, no infrastructure, and publishing is a git push.
BASE_URL = "https://lifestarse.github.io/gladiator-idle-manager/content/"
MANIFEST_URL = BASE_URL + "manifest.json"

MANIFEST_CACHE = "manifest"
MANIFEST_TTL_S = 6 * 3600
MANIFEST_MAX_BYTES = 64 * 1024
# One language file is ~17 KB gzipped; a balance patch is far smaller. 1 MB is
# an order of magnitude of headroom and still a hard ceiling.
PATCH_MAX_BYTES = 1024 * 1024

GAMEDATA_SLOT = "gamedata"   # both its cache name and its manifest entry name

_enabled = None
_armed = False
# {cache name: (revision, payload)} chosen at startup by _take_snapshot().
_session_patches = {}
_lock = threading.Lock()


def arm_patching():
    """Let this process apply cached patches. Called by the app, nobody else.

    Importing game.localization loads languages straight away, and tests and
    scripts/* import it without being the game. Unarmed, they never read a
    cached patch and never write the safe-mode marker — a marker raised by a
    process that never calls confirm_healthy() would make the next real launch
    believe it crashed and throw the player's cache away.
    """
    global _armed
    _armed = True


def _patching_allowed():
    """Decide once per process whether cached patches may be applied.

    Returns False — and leaves no trace on disk — when the process is not the
    armed app, or when there is nothing applicable cached, which is the case
    on every fresh install. The marker dance only starts once there is
    actually a patch to apply.
    """
    global _enabled, _session_patches
    if not _armed:
        return False
    if _enabled is not None:
        return _enabled
    with _lock:
        if _enabled is not None:
            return _enabled
        _enabled = False
        _session_patches = {}
        if not REMOTE_CONTENT_ENABLED:
            return _enabled
        try:
            if _cache.crashed_while_patched():
                # Count the strike before discarding: once the files are gone,
                # so is the record of which revisions were applied.
                _cache.record_strike()
                _cache.discard_all()
                _cache.clear_marker()
                _log.warning("[remote] previous launch died while patched — "
                             "running on bundled content")
                return _enabled
            snapshot = _take_snapshot()
            if not snapshot:
                return _enabled
            # Cannot raise the marker => cannot guarantee recovery => do not
            # apply. Failing closed is the whole point of the marker.
            _enabled = _cache.mark_applying()
            if _enabled:
                _session_patches = snapshot
        except Exception as exc:  # noqa: BLE001 - never break startup
            _log.warning("[remote] disabled after error during startup check: %s", exc)
            _enabled = False
    return _enabled


def _lang_slot(lang):
    """(cache name, manifest entry name) of the patch for a bundled language."""
    return f"lang_{lang}", f"lang.{lang}"


def _patch_slots():
    """(cache name, manifest entry name) of every patch sync() may cache."""
    return [(GAMEDATA_SLOT, GAMEDATA_SLOT)] + [
        _lang_slot(lang) for lang in packs.BUNDLED_LANGS]


def _take_snapshot():
    """{cache name: (revision, payload)} of the patches this launch applies.

    Runs once, at startup, before the background sync can touch the cache.
    A cached patch outlives the manifest it was fetched under. The manifest is
    where min_app/max_app and withdrawal live, so the revision on disk must be
    exactly the one the cached manifest still publishes for THIS build. An APK
    update past max_app, an entry dropped from the manifest or a newer
    revision not fetched yet all land on the bundled data, and the stale file
    is dropped. Doing this only here is what keeps a mid-session load_all()
    from dropping (or picking up) a patch while sync() rewrites the cache.
    """
    entries = _cached_manifest_entries()
    snapshot = {}
    for cache_name, entry_name in _patch_slots():
        patch = _cache.read(cache_name)
        if not patch:
            continue
        entry = entries.get(entry_name)
        if entry is None or _cache.revision(cache_name) != entry["revision"]:
            _log.info("[remote] cached %s no longer matches the manifest — dropped",
                      cache_name)
            _cache.discard(cache_name)
            continue
        snapshot[cache_name] = (entry["revision"], patch)
    return snapshot


def _session_patch(cache_name):
    """The payload this process applies for one slot, or None."""
    held = _session_patches.get(cache_name)
    return held[1] if held else None


def patch_language(lang_code, lang_data):
    """Overlay the cached patch for one language. Returns keys applied."""
    if not _patching_allowed():
        return 0
    try:
        patch = _session_patch(_lang_slot(lang_code)[0])
        if not patch:
            return 0
        applied = languages.apply_patch(lang_data, patch)
        if applied:
            _log.info("[remote] %s: %d UI strings from cached patch", lang_code, applied)
        return applied
    except Exception as exc:  # noqa: BLE001 - a patch must never break loading
        _log.warning("[remote] language patch for %s failed: %s", lang_code, exc)
        return 0


def patch_gamedata(loader):
    """Overlay the cached balance patch. Returns field writes applied."""
    if not _patching_allowed():
        return 0
    try:
        patch = _session_patch(GAMEDATA_SLOT)
        if not patch:
            return 0
        applied = gamedata.apply_patch(loader, patch)
        if applied:
            _log.info("[remote] balance: %d fields from cached patch", applied)
        return applied
    except Exception as exc:  # noqa: BLE001 - a patch must never break loading
        _log.warning("[remote] balance patch failed: %s", exc)
        return 0


def confirm_healthy():
    """This launch survived its patches: lower the marker, forget the strikes.

    Called once the UI has been up for a while, and on a clean exit (App.on_stop)
    — a player closing the game in its first seconds is not a crash, and a
    marker left behind would count a strike against a healthy patch.
    """
    try:
        if _enabled:
            _cache.clear_marker()
            _cache.forget_strikes(
                {name: rev for name, (rev, _payload) in _session_patches.items()})
    except Exception as exc:  # noqa: BLE001
        _log.warning("[remote] could not clear safe-mode marker: %s", exc)


# ------------------------------------------------------------- language packs

# Status values the picker renders. Kept as constants so the UI and the tests
# agree on the vocabulary.
BUNDLED = "bundled"              # ships in the APK, always usable
INSTALLED = "installed"          # downloaded and current
UPDATE_AVAILABLE = "update"      # downloaded, but a newer revision exists
NOT_INSTALLED = "not_installed"  # available to download
UNAVAILABLE = "unavailable"      # no pack published for this language


def _cached_manifest_entries():
    manifest = _cache.read(MANIFEST_CACHE)
    return _manifest.validate(manifest) if manifest else {}


def pack_status(lang, entries=None):
    """One of the status constants above, for the picker to render."""
    if lang in packs.BUNDLED_LANGS:
        return BUNDLED
    if entries is None:
        entries = _cached_manifest_entries()
    entry = entries.get(f"pack.{lang}")
    if packs.is_installed(lang):
        if entry and packs.installed_revision(lang) is not None \
                and entry["revision"] > packs.installed_revision(lang):
            return UPDATE_AVAILABLE
        return INSTALLED
    return NOT_INSTALLED if entry else UNAVAILABLE


def offered_languages():
    """[(display_name, code)] the picker should show, in display order.

    The APK's built-in list first, then any language the cached manifest
    publishes beyond it (a ``pack.*`` entry carrying a display ``name``) —
    which is how a brand-new language reaches installed clients without a
    Play release. Languages already installed on disk are included even when
    the manifest cache is gone (safe-mode wipe, offline first open), so the
    player can always see and re-select the language they are running.

    Codes come from _manifest.validate, which rejects anything that could
    steer a path — they end up as filenames in the packs directory.
    """
    offered = list(packs.OFFERED)
    known = {code for _name, code in offered}
    extras = {}
    for entry_name, entry in _cached_manifest_entries().items():
        if not entry_name.startswith("pack."):
            continue
        code = entry_name[len("pack."):]
        if code not in known:
            extras[code] = entry.get("name", code)
    for code in packs.installed_codes_on_disk():
        if code not in known:
            extras.setdefault(code, code)
    offered.extend((extras[code], code) for code in sorted(extras))
    return offered


def pack_statuses():
    """{lang: status} for every offered language, computed from one manifest read."""
    entries = _cached_manifest_entries()
    return {code: pack_status(code, entries) for _name, code in offered_languages()}


def refresh_manifest(force=False):
    """Fetch the index so pack_status() reflects the server. Blocking.

    Returns True if a manifest is available afterwards (fresh or cached).
    """
    if not REMOTE_CONTENT_ENABLED:
        return False
    if not force:
        cached = _cache.read(MANIFEST_CACHE, ttl_s=MANIFEST_TTL_S)
        if cached is not None:
            return True
    if not _net.is_online():
        _log.info("[remote] offline — keeping whatever manifest is cached")
        return _cache.read(MANIFEST_CACHE) is not None
    manifest = _http.fetch_json(MANIFEST_URL, max_bytes=MANIFEST_MAX_BYTES)
    if manifest is None:
        return _cache.read(MANIFEST_CACHE) is not None
    # Validate before caching, not just before reading — the same rule the
    # balance branch of sync() follows. One malformed publish (or a schema bump
    # this build cannot read) makes validate() return nothing for every client
    # at once, and overwriting the cache with it would empty the picker and
    # stop pack updates until the next good publish reaches each device.
    if not _manifest.validate(manifest):
        _log.warning("[remote] fetched manifest has no usable entries — "
                     "keeping the cached one")
        return _cache.read(MANIFEST_CACHE) is not None
    _cache.write(MANIFEST_CACHE, manifest)
    return True


def download_pack(lang, on_progress=None):
    """Fetch and install one language pack. Blocking — call off the UI thread.

    Applies immediately: the caller (the picker) is at a point where the UI is
    about to be rebuilt anyway, so there is nothing to mutate underneath.
    """
    if not REMOTE_CONTENT_ENABLED or lang in packs.BUNDLED_LANGS:
        return False
    refresh_manifest()
    entry = _cached_manifest_entries().get(f"pack.{lang}")
    if not entry:
        if on_progress:
            on_progress("unavailable", None)
        return False
    return packs.download(lang, BASE_URL, entry, on_progress=on_progress)


def _wanted(cache_name, entry, force):
    """Whether sync() should fetch the patch behind a manifest entry now."""
    if not entry:
        return False
    if _cache.is_quarantined(cache_name, entry["revision"]):
        _log.warning("[remote] %s revision %s killed patched launches — not "
                     "fetching it again", cache_name, entry["revision"])
        return False
    return force or _cache.revision(cache_name) != entry["revision"]


def sync(force=False):
    """Fetch whatever is stale. Blocking — call from a worker thread.

    Writes to the cache only; nothing here touches live game state. Returns the
    list of entry names that were refreshed.
    """
    if not REMOTE_CONTENT_ENABLED:
        return []
    if not _net.is_online():
        _log.info("[remote] no network — update check skipped")
        return []
    if not refresh_manifest(force=force):
        return []
    entries = _cached_manifest_entries()
    refreshed = []

    # Bundled languages can only be patched — there is no pack to replace them.
    # Everything else is a pack, replaced wholesale when its revision moves;
    # one mechanism per language, so there is never a question of which
    # revision a patch sits on top of.
    for lang in packs.BUNDLED_LANGS:
        cache_name, entry_name = _lang_slot(lang)
        entry = entries.get(entry_name)
        if not _wanted(cache_name, entry, force):
            continue
        payload = _http.fetch_json(BASE_URL + entry["path"], max_bytes=PATCH_MAX_BYTES)
        if isinstance(payload, dict):
            _cache.write(cache_name, payload, revision=entry["revision"])
            refreshed.append(entry_name)

    # Only languages the player already downloaded. Pulling packs nobody
    # selected would spend their data on text they will never read. The
    # directory scan (not OFFERED) is what keeps manifest-only languages
    # updatable — they are installed without ever being in the APK's list.
    for lang in sorted(packs.installed_codes_on_disk() - set(packs.BUNDLED_LANGS)):
        entry = entries.get(f"pack.{lang}")
        if not entry:
            continue
        current = packs.installed_revision(lang)
        if force or current is None or current < entry["revision"]:
            if packs.download(lang, BASE_URL, entry):
                refreshed.append(f"pack.{lang}")
            continue
        # The pack is current, but its font may have changed upstream or
        # rotted on disk; ensure_font is a quiet no-op when all is well.
        packs.ensure_font(lang, BASE_URL, entry)

    entry = entries.get(GAMEDATA_SLOT)
    if _wanted(GAMEDATA_SLOT, entry, force):
        payload = _http.fetch_json(BASE_URL + entry["path"], max_bytes=PATCH_MAX_BYTES)
        if isinstance(payload, dict):
            # Validate before caching, not just before applying: a patch that
            # cannot survive validation never occupies the cache slot.
            accepted, _rejected = gamedata.validate(payload)
            if accepted:
                _cache.write(GAMEDATA_SLOT, payload, revision=entry["revision"])
                refreshed.append(GAMEDATA_SLOT)
            else:
                # Nothing usable at this revision — a broken publish, or an
                # empty one that withdraws the previous patch. The older cached
                # revision no longer matches the manifest and would not apply
                # anyway; dropping it keeps the slot honest.
                _cache.discard(GAMEDATA_SLOT)
                _log.warning("[remote] balance patch has no usable fields — "
                             "nothing cached")

    if refreshed:
        _log.info("[remote] updated %s — applies on next launch", ", ".join(refreshed))
    return refreshed


def sync_async():
    """Warm the cache on a daemon thread. Never blocks startup."""
    if not REMOTE_CONTENT_ENABLED:
        return None
    thread = threading.Thread(target=_sync_quietly,
                              name="remote-content-sync", daemon=True)
    thread.start()
    return thread


def _sync_quietly():
    try:
        sync()
    except Exception as exc:  # noqa: BLE001 - a worker thread must not crash the app
        _log.warning("[remote] background sync failed: %s", exc)
