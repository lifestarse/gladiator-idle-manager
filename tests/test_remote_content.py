# Build: 8
"""Tests for the remote content overlay.

The overlay's entire value depends on one property: a bad patch must be
rejected rather than applied. A patch reaches every player at once and cannot
be recalled without a Play release, so these tests are the safety mechanism,
not documentation of it.

Every test that touches the cache redirects Path.home() at a tmp_path — the
real home holds the player's save.
"""
import json

import pytest

from game.remote_content import _cache, _manifest, gamedata, languages


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """Point Path.home() at a scratch dir, reset the module memo and act as
    the app (which arms patching) unless a test says otherwise."""
    import pathlib
    import game.remote_content as rc
    monkeypatch.setattr(pathlib.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.setattr(rc, "_enabled", None)
    monkeypatch.setattr(rc, "_session_patches", {})
    monkeypatch.setattr(rc, "_armed", True)
    yield tmp_path
    monkeypatch.setattr(rc, "_enabled", None)


def _publish(entries):
    """Cache a manifest publishing these entries, as sync() would have."""
    import game.remote_content as rc
    _cache.write(rc.MANIFEST_CACHE, {"schema": _manifest.SCHEMA, "entries": entries})


BUNDLED = {
    "greeting": "Привіт, {name}!",
    "plain": "Кузня",
    "marked": "[b][color=ffd040]Покращення +{lvl}[/color][/b]: бонус",
    "enchant_names": {"burn": "Опік", "drain": "Витягування"},
    "help_sections": [["АРЕНА", "Бійці б'ються з хвилями ворогів."]],
}


# ---------------------------------------------------------------- languages

def test_accepts_a_well_formed_patch():
    accepted, rejected = languages.validate({"plain": "Кузня майстра"}, BUNDLED)
    assert accepted == {"plain": "Кузня майстра"}
    assert not rejected


def test_rejects_a_key_that_is_not_bundled():
    """A patch may only overwrite. Adding keys is how a patch and a build drift."""
    accepted, rejected = languages.validate({"brand_new_key": "текст"}, BUNDLED)
    assert not accepted
    assert "not a key of the bundled" in rejected["brand_new_key"]


def test_rejects_a_dropped_placeholder():
    """A missing {name} is a KeyError in whichever screen formats the string."""
    accepted, rejected = languages.validate({"greeting": "Привіт!"}, BUNDLED)
    assert not accepted
    assert "placeholders" in rejected["greeting"]


def test_rejects_a_renamed_placeholder():
    accepted, rejected = languages.validate({"greeting": "Привіт, {nombre}!"}, BUNDLED)
    assert not accepted


def test_rejects_broken_bbcode():
    """Kivy renders a malformed tag literally — visible garbage on the card."""
    accepted, rejected = languages.validate(
        {"marked": "[b]Покращення +{lvl}: бонус"}, BUNDLED)
    assert not accepted
    assert "BBCode" in rejected["marked"]


def test_rejects_non_strings_and_empties():
    accepted, rejected = languages.validate(
        {"plain": 42, "greeting": "   "}, BUNDLED)
    assert not accepted
    assert set(rejected) == {"plain", "greeting"}


def test_rejects_absurdly_long_values():
    accepted, rejected = languages.validate({"plain": "х" * 500}, BUNDLED)
    assert not accepted
    assert "exceeds" in rejected["plain"]
    # A short label may still grow to the floor: "OK" -> "Гаразд" is fine.
    accepted, _ = languages.validate({"plain": "Кузня майстра клинків"}, BUNDLED)
    assert accepted


def test_rejects_an_oversized_patch_wholesale():
    huge = {f"key{i}": "x" for i in range(languages.MAX_ENTRIES + 1)}
    accepted, rejected = languages.validate(huge, BUNDLED)
    assert not accepted
    assert "<patch>" in rejected


def test_one_bad_key_does_not_cost_the_good_ones():
    accepted, rejected = languages.validate(
        {"plain": "Кузня майстра", "greeting": "Привіт!"}, BUNDLED)
    assert accepted == {"plain": "Кузня майстра"}
    assert set(rejected) == {"greeting"}


def test_apply_writes_nested_paths():
    """enchant_names and help_sections are the two non-flat keys."""
    data = json.loads(json.dumps(BUNDLED))
    applied = languages.apply_patch(data, {
        "enchant_names.burn": "Опік (сильний)",
        "help_sections.0.0": "ЯМА",
        "plain": "Кузня майстра",
    })
    assert applied == 3
    assert data["enchant_names"]["burn"] == "Опік (сильний)"
    assert data["help_sections"][0][0] == "ЯМА"
    assert data["plain"] == "Кузня майстра"


def test_apply_leaves_untouched_keys_alone():
    data = json.loads(json.dumps(BUNDLED))
    languages.apply_patch(data, {"plain": "Кузня майстра"})
    assert data["greeting"] == BUNDLED["greeting"]
    assert data["enchant_names"]["drain"] == "Витягування"


# ---------------------------------------------------------------- gamedata

def test_balance_accepts_a_whitelisted_field():
    accepted, rejected = gamedata.validate({"weapons": {"rusty_blade": {"cost": 150}}})
    assert accepted == {"weapons": {"rusty_blade": {"cost": 150}}}
    assert not rejected


def test_balance_rejects_an_unknown_section():
    accepted, rejected = gamedata.validate({"fighters": {"x": {"hp": 1}}})
    assert not accepted
    assert "fighters" in rejected


def test_balance_rejects_a_field_outside_the_whitelist():
    """Identity and behaviour fields are not balance and are never patchable."""
    for field, value in (("rarity", "legendary"), ("slot", "weapon"),
                         ("id", "other"), ("name", "Blade")):
        accepted, rejected = gamedata.validate(
            {"weapons": {"rusty_blade": {field: value}}})
        assert not accepted, field
        assert "not patchable" in rejected[f"weapons.rusty_blade.{field}"]


def test_balance_rejects_non_numbers_including_bool():
    """bool subclasses int — True would silently become a cost of 1."""
    accepted, rejected = gamedata.validate(
        {"weapons": {"rusty_blade": {"cost": True}}})
    assert not accepted
    assert "must be a number" in rejected["weapons.rusty_blade.cost"]


def test_balance_rejects_values_outside_range():
    """The ranges are what stop a fat-fingered zero from resetting the economy."""
    accepted, rejected = gamedata.validate(
        {"weapons": {"rusty_blade": {"cost": 10 ** 12}}})
    assert not accepted
    assert "outside allowed range" in rejected["weapons.rusty_blade.cost"]

    accepted, rejected = gamedata.validate(
        {"expeditions": {"e1": {"relic_chance": 5.0}}})
    assert not accepted


def test_balance_applies_to_both_data_shapes():
    """Items and enemies are id-carrying lists; enchantments are keyed dicts."""
    class FakeLoader:
        _weapons = [{"id": "rusty_blade", "cost": 100, "rarity": "common"}]
        _enchantments = {"burn": {"cost_gold": 1000, "effect": "dot"}}
        _enemies = [{"id": "pit_rat", "tier": 1}]

    loader = FakeLoader()
    applied = gamedata.apply_patch(loader, {
        "weapons": {"rusty_blade": {"cost": 250}},
        "enchantments": {"burn": {"cost_gold": 900}},
        "enemies": {"pit_rat": {"tier": 3}},
    })
    assert applied == 3
    assert loader._weapons[0]["cost"] == 250
    assert loader._weapons[0]["rarity"] == "common"   # untouched
    assert loader._enchantments["burn"]["cost_gold"] == 900
    assert loader._enemies[0]["tier"] == 3


def test_balance_ignores_ids_this_build_does_not_have():
    """A patch may legitimately mention content an older build lacks."""
    class FakeLoader:
        _weapons = [{"id": "rusty_blade", "cost": 100}]

    loader = FakeLoader()
    applied = gamedata.apply_patch(loader, {
        "weapons": {"future_sword": {"cost": 500}, "rusty_blade": {"cost": 120}},
    })
    assert applied == 1
    assert loader._weapons[0]["cost"] == 120


def test_balance_cannot_add_a_field_that_does_not_exist():
    class FakeLoader:
        _weapons = [{"id": "rusty_blade", "cost": 100}]

    loader = FakeLoader()
    # base_str is whitelisted but this entry has no such field; the overlay
    # must not invent one, or a later formula reads a value nobody designed.
    applied = gamedata.apply_patch(loader, {"weapons": {"rusty_blade": {"base_str": 9}}})
    assert applied == 0
    assert "base_str" not in loader._weapons[0]


def test_expedition_patch_survives_load_all():
    """Load order regression: expeditions must be read BEFORE the overlay runs.

    DataLoader.__new__ seeds _expeditions with an empty placeholder list; when
    load_all read expeditions.json only after patch_gamedata, the overlay wrote
    into that placeholder and every expeditions patch silently vanished. This
    drives the real load_all against a cached patch and checks the value lands
    in the data the game actually reads.
    """
    import game.remote_content as rc
    from game.data_loader import data_loader

    patched_duration = 4242
    _publish({"gamedata": {"path": "balance.v1.json", "revision": 1}})
    _cache.write("gamedata",
                 {"expeditions": {"dark_tunnels": {"duration": patched_duration}}},
                 revision=1)
    try:
        data_loader._loaded = False
        data_loader.load_all()
        by_id = {exp["id"]: exp for exp in data_loader.expeditions}
        assert by_id["dark_tunnels"]["duration"] == patched_duration
    finally:
        # Reload bundled data so later tests see the singleton unpatched.
        _cache.discard_all()
        _cache.clear_marker()
        rc._enabled = None
        data_loader._loaded = False
        data_loader.load_all()
    by_id = {exp["id"]: exp for exp in data_loader.expeditions}
    assert by_id["dark_tunnels"]["duration"] != patched_duration


def test_item_stat_patch_survives_load_all():
    """Load order regression: item stat fields are patched BEFORE the loader
    renames base_str/base_agi/base_vit to str/agi/vit.

    Normalizing first left the whitelisted base_* fields absent from every
    loaded item, so apply_patch accepted a stat patch and silently dropped
    it. Drives the real load_all against a cached patch.
    """
    import game.remote_content as rc
    from game.data_loader import data_loader

    patched_str = 777
    _publish({"gamedata": {"path": "balance.v1.json", "revision": 1}})
    _cache.write("gamedata",
                 {"weapons": {"rusty_blade": {"base_str": patched_str}}},
                 revision=1)
    try:
        data_loader._loaded = False
        data_loader.load_all()
        by_id = {w["id"]: w for w in data_loader.weapons}
        assert by_id["rusty_blade"]["str"] == patched_str
        assert "base_str" not in by_id["rusty_blade"]
    finally:
        _cache.discard_all()
        _cache.clear_marker()
        rc._enabled = None
        data_loader._loaded = False
        data_loader.load_all()
    by_id = {w["id"]: w for w in data_loader.weapons}
    assert by_id["rusty_blade"]["str"] != patched_str


def test_whitelist_fields_exist_in_the_real_data_files():
    """The whitelist must describe the shipped files, not a remembered shape."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    for section, (fname, top_key, fields) in gamedata.PATCHABLE.items():
        with open(root / "data" / fname, encoding="utf-8") as handle:
            node = json.load(handle)[top_key]
        entries = list(dict(gamedata._entries_of(node)).values())
        assert entries, f"{section}: no entries found in {fname}"
        present = {key for entry in entries for key in entry}
        unknown = set(fields) - present
        assert not unknown, f"{section}: whitelisted fields absent from {fname}: {unknown}"


def test_item_stat_patch_lands_on_the_loaded_item():
    """A patch names item stats as the data files do (base_str), while the
    loader has already renamed them to the engine's (str) when the overlay
    runs. Driven through the real loader so the rename and the overlay cannot
    drift apart again — every item stat patch used to vanish silently here.
    """
    from game.data_loader import data_loader

    def blade():
        return next(w for w in data_loader.weapons if w["id"] == "rusty_blade")

    data_loader._loaded = False
    data_loader.load_all()
    patched_str = blade()["str"] + 7
    try:
        applied = gamedata.apply_patch(data_loader, {"weapons": {"rusty_blade": {
            "base_str": patched_str, "base_vit": 3}}})
        assert applied == 2
        assert blade()["str"] == patched_str
        assert blade()["vit"] == 3
        assert "base_str" not in blade() and "base_vit" not in blade()
    finally:
        data_loader._loaded = False
        data_loader.load_all()
    assert blade()["str"] != patched_str


# ---------------------------------------------------------------- manifest

def _manifest_doc(**entry):
    base = {"path": "uk.v1.json", "revision": 1}
    base.update(entry)
    return {"schema": _manifest.SCHEMA, "entries": {"lang.uk": base}}


def test_manifest_accepts_a_well_formed_entry():
    assert "lang.uk" in _manifest.validate(_manifest_doc())


def test_manifest_ignores_a_future_schema():
    doc = _manifest_doc()
    doc["schema"] = _manifest.SCHEMA + 1
    assert _manifest.validate(doc) == {}


def test_manifest_rejects_path_traversal_and_absolute_urls():
    for bad in ("../../etc/passwd", "/etc/passwd", "https://evil.example/x.json"):
        assert _manifest.validate(_manifest_doc(path=bad)) == {}


def test_manifest_gates_on_app_version():
    from game.version import APP_VERSION
    assert _manifest.validate(_manifest_doc(min_app="99.0.0")) == {}
    assert _manifest.validate(_manifest_doc(max_app="0.0.1")) == {}
    assert "lang.uk" in _manifest.validate(_manifest_doc(min_app=APP_VERSION))


def test_manifest_treats_an_unparseable_bound_as_do_not_apply():
    """A blank min_app must not read as 'applies everywhere'."""
    assert _manifest.validate(_manifest_doc(min_app="")) == {}


def test_manifest_rejects_malformed_revisions():
    assert _manifest.validate(_manifest_doc(revision="3")) == {}
    assert _manifest.validate(_manifest_doc(revision=True)) == {}


# ---------------------------------------------------------------- cache & safe mode

def test_cache_round_trip_and_revision():
    _cache.write("lang_uk", {"plain": "Кузня"}, revision=7)
    assert _cache.read("lang_uk") == {"plain": "Кузня"}
    assert _cache.revision("lang_uk") == 7


def test_cache_read_of_missing_and_corrupt_files():
    assert _cache.read("nope") is None
    path = _cache._path("broken")
    path.write_text("{not json", encoding="utf-8")
    assert _cache.read("broken") is None


def test_marker_lifecycle():
    assert not _cache.crashed_while_patched()
    assert _cache.mark_applying()
    assert _cache.crashed_while_patched()
    _cache.clear_marker()
    assert not _cache.crashed_while_patched()


def test_patching_is_inert_when_nothing_is_cached(isolated_home):
    """Fresh install, desktop dev and every test must not touch disk at all."""
    import game.remote_content as rc
    data = json.loads(json.dumps(BUNDLED))
    assert rc.patch_language("uk", data) == 0
    assert data == BUNDLED
    assert list(isolated_home.iterdir()) == []


def test_a_cached_patch_is_applied():
    """Only bundled languages are patched; every other language is a pack."""
    import game.remote_content as rc
    _publish({"lang.en": {"path": "en.v2.json", "revision": 2}})
    _cache.write("lang_en", {"plain": "Кузня майстра"}, revision=2)
    data = json.loads(json.dumps(BUNDLED))
    assert rc.patch_language("en", data) == 1
    assert data["plain"] == "Кузня майстра"


def test_a_launch_that_died_while_patched_drops_the_cache():
    """The whole point: a fatal patch costs one launch, not every install."""
    import game.remote_content as rc
    _publish({"lang.en": {"path": "en.v2.json", "revision": 2}})
    _cache.write("lang_en", {"plain": "Кузня майстра"}, revision=2)
    _cache.mark_applying()          # previous launch never cleared it

    data = json.loads(json.dumps(BUNDLED))
    assert rc.patch_language("en", data) == 0
    assert data["plain"] == BUNDLED["plain"]
    assert _cache.read("lang_en") is None
    assert not _cache.crashed_while_patched()


def test_kill_switch_disables_everything(monkeypatch):
    import game.remote_content as rc
    _cache.write("lang_uk", {"plain": "Кузня майстра"}, revision=2)
    monkeypatch.setattr(rc, "REMOTE_CONTENT_ENABLED", False)
    data = json.loads(json.dumps(BUNDLED))
    assert rc.patch_language("uk", data) == 0
    assert rc.sync() == []


# ---------------------------------------------------------------- packs

def _pack_payload(lang="uk"):
    """A minimal but structurally honest pack built from bundled en.json."""
    import json as _json
    from game.localization import flatten
    from game.remote_content import packs as _packs
    with open(_packs.bundled_dir() + "/en.json", encoding="utf-8") as handle:
        reference = flatten(_json.load(handle))
    # Translating by prefixing keeps placeholders and markup intact, which is
    # what the validator actually checks.
    ui = {path: text for path, text in reference.items()}
    return {"lang": lang, "revision": 1, "ui": ui,
            "data": {"enchantments": {"burn": {"name": "Опік"}}}}


def test_english_is_bundled_and_cannot_be_removed():
    from game.remote_content import packs
    assert packs.is_installed("en")
    assert packs.remove("en") is False


def test_install_writes_both_files_and_records_revision(isolated_home):
    from game.remote_content import packs
    assert packs.install("uk", _pack_payload(), revision=3)
    directory = isolated_home / packs.PACKS_DIRNAME
    assert (directory / "uk.json").exists()
    assert (directory / "data_uk.json").exists()
    assert packs.installed_revision("uk") == 3


def test_install_restores_the_nested_shape(isolated_home):
    """enchant_names and help_sections must come back as dict/list, not paths."""
    from game.remote_content import packs
    packs.install("uk", _pack_payload(), revision=1)
    with open(isolated_home / packs.PACKS_DIRNAME / "uk.json", encoding="utf-8") as fh:
        document = json.load(fh)
    assert isinstance(document["enchant_names"], dict)
    assert isinstance(document["help_sections"], list)
    assert isinstance(document["help_sections"][0], list)


def test_pack_for_the_wrong_language_is_refused():
    from game.remote_content import packs
    payload = _pack_payload(lang="uk")
    assert packs.validate_pack(payload, "de") == (None, None)


def test_pack_missing_a_half_is_refused():
    from game.remote_content import packs
    payload = _pack_payload()
    del payload["data"]
    assert packs.validate_pack(payload, "uk") == (None, None)


def test_mostly_broken_pack_is_refused_wholesale():
    """A pack is a whole language: losing most of it must not install."""
    from game.remote_content import packs
    payload = _pack_payload()
    payload["ui"] = {"greeting_that_does_not_exist": "x"}
    assert packs.validate_pack(payload, "uk") == (None, None)


def test_remove_makes_a_language_uninstalled(isolated_home):
    from game.remote_content import packs
    packs.install("uk", _pack_payload(), revision=1)
    assert (isolated_home / packs.PACKS_DIRNAME / "uk.json").exists()
    packs.remove("uk")
    assert not (isolated_home / packs.PACKS_DIRNAME / "uk.json").exists()


def test_pack_status_reports_updates(isolated_home, monkeypatch):
    import game.remote_content as rc
    from game.remote_content import packs
    packs.install("uk", _pack_payload(), revision=1)
    _cache.write(rc.MANIFEST_CACHE, {
        "schema": _manifest.SCHEMA,
        "entries": {"pack.uk": {"path": "packs/uk.v2.json", "revision": 2}},
    })
    # resolve() finds the repo's bundled copies during development, so pin the
    # lookup to the packs directory for this assertion.
    monkeypatch.setattr(packs, "resolve",
                        lambda name: str(isolated_home / packs.PACKS_DIRNAME / name)
                        if (isolated_home / packs.PACKS_DIRNAME / name).exists() else None)
    assert rc.pack_status("uk") == rc.UPDATE_AVAILABLE
    assert rc.pack_status("en") == rc.BUNDLED
    assert rc.pack_status("de") == rc.UNAVAILABLE


# ---------------------------------------------------------------- transport

def test_fetch_reports_progress_and_respects_a_declared_size(monkeypatch):
    from game.remote_content import _http
    body = json.dumps({"ok": True}).encode("utf-8") + b" " * 40000
    seen = []

    class Resp:
        def __init__(self):
            self._rest = body
            self.headers = {"Content-Length": str(len(body))}

        def read(self, n=-1):
            chunk, self._rest = self._rest[:n], self._rest[n:]
            return chunk

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(_http.urllib.request, "urlopen", lambda *a, **k: Resp())
    parsed = _http.fetch_json("https://x/y.json",
                              on_bytes=lambda got, tot: seen.append((got, tot)))
    assert parsed == {"ok": True}
    # More than one report, or the bar would jump straight from 0 to done.
    assert len(seen) > 1
    assert seen[-1] == (len(body), len(body))


def test_fetch_rejects_an_oversized_body_declared_up_front(monkeypatch):
    from game.remote_content import _http

    class Resp:
        headers = {"Content-Length": "999999999"}

        def read(self, n=-1):
            pytest.fail("body must not be read once the declared size is over the cap")

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(_http.urllib.request, "urlopen", lambda *a, **k: Resp())
    assert _http.fetch_json("https://x/y.json", max_bytes=1024) is None


def test_fetch_rejects_an_undeclared_body_that_overruns(monkeypatch):
    """A lying or silent server is caught by counting bytes as they arrive."""
    from game.remote_content import _http

    class Resp:
        headers = {}

        def read(self, n=-1):
            return b"x" * (n or 1024)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(_http.urllib.request, "urlopen", lambda *a, **k: Resp())
    assert _http.fetch_json("https://x/y.json", max_bytes=8192) is None


# ---------------------------------------------------------------- integration

def test_set_language_falls_back_to_english_not_russian():
    """Russian is a downloadable pack now; only English is guaranteed."""
    import game.localization as loc
    saved = dict(loc._LANG_DATA)
    try:
        loc._LANG_DATA.clear()
        loc._LANG_DATA["en"] = {"plain": "Forge"}
        loc.set_language("ru")
        assert loc.get_language() == "en"
        loc.set_language("en")
        assert loc.get_language() == "en"
    finally:
        loc._LANG_DATA.clear()
        loc._LANG_DATA.update(saved)
        loc.set_language("ru")


def test_load_languages_reads_installed_packs_and_skips_data_files(isolated_home):
    """A downloaded pack becomes selectable; its data_ half is not a language."""
    import game.localization as loc
    from game.remote_content import packs

    directory = isolated_home / packs.PACKS_DIRNAME
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "zz.json").write_text(json.dumps({"plain": "Кузня"}),
                                       encoding="utf-8")
    (directory / "data_zz.json").write_text(json.dumps({"enchantments": {}}),
                                            encoding="utf-8")

    saved = dict(loc._LANG_DATA)
    try:
        loc._LANG_DATA.clear()
        loc.load_languages(force=True)
        assert "zz" in loc._LANG_DATA, "pack in the packs directory must load"
        assert "data_zz" not in loc._LANG_DATA, "data_ files are not languages"
        assert "en" in loc._LANG_DATA, "bundled English must still load"
    finally:
        loc._LANG_DATA.clear()
        loc._LANG_DATA.update(saved)
        loc.set_language("ru")


def test_bundled_english_is_not_shadowed_by_a_pack(isolated_home):
    """resolve() is bundled-first so t()'s terminal fallback cannot be replaced."""
    from game.remote_content import packs
    directory = isolated_home / packs.PACKS_DIRNAME
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "en.json").write_text('{"plain": "hijacked"}', encoding="utf-8")
    resolved = packs.resolve("en.json")
    assert resolved is not None
    assert packs.PACKS_DIRNAME not in resolved


