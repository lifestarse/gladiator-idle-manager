# Build: 2
"""Save-file recovery: candidate fallback (.tmp/.bak) + corrupt quarantine.

Why candidates exist: _write_save_to_disk writes ".tmp", refreshes ".bak",
then atomically publishes via os.replace(tmp, primary). Historic builds
MOVED the primary to ".bak" before that final replace, so a process killed
between the two steps left NO primary on disk — while a complete, newer
save sat in ".tmp" and the previous good one in ".bak". load() used to
treat "no primary" as a fresh install and silently reset the player to
zero. These helpers make load() recover instead of wiping progress.

Candidate order (first candidate that parses AND applies wins):
  1. primary          — the normal case.
  2. primary + .tmp   — a fully-written save whose final os.replace never
                        ran; when the primary is missing this is the NEWEST
                        data on disk. A half-written .tmp fails the JSON
                        parse and falls through harmlessly.
  3. primary + .bak   — the previous rotation's backup.

A candidate that parses but fails to apply (structurally broken save) falls
through to the next one exactly like an unparseable file does.

Plain functions (not a mixin): they need only a path, and keeping them out
of persistencereadmixin keeps that module within the 10 KB file budget.
"""
import json
import logging
import os

_log = logging.getLogger(__name__)

_CANDIDATE_SUFFIXES = ("", ".tmp", ".bak")


def try_read_save(path):
    """Parse one candidate save file.

    Returns the parsed dict, or None when the file is absent, unreadable,
    or not a JSON object (a corrupt-but-valid JSON scalar/list must not
    reach _apply_save_data).
    """
    if not os.path.exists(path):
        return None
    try:
        # encoding='utf-8' is REQUIRED on Windows: the locale default
        # (cp1252) raises UnicodeDecodeError on any save containing
        # non-Latin-1 bytes — e.g. a script-program name in Russian.
        with open(path, "r", encoding="utf-8") as f:
            loaded = json.load(f)
    except (OSError, ValueError) as exc:
        # ValueError covers json.JSONDecodeError and UnicodeDecodeError.
        _log.warning("[ENGINE] unreadable save candidate %s: %s", path, exc)
        return None
    if not isinstance(loaded, dict):
        _log.warning("[ENGINE] save candidate %s is not a JSON object", path)
        return None
    return loaded


def quarantine_primary(save_path):
    """Move an unreadable primary save aside to ".corrupt".

    The file is kept (support/manual recovery) instead of deleted, and the
    move stops the next backup rotation from overwriting a good ".bak"
    with garbage. Returns True when the primary no longer blocks saving
    (moved away, or was already absent); False when the broken file is
    still sitting at save_path and the engine must not overwrite it.
    """
    try:
        if os.path.exists(save_path):
            corrupt_path = save_path + ".corrupt"
            if os.path.exists(corrupt_path):
                os.remove(corrupt_path)
            os.rename(save_path, corrupt_path)
            _log.warning("[ENGINE] Unreadable save moved to %s", corrupt_path)
        return True
    except OSError as exc:
        _log.warning("[ENGINE] Could not quarantine unreadable save: %s", exc)
        return False


def load_with_fallback(save_path, apply, apply_faults):
    """Apply the freshest usable save state for save_path.

    `apply(data)` is tried on each parseable candidate in order; one that
    raises an exception from `apply_faults` is logged and skipped, so a
    primary that parses but cannot be applied falls back to .tmp/.bak
    instead of starting the player over. The caller must make `apply`
    overwrite every saved field, so a failed attempt leaves nothing behind
    once a later candidate applies.

    Returns (applied, is_first_launch, load_failed):
      applied         — True when some candidate was applied.
      is_first_launch — True only when NO candidate file exists at all
                        (brand-new install; drives the language picker).
      load_failed     — True when an unusable primary is still present at
                        save_path (quarantine failed); save() must stay
                        blocked so it can't overwrite the player's file.
    """
    if not any(os.path.exists(save_path + s) for s in _CANDIDATE_SUFFIXES):
        return False, True, False
    for suffix in _CANDIDATE_SUFFIXES:
        data = try_read_save(save_path + suffix)
        if data is None:
            continue
        try:
            apply(data)
        except apply_faults:
            _log.exception(
                "[ENGINE] save candidate '%s' parsed but failed to apply",
                suffix or "primary")
            continue
        if suffix:
            _log.warning(
                "[ENGINE] primary save unusable — recovered from '%s'", suffix)
            # Move the bad primary aside NOW so the next save's rotation
            # can't clobber the good backup we just recovered from.
            quarantine_primary(save_path)
        return True, False, False
    # No candidate is usable → fresh start, but only if the broken primary
    # is safely out of the way.
    return False, False, not quarantine_primary(save_path)
