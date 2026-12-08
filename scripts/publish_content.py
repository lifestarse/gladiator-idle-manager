# Build: 6
"""Build remote content patches from the diff against a released build.

A patch is not "the current file" — it is "what changed since the APK players
are running". So the baseline is a git ref: the tag or commit the release was
cut from. Everything this script emits is validated against THAT baseline with
the same validator the game runs at startup, because a patch the client will
reject is worse than no patch — it occupies the cache slot and fixes nothing.

The default run is a PLAN: it reports everything and writes nothing. Writing
is the explicit flag, because opt-in safety gets forgotten exactly once.
Before writing, the live manifest is fetched and compared: the remote is the
truth about what players already have, and a checkout behind the live site
would mint revisions that overwrite published ones.

Usage:
    python scripts/publish_content.py --since v1.9.44 --packs uk           # plan
    python scripts/publish_content.py --since v1.9.44 --packs uk --publish # write
    python scripts/publish_content.py --since v1.9.44 --lang en --balance --publish
    python scripts/publish_content.py --retire gamedata --publish  # withdraw a patch
    python scripts/publish_content.py --check-live   # is Pages serving docs/content?

--lang patches only the languages bundled in the APK (packs.BUNDLED_LANGS):
clients read lang.* entries for nothing else. Every other language ships as a
whole pack (--packs), and a pack whose content did not change is not re-minted.

A text or balance patch is a diff against the --since build, so by default it
is bounded to exactly that build: min_app and max_app both default to the
APP_VERSION game/version.py had at --since. Without max_app it would keep
overlaying every later APK — including ones that already ship different
values. Widen the range with --min-app / --max-app; withdraw an entry with
--retire, which also records its last revision so the number is never minted
again (a client holding the old revision would take a reused one as cached).

Before anything is written, the resulting manifest goes through the client's
own manifest validator: an entry every client would drop refuses the publish.

A language that is NOT in the APK (not in packs.OFFERED) can still be
published — installed clients read the picker list from the manifest. Give it
a display name, and a font when the bundled pixel font cannot draw its script:

    python scripts/publish_content.py --since v1.9.46 --packs tr \\
        --name "tr=Türkçe" --font tr=scratch/fonts/NotoSans-tr.ttf

The font is copied to docs/content/fonts/ and referenced from the manifest
with its sha256; the client refuses to install the pack without it. Glyph
coverage is enforced here with the same rule as tests/test_font_glyph_coverage:
every pack string must render in the font the players will actually see —
the declared font if any, the bundled pixel font otherwise. To replace a
font later, publish it under a NEW filename (clients treat the name as the
version, mirroring how pack files are versioned).

Output lands in docs/content/, which GitHub Pages already serves (the same
folder convention as scripts-library.json):

    docs/content/manifest.json     the index the game fetches first
    docs/content/en.v3.json        {dotted.path: "text"}  (bundled languages only)
    docs/content/balance.v2.json   {section: {entry_id: {field: value}}}
    docs/content/fonts/*.ttf       fonts for languages the APK cannot draw

Publishing is a git push. Reverting a bad patch is another git push — but note
that clients cache by revision, so a revert must BUMP the revision, never
restore an old one.
"""
import argparse
import ast
import hashlib
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from game.remote_content import BASE_URL, MANIFEST_URL       # noqa: E402
from game.remote_content import _manifest, gamedata, languages  # noqa: E402
from game.remote_content._manifest import SCHEMA, valid_lang_code  # noqa: E402
from game.remote_content.packs import (                      # noqa: E402
    BUNDLED_LANGS, OFFERED, validate_pack)
from game.localization import flatten                        # noqa: E402
from game.version import APP_VERSION, version_tuple          # noqa: E402