# ------------------------------------------------- requested vs active language

def test_missing_pack_fallback_keeps_the_requested_language(monkeypatch):
    """The scenario of the packs migration: the save says "ru", this APK has
    only English. set_language must fall back for rendering but the request
    has to survive — it drives the startup pack-fetch popup, and the save
    must not be overwritten with the fallback."""
    import game.localization as loc
    monkeypatch.setattr(loc, "_LANG_DATA", {"en": {}})
    monkeypatch.setattr(loc, "_current_lang", "en")
    monkeypatch.setattr(loc, "_requested_lang", None)

    loc.set_language("ru")
    assert loc.get_language() == "en", "rendering must fall back to English"
    assert loc.get_requested_language() == "ru", "the player's choice must survive"

    # Once the pack is present a normal switch resolves both views again.
    loc._LANG_DATA["ru"] = {}
    loc.set_language("ru")
    assert loc.get_language() == "ru"
    assert loc.get_requested_language() == "ru"


def test_save_snapshot_writes_the_requested_language(tmp_path, monkeypatch):
    """An offline launch with the pack missing must not erase the choice."""
    import game.localization as loc
    from game.engine import GameEngine
    monkeypatch.setattr(loc, "_LANG_DATA", {"en": {}})
    monkeypatch.setattr(loc, "_current_lang", "en")
    monkeypatch.setattr(loc, "_requested_lang", None)

    loc.set_language("uk")  # pack absent -> active falls back to en
    engine = GameEngine(save_path=str(tmp_path / "save.json"))
    assert engine._build_save_data()["language"] == "uk"


# ------------------------------------------- cached patches vs the manifest

BALANCE = {"weapons": {"rusty_blade": {"cost": 1}}}


def _balance_loader():
    class FakeLoader:
        _weapons = [{"id": "rusty_blade", "cost": 100}]
    return FakeLoader()


def _serve(monkeypatch, documents):
    """Stand in for the content host: {path relative to BASE_URL: document}."""
    import game.remote_content as rc
    fetched = []

    def fetch_json(url, **_kwargs):
        name = url[len(rc.BASE_URL):]
        fetched.append(name)
        return documents.get(name)

    monkeypatch.setattr(rc._net, "is_online", lambda: True)
    monkeypatch.setattr(rc._http, "fetch_json", fetch_json)
    return fetched


def test_cached_balance_patch_applies_while_the_manifest_backs_it():
    import game.remote_content as rc
    _publish({"gamedata": {"path": "balance.v2.json", "revision": 2}})
    _cache.write("gamedata", BALANCE, revision=2)
    loader = _balance_loader()
    assert rc.patch_gamedata(loader) == 1
    assert loader._weapons[0]["cost"] == 1


@pytest.mark.parametrize("entries", [
    {},
    {"gamedata": {"path": "balance.v2.json", "revision": 2, "max_app": "0.0.1"}},
    {"gamedata": {"path": "balance.v3.json", "revision": 3}},
], ids=["withdrawn", "past-max-app", "superseded"])
def test_cached_balance_patch_is_dropped_once_the_manifest_stops_backing_it(entries):
    """min_app/max_app and withdrawal live in the manifest; a patch cached
    under an older manifest must not outlive them across an APK update."""
    import game.remote_content as rc
    _publish(entries)
    _cache.write("gamedata", BALANCE, revision=2)
    loader = _balance_loader()
    assert rc.patch_gamedata(loader) == 0
    assert loader._weapons[0]["cost"] == 100
    assert _cache.read("gamedata") is None