OUT_DIR = os.path.join(ROOT, "docs", "content")
MANIFEST_PATH = os.path.join(OUT_DIR, "manifest.json")
LANG_DIR = "data/languages"
FONTS_OUT_SUBDIR = "fonts"
PIXEL_FONT = os.path.join(ROOT, "fonts", "PressStart2P-Regular.ttf")
VERSION_FILE = "game/version.py"
VERSION_NAME = "APP_VERSION"

# Manifest entry names (see game/remote_content/_manifest.py).
LANG_ENTRY_PREFIX = "lang."
PACK_ENTRY_PREFIX = "pack."
GAMEDATA_ENTRY = "gamedata"
# Top-level manifest block clients never read: entry name -> last revision it
# had when --retire withdrew it, so a later publish never reuses the number.
RETIRED_KEY = "retired"


def _git_text(ref, rel_path):
    """A file's text as it was at a git ref. None if it did not exist there."""
    result = subprocess.run(["git", "show", f"{ref}:{rel_path}"],
                            cwd=ROOT, capture_output=True, text=True,
                            encoding="utf-8")
    return result.stdout if result.returncode == 0 else None


def _git_show(ref, rel_path):
    """Read a JSON file as it was at a git ref. None if it did not exist there."""
    text = _git_text(ref, rel_path)
    if text is None:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"{rel_path} at {ref} is not valid JSON: {exc}")


def _version_at(ref):
    """APP_VERSION as game/version.py declared it at ref, or None."""
    source = _git_text(ref, VERSION_FILE)
    if source is None:
        return None
    for node in ast.parse(source).body:
        if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == VERSION_NAME
                for target in node.targets):
            value = ast.literal_eval(node.value)
            return value if isinstance(value, str) else None
    return None


def _version_arg(text):
    """argparse type for --min-app/--max-app: the client must parse it too."""
    if not version_tuple(text):
        raise argparse.ArgumentTypeError(
            f"{text!r} is not a dotted version such as {APP_VERSION} "
            f"(a git tag like v{APP_VERSION} is not; clients would drop the entry)")
    return text


def _patch_bounds(since, min_app, max_app):
    """min_app/max_app for a diff patch: the --since build unless overridden."""
    since_version = _version_at(since)
    bounds = {"min_app": min_app or since_version,
              "max_app": max_app or since_version}
    if None in bounds.values():
        raise SystemExit(f"no {VERSION_NAME} in {VERSION_FILE} at {since} "
                         f"(unknown ref, or a build older than that file) — "
                         f"pass --min-app and --max-app explicitly")
    problem = _manifest.bounds_problem(bounds)
    if problem:
        raise SystemExit(f"patch bounds: {problem}")
    return bounds