def test_an_empty_balance_revision_withdraws_the_cached_patch(monkeypatch):
    import game.remote_content as rc
    _cache.write("gamedata", BALANCE, revision=2)
    _serve(monkeypatch, {
        "manifest.json": {"schema": _manifest.SCHEMA, "entries": {
            "gamedata": {"path": "balance.v3.json", "revision": 3}}},
        "balance.v3.json": {},
    })
    assert rc.sync() == []
    assert _cache.read("gamedata") is None


def _crashed_launch_under(revision):
    """A patched launch with this balance revision cached died: the next
    launch starts in safe mode."""
    import game.remote_content as rc
    _publish({"gamedata": {"path": f"balance.v{revision}.json", "revision": revision}})
    _cache.write("gamedata", BALANCE, revision=revision)
    _cache.mark_applying()
    rc._enabled = None
    assert rc.patch_gamedata(_balance_loader()) == 0     # safe-mode launch
    assert _cache.read("gamedata") is None
    rc._enabled = None                                   # the launch after


def test_one_surviving_marker_does_not_quarantine_the_revision(monkeypatch):
    """A marker also survives a launch the OS killed in its first seconds.
    One strike costs a bundled launch and a re-download, never the patch."""
    import game.remote_content as rc
    manifest = {"schema": _manifest.SCHEMA, "entries": {
        "gamedata": {"path": "balance.v3.json", "revision": 3}}}
    _crashed_launch_under(3)
    fetched = _serve(monkeypatch, {"manifest.json": manifest,
                                   "balance.v3.json": BALANCE})
    assert rc.sync() == ["gamedata"]
    assert "balance.v3.json" in fetched
    assert _cache.revision("gamedata") == 3


def test_a_revision_that_killed_two_launches_is_not_fetched_again(monkeypatch):
    """Safe-mode must not keep re-downloading a patch that keeps killing
    launches, or every other launch crashes until a new revision ships."""
    import game.remote_content as rc
    manifest = {"schema": _manifest.SCHEMA, "entries": {
        "gamedata": {"path": "balance.v3.json", "revision": 3}}}
    _crashed_launch_under(3)
    _crashed_launch_under(3)
    fetched = _serve(monkeypatch, {"manifest.json": manifest,
                                   "balance.v3.json": BALANCE})
    assert rc.sync() == []
    assert "balance.v3.json" not in fetched
    assert _cache.read("gamedata") is None

    # A new revision is a new patch and is fetched as usual.
    manifest["entries"]["gamedata"] = {"path": "balance.v4.json", "revision": 4}
    _serve(monkeypatch, {"manifest.json": manifest, "balance.v4.json": BALANCE})
    assert rc.sync(force=True) == ["gamedata"]
    assert _cache.revision("gamedata") == 4


def test_a_launch_that_survives_its_patch_clears_the_strike():
    """Strikes count crashes in a row: a healthy launch in between resets them."""
    import game.remote_content as rc
    _crashed_launch_under(3)
    _publish({"gamedata": {"path": "balance.v3.json", "revision": 3}})
    _cache.write("gamedata", BALANCE, revision=3)        # re-downloaded by sync
    assert rc.patch_gamedata(_balance_loader()) == 1
    rc.confirm_healthy()
    assert not _cache.crashed_while_patched()
    _crashed_launch_under(3)
    assert not _cache.is_quarantined("gamedata", 3)