def _load(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def _dump(path, payload):
    """Atomic write: a crash mid-write never leaves a half-written file.

    mkstemp rather than a fixed '<path>.tmp' — a fixed name is a race the
    moment two publishes overlap, and the temp file must live on the same
    filesystem as the target for os.replace to stay atomic.
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2,
                      sort_keys=True)
            handle.write("\n")
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


FETCH_TIMEOUT_S = 15


def _fetch(url):
    """Bytes at a live URL, or None with a printed reason (offline happens)."""
    try:
        with urllib.request.urlopen(url, timeout=FETCH_TIMEOUT_S) as response:
            return response.read()
    except (urllib.error.URLError, OSError, http.client.HTTPException) as exc:
        # HTTPException is not an OSError: IncompleteRead (a connection cut
        # mid-body) would otherwise escape as a traceback instead of a verdict.
        print(f"    fetch failed {url}: {exc}")
        return None


def check_remote_sync(local_manifest):
    """Compare the local manifest with what GitHub Pages actually serves.

    The remote is the truth about what players already have. Live AHEAD of
    local means this checkout is stale (someone published elsewhere) and the
    revisions computed here would overwrite published files under new numbers'
    feet — that refuses the publish. Live BEHIND local is the normal window
    between a publish and its push/deploy, and is only reported.
    Returns False when publishing must not proceed.
    """
    body = _fetch(MANIFEST_URL)
    if body is None:
        print("    live manifest unreachable — revision check SKIPPED; "
              "fine offline, verify with --check-live after pushing")
        return True
    try:
        live = json.loads(body)
    except json.JSONDecodeError:
        print("    live manifest is not valid JSON (Pages mid-deploy?) — "
              "revision check skipped, verify with --check-live later")
        return True
    local_entries = local_manifest.get("entries", {})
    live = live if isinstance(live, dict) else {}
    live_entries = live.get("entries", {})
    live_entries = live_entries if isinstance(live_entries, dict) else {}
    stale = []
    for name in set(live_entries) | set(_retired(live)):
        live_rev, local_rev = (_revision_floor(live, name),
                               _revision_floor(local_manifest, name))
        if live_rev > local_rev:
            stale.append(f"{name}: live v{live_rev} > local v{local_rev}")
    if stale:
        print("REFUSED: the live site is AHEAD of this checkout — git pull "
              "before publishing:")
        for line in stale:
            print(f"    {line}")
        return False
    if live_entries != local_entries:
        print("    NOTE live manifest differs from local — unpushed or "
              "undeployed changes are pending")
    return True


def check_live():
    """Verify the live site serves byte-for-byte what docs/content holds.

    'Pushed' is not 'deployed': Pages builds lag, and a log line saying
    published proves nothing. This recomputes the answer from the two ends
    that matter — local bytes and live bytes. Returns (mismatched, total)
    so scripts/release_check.py can fold it into the release gate.
    """
    manifest = _load(MANIFEST_PATH) if os.path.exists(MANIFEST_PATH) else {}
    targets = [os.path.relpath(MANIFEST_PATH, OUT_DIR).replace(os.sep, "/")]
    for entry in manifest.get("entries", {}).values():
        if not isinstance(entry, dict):
            continue
        if isinstance(entry.get("path"), str):
            targets.append(entry["path"])
        font = entry.get("font")
        if isinstance(font, dict) and isinstance(font.get("path"), str):
            targets.append(font["path"])
    mismatched = 0
    for rel in dict.fromkeys(targets):
        local_path = os.path.join(OUT_DIR, rel)
        if not os.path.exists(local_path):
            print(f"MISSING locally: docs/content/{rel} (manifest points at it)")
            mismatched += 1
            continue
        body = _fetch(BASE_URL + rel)
        if body is None:
            mismatched += 1
            continue
        with open(local_path, "rb") as handle:
            local_body = handle.read()
        if hashlib.sha256(body).hexdigest() \
                == hashlib.sha256(local_body).hexdigest():
            print(f"ok       {rel}")
        else:
            print(f"DIFFERS  {rel} — live {len(body)} B, local {len(local_body)} B")
            mismatched += 1
    total = len(dict.fromkeys(targets))
    if mismatched:
        print(f"\n{mismatched} of {total} files are not what Pages serves — "
              f"push not done, deploy lagging, or checkout stale")
    else:
        print(f"\nlive site serves all {total} files byte-for-byte — "
              f"deploy confirmed")
    return mismatched, total


def build_language_patch(lang, since):
    """{dotted_path: text} for every leaf that changed since the baseline."""
    rel = f"{LANG_DIR}/{lang}.json"
    baseline = _git_show(since, rel)
    if baseline is None:
        raise SystemExit(f"{rel} does not exist at {since} — nothing to diff against")
    current = _load(os.path.join(ROOT, rel))

    old, new = flatten(baseline), flatten(current)
    patch = {path: text for path, text in new.items()
             if path in old and old[path] != text}
    added = [p for p in new if p not in old]

    accepted, rejected = languages.validate(patch, baseline)
    return accepted, rejected, added


def build_balance_patch(since):
    """{section: {entry_id: {field: value}}} for whitelisted numeric changes."""
    patch, notes = {}, []
    for section, (fname, top_key, fields) in gamedata.PATCHABLE.items():
        rel = f"data/{fname}"
        baseline = _git_show(since, rel)
        if baseline is None:
            notes.append(f"{rel}: absent at {since}, skipped")
            continue
        current = _load(os.path.join(ROOT, rel))
        old = dict(gamedata._entries_of(baseline.get(top_key)))
        new = dict(gamedata._entries_of(current.get(top_key)))
        for entry_id, entry in new.items():
            if entry_id not in old:
                notes.append(f"{section}.{entry_id}: new entry, cannot be patched in")
                continue
            for field in fields:
                if field in entry and field in old[entry_id] \
                        and entry[field] != old[entry_id][field]:
                    patch.setdefault(section, {}).setdefault(entry_id, {})[field] = entry[field]
    accepted, rejected = gamedata.validate(patch)
    return accepted, rejected, notes


def prepare_pack(lang, revision):
    """build_pack reduced to what a device accepts, or None if it refuses it.

    Returns (pack, rejected_ui, dropped_sections). Both halves come back from
    the device's own validator, so the file on the CDN is byte-for-byte what a
    client installs; what it threw away is reported, not shipped.
    """
    pack = build_pack(lang)
    pack["revision"] = revision
    ui, data = validate_pack(pack, lang)
    if ui is None:
        return None
    rejected_ui = sorted(set(pack["ui"]) - set(ui))
    dropped = sorted(set(pack["data"]) - set(data))
    pack["ui"], pack["data"] = ui, data
    return pack, rejected_ui, dropped


def _pack_content(pack):
    return {key: value for key, value in pack.items() if key != "revision"}


def _same_pack(previous_entry, pack):
    """True when the pack the manifest already serves holds exactly this."""
    path = previous_entry.get("path")
    if not isinstance(path, str):
        return False
    try:
        published = _load(os.path.join(OUT_DIR, path))
    except (OSError, json.JSONDecodeError):
        return False
    return isinstance(published, dict) \
        and _pack_content(published) == _pack_content(pack)


def build_pack(lang):
    """A whole language as one document: {"lang", "revision", "ui", "data"}.

    Packs are not diffs. A player downloading Ukrainian for the first time has
    nothing to diff against, and a language whose UI and game text came from
    different revisions reads as two half-translations. Revision is filled in
    by the caller once it knows the number.
    """
    ui_path = os.path.join(ROOT, LANG_DIR, f"{lang}.json")
    data_path = os.path.join(ROOT, LANG_DIR, f"data_{lang}.json")
    if not os.path.exists(ui_path):
        raise SystemExit(f"{ui_path} not found — cannot build a pack for {lang}")
    ui = flatten(_load(ui_path))
    data = _load(data_path) if os.path.exists(data_path) else {}
    if not data:
        print(f"    NOTE {lang}: no data_{lang}.json — game text stays English")
    return {"lang": lang, "ui": ui, "data": data}


def _retired(manifest):
    """{entry name: last revision} of entries --retire withdrew."""
    block = manifest.get(RETIRED_KEY)
    if not isinstance(block, dict):
        return {}
    return {name: rev for name, rev in block.items()
            if isinstance(rev, int) and not isinstance(rev, bool)}


def _revision_floor(manifest, name):
    """The highest revision ever published under name, live or retired."""
    entries = manifest.get("entries")
    entry = entries.get(name) if isinstance(entries, dict) else None
    current = entry.get("revision", 0) if isinstance(entry, dict) else 0
    current = current if isinstance(current, int) else 0
    return max(current, _retired(manifest).get(name, 0))


def _next_revision(manifest, name):
    return _revision_floor(manifest, name) + 1


def _is_patch_entry(name):
    """lang.*/gamedata: diffs against one build, unlike self-contained packs."""
    return name == GAMEDATA_ENTRY or name.startswith(LANG_ENTRY_PREFIX)


def manifest_problems(manifest):
    """Why clients would lose entries of this manifest, one line each.

    The client's own validator decides (game.remote_content._manifest), minus
    the build gate: an entry bounded to an older build is legitimate, one no
    build can apply is not. On top of it the one rule that validator cannot
    see: sync() reads lang.* only for the languages bundled in the APK.
    Shared with scripts/release_check.py so both gates read the same rules.
    """
    if not isinstance(manifest, dict) or manifest.get("schema") != SCHEMA:
        schema = manifest.get("schema") if isinstance(manifest, dict) else None
        return [f"schema is {schema!r}, clients read only {SCHEMA} — they "
                f"would ignore the whole manifest"]
    entries = manifest.get("entries")
    if not isinstance(entries, dict) or len(entries) > _manifest.MAX_ENTRIES:
        return [f"'entries' must be an object of at most "
                f"{_manifest.MAX_ENTRIES} entries — clients would ignore the "
                f"whole manifest"]
    usable = _manifest.well_formed(manifest)
    problems = []
    for name, entry in entries.items():
        if name not in usable:
            reason = (_manifest.bounds_problem(entry)
                      if isinstance(entry, dict) else None)
            problems.append(f"{name}: clients drop it — "
                            f"{reason or 'malformed path, revision, language code or font block'}")
        elif name.startswith(LANG_ENTRY_PREFIX) \
                and name[len(LANG_ENTRY_PREFIX):] not in BUNDLED_LANGS:
            problems.append(f"{name}: clients read text patches only for "
                            f"{', '.join(BUNDLED_LANGS)} — publish "
                            f"{name[len(LANG_ENTRY_PREFIX):]} as a pack")
    return problems


def _parse_pairs(values, flag):
    """['tr=Türkçe', ...] -> {'tr': 'Türkçe'}; malformed input aborts loudly."""
    pairs = {}
    for value in values or []:
        code, sep, rest = value.partition("=")
        if not sep or not code.strip() or not rest.strip():
            raise SystemExit(f"{flag} expects lang=value, got {value!r}")
        pairs[code.strip()] = rest.strip()
    return pairs


def _font_cmap(path):
    """Codepoints a font can draw, or None when fontTools is unavailable."""
    try:
        from fontTools.ttLib import TTFont
    except ImportError:
        return None
    return set(TTFont(path).getBestCmap())


def _pack_strings(pack):
    """Every player-visible string a pack carries, UI and data alike."""
    strings = [text for text in pack["ui"].values() if isinstance(text, str)]
    strings.extend(text for text in flatten(pack["data"]).values()
                   if isinstance(text, str))
    return strings


def check_glyph_coverage(pack, lang, font_path, allow_unverified=False):
    """The publisher-side twin of tests/test_font_glyph_coverage.

    That test only sees languages checked into data/languages/, so a
    manifest-only language would bypass it entirely — this is where its
    strings meet the font players will actually render them with. Returns
    True when publishable.

    Without fontTools nothing can be verified, and an unverified pack is
    refused: a language that renders as tofu is worse than English. Only an
    explicit --skip-glyph-check (allow_unverified) lets it through.
    """
    cmap = _font_cmap(font_path)
    if cmap is None:
        if allow_unverified:
            print(f"    WARNING {lang}: fontTools not installed — glyph "
                  f"coverage NOT verified against "
                  f"{os.path.basename(font_path)} (--skip-glyph-check)")
            return True
        print(f"{lang}: PACK REFUSED — fontTools is not installed, so glyph "
              f"coverage cannot be verified. pip install -r "
              f"requirements-dev.txt, or pass --skip-glyph-check.")
        return False
    uncovered = set()
    for text in _pack_strings(pack):
        uncovered.update(ch for ch in text
                         if not ch.isspace() and ord(ch) not in cmap)
    if uncovered:
        sample = "".join(sorted(uncovered))[:20]
        print(f"{lang}: PACK REFUSED — {len(uncovered)} chars missing from "
              f"{os.path.basename(font_path)} (e.g. {sample!r}). "
              f"Publish with --font {lang}=<ttf that covers them>.")
        return False
    return True


def publish_font(lang, source_path, dry_run):
    """Copy a font into docs/content/fonts/ and build its manifest block."""
    if not os.path.exists(source_path):
        raise SystemExit(f"--font {lang}: {source_path} not found")
    with open(source_path, "rb") as handle:
        body = handle.read()
    filename = os.path.basename(source_path)
    target = os.path.join(OUT_DIR, FONTS_OUT_SUBDIR, filename)
    if os.path.exists(target):
        with open(target, "rb") as handle:
            if handle.read() != body:
                # Clients key the font by filename, so silently replacing the
                # bytes under the same name would strand every install that
                # already recorded the old sha256.
                raise SystemExit(
                    f"--font {lang}: docs/content/fonts/{filename} already "
                    f"exists with different content — publish under a new "
                    f"filename instead")
    if not dry_run:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copyfile(source_path, target)
        print(f"wrote docs/content/{FONTS_OUT_SUBDIR}/{filename}")
    return {"path": f"{FONTS_OUT_SUBDIR}/{filename}",
            "sha256": hashlib.sha256(body).hexdigest(),
            "bytes": len(body)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since",
                        help="git ref of the build players are running (tag or commit)")
    parser.add_argument("--lang", default="",
                        help="comma-separated languages bundled in the APK to "
                             "patch, e.g. en (others ship as --packs)")
    parser.add_argument("--balance", action="store_true",
                        help="also emit a balance patch from the data files")
    parser.add_argument("--packs", default="",
                        help="comma-separated languages to publish as full "
                             "downloadable packs, or 'all' for every "
                             "non-bundled language")
    parser.add_argument("--min-app", type=_version_arg,
                        help="oldest build an entry may apply to (default: the "
                             "--since build for --lang/--balance, this "
                             "checkout's version for --packs)")
    parser.add_argument("--max-app", type=_version_arg,
                        help="newest build a --lang/--balance patch may apply "
                             "to (default: the --since build)")
    parser.add_argument("--retire", action="append", metavar="ENTRY",
                        help="withdraw a manifest entry, e.g. --retire gamedata; "
                             "its revision number is never reused")
    parser.add_argument("--skip-glyph-check", action="store_true",
                        help="publish packs even when fontTools is missing "
                             "and glyph coverage cannot be verified")
    parser.add_argument("--name", action="append", metavar="LANG=DISPLAY",
                        help="picker display name for a language the APK does "
                             "not list, e.g. --name \"tr=Türkçe\"; sticks to "
                             "the manifest entry across republishes")
    parser.add_argument("--font", action="append", metavar="LANG=TTF_PATH",
                        help="font the language needs because the bundled "
                             "fonts cannot draw its script; copied into "
                             "docs/content/fonts/ and pinned by sha256")
    parser.add_argument("--publish", action="store_true",
                        help="actually write docs/content; without it the run "
                             "is a plan that reports everything and writes "
                             "nothing")
    parser.add_argument("--check-live", action="store_true",
                        help="verify the live Pages site serves docs/content "
                             "byte-for-byte, then exit")
    args = parser.parse_args()
    if args.check_live:
        mismatched, _total = check_live()
        sys.exit(1 if mismatched else 0)
    publishes = bool(args.lang or args.balance or args.packs)
    if not publishes and not args.retire:
        parser.error("nothing to do: give --lang, --packs, --balance or --retire")
    if publishes and not args.since:
        parser.error("--since is required (git ref of the released build)")
    names = _parse_pairs(args.name, "--name")
    fonts = _parse_pairs(args.font, "--font")
    lang_codes = [code.strip() for code in args.lang.split(",") if code.strip()]
    pack_codes = [code.strip() for code in args.packs.split(",")
                  if code.strip() and args.packs.strip() != "all"]
    for code in lang_codes + pack_codes + list(names) + list(fonts):
        if not valid_lang_code(code):
            raise SystemExit(f"{code!r} is not a language code clients accept "
                             f"(lowercase letters, digits, '-', '_')")
    for code in lang_codes:
        if code not in BUNDLED_LANGS:
            raise SystemExit(f"--lang {code}: clients read text patches only "
                             f"for {', '.join(BUNDLED_LANGS)} — publish it as "
                             f"a whole pack: --packs {code}")
    patch_bounds = (_patch_bounds(args.since, args.min_app, args.max_app)
                    if lang_codes or args.balance else None)
    pack_min_app = args.min_app or APP_VERSION

    manifest = _load(MANIFEST_PATH) if os.path.exists(MANIFEST_PATH) else {}
    # Default-on, before any revision is minted: minting revisions from a
    # stale checkout is the one mistake this script cannot undo.
    in_sync = check_remote_sync(manifest)
    if not in_sync and args.publish:
        sys.exit(1)
    entries = dict(manifest.get("entries", {}))
    writes = []
    minted = set()

    for lang in lang_codes:
        accepted, rejected, added = build_language_patch(lang, args.since)
        print(f"{lang}: {len(accepted)} changed strings, "
              f"{len(rejected)} rejected, {len(added)} new keys skipped")
        for path, reason in list(rejected.items())[:5]:
            print(f"    REJECTED {path}: {reason}")
        if added:
            print(f"    NOTE new keys can only ship in an APK: {added[:5]}")
        if not accepted:
            continue
        name = LANG_ENTRY_PREFIX + lang
        revision = _next_revision(manifest, name)
        filename = f"{lang}.v{revision}.json"
        writes.append((os.path.join(OUT_DIR, filename), accepted))
        entries[name] = {"path": filename, "revision": revision, **patch_bounds}
        minted.add(name)

    if args.packs:
        if args.packs.strip() == "all":
            codes = [code for _name, code in OFFERED if code not in BUNDLED_LANGS]
        else:
            codes = pack_codes
        offered_codes = {code for _n, code in OFFERED}
        for lang in codes:
            if lang in BUNDLED_LANGS:
                print(f"{lang}: bundled in the APK — packs are for the others")
                continue
            name = PACK_ENTRY_PREFIX + lang
            previous = manifest.get("entries", {}).get(name)
            previous = previous if isinstance(previous, dict) else {}
            revision = _next_revision(manifest, name)
            # Same validator the device runs, so a pack that would be refused
            # on the phone is refused here instead.
            prepared = prepare_pack(lang, revision)
            if prepared is None:
                print(f"{lang}: PACK REJECTED by the device validator — not published")
                continue
            pack, rejected_ui, dropped = prepared
            if rejected_ui:
                print(f"    WARNING {lang}: {len(rejected_ui)} UI strings fail "
                      f"the device validator and are left out — players read "
                      f"them in English: {', '.join(rejected_ui[:5])}")
            if dropped:
                print(f"    NOTE {lang}: data sections no code reads, "
                      f"stripped from the pack: {', '.join(dropped)}")
            # A new revision makes every player with this language download
            # it again, so content that did not change is not re-minted.
            renamed = lang in names and names[lang] != previous.get("name")
            if lang not in fonts and not renamed and _same_pack(previous, pack):
                print(f"{lang}: unchanged since v{previous.get('revision')} "
                      f"— not re-minted")
                continue

            # The font players will actually render with: the newly declared
            # one, else the already-published one, else the bundled pixel font
            # (same rule as the repo test gate). Checked BEFORE anything is
            # copied so a refused pack leaves no orphan files behind.
            if lang in fonts:
                render_font = fonts[lang]
            elif "font" in previous:
                render_font = os.path.join(OUT_DIR, previous["font"]["path"])
            else:
                render_font = PIXEL_FONT
            if not os.path.exists(render_font):
                print(f"{lang}: PACK REFUSED — render font {render_font} not found")
                continue
            if not check_glyph_coverage(pack, lang, render_font,
                                        allow_unverified=args.skip_glyph_check):
                continue

            # name/font stick to the entry across republishes; new flags win.
            entry = {"path": f"packs/{lang}.v{revision}.json",
                     "revision": revision, "min_app": pack_min_app}
            if lang in fonts:
                entry["font"] = publish_font(lang, fonts[lang],
                                             dry_run=not args.publish)
            elif "font" in previous:
                entry["font"] = previous["font"]
            if lang in names:
                entry["name"] = names[lang]
            elif "name" in previous:
                entry["name"] = previous["name"]
            if lang not in offered_codes and "name" not in entry:
                print(f"    NOTE {lang}: not in the APK's list and no --name "
                      f"given — the picker will show the bare code")

            print(f"{lang}: pack v{revision}, {len(pack['ui'])} strings, "
                  f"{len(pack['data'])} data sections"
                  + (f", font {os.path.basename(entry['font']['path'])}"
                     if "font" in entry else ""))
            writes.append((os.path.join(OUT_DIR, entry["path"]), pack))
            entries[name] = entry
            minted.add(name)

    if args.balance:
        accepted, rejected, notes = build_balance_patch(args.since)
        total = sum(len(f) for e in accepted.values() for f in e.values())
        print(f"balance: {total} field changes, {len(rejected)} rejected")
        for key, reason in list(rejected.items())[:5]:
            print(f"    REJECTED {key}: {reason}")
        for note in notes[:5]:
            print(f"    NOTE {note}")
        if accepted:
            revision = _next_revision(manifest, GAMEDATA_ENTRY)
            filename = f"balance.v{revision}.json"
            writes.append((os.path.join(OUT_DIR, filename), accepted))
            entries[GAMEDATA_ENTRY] = {"path": filename, "revision": revision,
                                       **patch_bounds}
            minted.add(GAMEDATA_ENTRY)

    retired = _retired(manifest)
    for name in args.retire or []:
        if name in minted:
            raise SystemExit(f"--retire {name}: this run also publishes it")
        if name not in entries:
            raise SystemExit(f"--retire {name}: no such entry in the manifest")
        retired[name] = _revision_floor(manifest, name)
        del entries[name]
        print(f"{name}: retired at v{retired[name]} — clients stop applying "
              f"it once they fetch the new manifest")

    if not writes and not args.retire:
        print("nothing to publish")
        return

    for name, entry in sorted(entries.items()):
        if _is_patch_entry(name) and isinstance(entry, dict) \
                and "max_app" not in entry:
            print(f"    WARNING {name}: no max_app — it overlays every future "
                  f"build, even one whose APK ships different values; "
                  f"--retire {name} or republish it")
    new_manifest = {"schema": SCHEMA, "entries": entries}
    if retired:
        new_manifest[RETIRED_KEY] = retired
    problems = manifest_problems(new_manifest)
    for line in problems:
        print(f"REFUSED {line}")
    if problems:
        sys.exit(1)

    if not args.publish:
        for path, _payload in writes:
            print(f"would write {os.path.relpath(path, ROOT)}")
        print(f"would update {os.path.relpath(MANIFEST_PATH, ROOT)}")
        print("\nplan only — re-run with --publish to write")
        return

    for path, payload in writes:
        _dump(path, payload)
        print(f"wrote {os.path.relpath(path, ROOT)}")
    _dump(MANIFEST_PATH, new_manifest)
    print(f"wrote {os.path.relpath(MANIFEST_PATH, ROOT)}")
    print("\nPublish with: git add docs/content && git commit && git push")
    print("Then confirm the deploy actually served it:\n"
          "    python scripts/publish_content.py --check-live")


if __name__ == "__main__":
    main()