# ------------------------------------------- one decision per process

def test_a_mid_session_reload_keeps_the_patch_the_launch_started_with(monkeypatch):
    """A language switch re-runs load_all() while the background sync may
    have cached a newer manifest (and maybe a newer patch). The session must
    keep the balance it started with and leave the new download alone."""
    import game.remote_content as rc
    _publish({"gamedata": {"path": "balance.v2.json", "revision": 2}})
    _cache.write("gamedata", BALANCE, revision=2)
    assert rc.patch_gamedata(_balance_loader()) == 1     # startup

    _publish({"gamedata": {"path": "balance.v3.json", "revision": 3}})
    loader = _balance_loader()
    assert rc.patch_gamedata(loader) == 1                # rev 3 not fetched yet
    assert loader._weapons[0]["cost"] == 1
    assert _cache.revision("gamedata") == 2              # not dropped mid-session

    newer = {"weapons": {"rusty_blade": {"cost": 7}}}
    _cache.write("gamedata", newer, revision=3)          # sync landed rev 3
    loader = _balance_loader()
    assert rc.patch_gamedata(loader) == 1
    assert loader._weapons[0]["cost"] == 1               # still this launch's rev 2
    assert _cache.read("gamedata") == newer              # kept for the next launch


def test_a_manifest_stamped_in_the_future_is_stale(monkeypatch):
    """Clock moved forward while caching, then back: the cache must not stay
    'fresh' until real time catches up with the stamp."""
    import time as _time
    import game.remote_content as rc
    real_now = _time.time()
    month = 30 * 24 * 3600
    monkeypatch.setattr(_cache.time, "time", lambda: real_now + month)
    _publish({"lang.uk": {"path": "uk.v1.json", "revision": 1}})
    monkeypatch.setattr(_cache.time, "time", lambda: real_now)
    assert _cache.read(rc.MANIFEST_CACHE, ttl_s=rc.MANIFEST_TTL_S) is None
    assert _cache.read(rc.MANIFEST_CACHE) is not None


# ------------------------------------------------- headless importers

def test_an_unarmed_process_never_applies_or_raises_the_marker(monkeypatch):
    """Tests and scripts/* import game.localization without being the app;
    a marker they raise is never cleared and costs the next real launch its
    cache."""
    import game.remote_content as rc
    monkeypatch.setattr(rc, "_armed", False)
    _publish({"lang.en": {"path": "en.v2.json", "revision": 2}})
    _cache.write("lang_en", {"plain": "Кузня майстра"}, revision=2)
    data = json.loads(json.dumps(BUNDLED))
    assert rc.patch_language("en", data) == 0
    assert data == BUNDLED
    assert not _cache.crashed_while_patched()


def test_loading_languages_leaves_nothing_in_home(isolated_home, monkeypatch):
    import game.localization as loc
    import game.remote_content as rc
    from game.remote_content import packs
    monkeypatch.setattr(rc, "_armed", False)
    saved = dict(loc._LANG_DATA)
    try:
        loc.load_languages(force=True)
    finally:
        loc._LANG_DATA.clear()
        loc._LANG_DATA.update(saved)
    assert not (isolated_home / packs.PACKS_DIRNAME).exists()


# ------------------------------------------------- integer balance fields

def test_balance_rejects_a_fraction_in_an_integer_field():
    """tier 2.5 passes a range check and files the enemy under a pool nothing
    reads; cost_shard_tier 2.0 looks up a shard bucket that does not exist."""
    accepted, rejected = gamedata.validate({
        "enemies": {"pit_rat": {"tier": 2.5}},
        "enchantments": {"burn": {"cost_shard_tier": 2.0, "dot_pct": 0.5,
                                  "dot_turns": 3}},
        "expeditions": {"e1": {"danger": 1}},
    })
    assert "whole number" in rejected["enemies.pit_rat.tier"]
    assert "enchantments.burn.cost_shard_tier" in rejected
    assert accepted == {"enchantments": {"burn": {"dot_pct": 0.5, "dot_turns": 3}},
                        "expeditions": {"e1": {"danger": 1}}}


def test_whitelist_types_match_the_real_data():
    """Integer bounds declare an integer field; the shipped data must agree."""
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    for section, (fname, top_key, fields) in gamedata.PATCHABLE.items():
        with open(root / "data" / fname, encoding="utf-8") as handle:
            node = json.load(handle)[top_key]
        for entry_id, entry in gamedata._entries_of(node):
            for field in fields:
                if field in entry and gamedata.is_integer_field(fields, field):
                    value = entry[field]
                    assert isinstance(value, int) and not isinstance(value, bool), \
                        f"{section}.{entry_id}.{field} = {value!r} is not an integer"


# ------------------------------------------------- pack updates

def test_a_failed_update_keeps_the_installed_revision(isolated_home, monkeypatch):
    """A full disk during an update must not delete the language in use."""
    from game.remote_content import packs
    assert packs.install("uk", _pack_payload(), revision=1)
    directory = isolated_home / packs.PACKS_DIRNAME
    names = ("uk.json", "data_uk.json")
    before = {name: (directory / name).read_bytes() for name in names}

    real_stage = packs._stage

    def stage(path, payload):
        if path.name == "uk.json":
            raise OSError(28, "No space left on device")
        return real_stage(path, payload)

    monkeypatch.setattr(packs, "_stage", stage)
    update = _pack_payload()
    update["data"] = {"enchantments": {"burn": {"name": "Опік v2"}}}
    assert packs.install("uk", update, revision=2) is False
    assert {name: (directory / name).read_bytes() for name in names} == before
    assert packs.installed_revision("uk") == 1
    assert not list(directory.glob("*" + packs.TMP_SUFFIX))


def test_downloads_of_one_language_do_not_overlap(isolated_home, monkeypatch):
    """The picker and the background sync may update the same pack at once;
    their installs share staging files and must take turns."""
    import threading
    import time as _time
    from game.remote_content import packs
    monkeypatch.setattr(packs._net, "is_online", lambda: True)
    guard = threading.Lock()
    inside, peak = [0], [0]
    first_in, release = threading.Event(), threading.Event()

    def fetch_json(url, **_kwargs):
        with guard:
            inside[0] += 1
            peak[0] = max(peak[0], inside[0])
        first_in.set()
        release.wait(5)
        with guard:
            inside[0] -= 1
        return _pack_payload()

    monkeypatch.setattr(packs._http, "fetch_json", fetch_json)
    entry = {"path": "packs/uk.v2.json", "revision": 2}
    results = []
    threads = [threading.Thread(
        target=lambda: results.append(packs.download("uk", "https://x/", entry)))
        for _ in range(2)]
    threads[0].start()
    assert first_in.wait(5)
    threads[1].start()
    _time.sleep(0.2)          # room for the second download to overlap, if it could
    release.set()
    for thread in threads:
        thread.join(5)
    assert results == [True, True]
    assert peak[0] == 1


def test_force_reload_keeps_bundled_english_over_a_pack(isolated_home):
    """force=True re-reads every directory; the bundled file must still win."""
    import game.localization as loc
    from game.remote_content import packs
    directory = isolated_home / packs.PACKS_DIRNAME
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "en.json").write_text('{"plain": "hijacked"}', encoding="utf-8")
    with open(packs.bundled_dir() + "/en.json", encoding="utf-8") as handle:
        bundled = json.load(handle)
    saved = dict(loc._LANG_DATA)
    try:
        loc._LANG_DATA.clear()
        loc.load_languages(force=True)
        assert loc._LANG_DATA["en"] == bundled
    finally:
        loc._LANG_DATA.clear()
        loc._LANG_DATA.update(saved)
