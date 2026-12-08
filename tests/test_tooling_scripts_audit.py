# Build: 1
"""Regression tests for the developer tooling in scripts/ (audit 2026-12).

Each test pins one defect the audit found: the publisher minting entries every
client drops, re-minting unchanged packs, retired revisions being reused, a
cut connection escaping as a traceback, the glyph gate failing open; the
release gate missing stale packs; the i18n merge losing translations that
moved between batches, qa-report counting a round twice, the CLI turning a
typo into a green status run; the save scripts overwriting their backups.
"""
import http.client
import json
import os
from pathlib import Path

import pytest

from game.remote_content import _manifest
from game.version import APP_VERSION
from scripts import i18n_tool, publish_content, release_check, save_safety

ROOT = Path(__file__).resolve().parents[1]


def _doc(entries, **extra):
    return {"schema": _manifest.SCHEMA, "entries": entries, **extra}


# ------------------------------------------------------------ publisher


def test_manifest_problems_accepts_the_shipped_manifest():
    manifest = json.loads((ROOT / "docs/content/manifest.json").read_text("utf-8"))
    assert publish_content.manifest_problems(manifest) == []


@pytest.mark.parametrize("entry_name, entry, fragment", [
    ("lang.uk", {"path": "uk.v1.json", "revision": 1}, "as a pack"),
    ("pack.de", {"path": "packs/de.v1.json", "revision": 1,
                 "min_app": "v1.9.44"}, "not a dotted version"),
    ("gamedata", {"path": "balance.v1.json", "revision": 1,
                  "min_app": "1.9.50", "max_app": "1.9.49"}, "above max_app"),
    ("pack.pt-BR", {"path": "packs/pt-BR.v1.json", "revision": 1}, "malformed"),
], ids=["lang-not-bundled", "tag-as-min-app", "empty-range", "bad-code"])
def test_manifest_problems_names_entries_clients_would_drop(entry_name, entry,
                                                             fragment):
    problems = publish_content.manifest_problems(_doc({entry_name: entry}))
    assert len(problems) == 1
    assert entry_name in problems[0] and fragment in problems[0]


def test_manifest_problems_rejects_a_foreign_schema():
    problems = publish_content.manifest_problems(
        {"schema": _manifest.SCHEMA + 1, "entries": {}})
    assert problems and "schema" in problems[0]


def test_entry_for_an_older_build_is_well_formed_but_not_applied_here():
    """The publisher must not judge entries by the checkout's own version."""
    doc = _doc({"gamedata": {"path": "balance.v1.json", "revision": 1,
                             "min_app": "0.0.1", "max_app": "0.0.1"}})
    assert "gamedata" in _manifest.well_formed(doc)
    assert "gamedata" not in _manifest.validate(doc)


def test_version_arg_refuses_a_git_tag():
    import argparse
    assert publish_content._version_arg(APP_VERSION) == APP_VERSION
    with pytest.raises(argparse.ArgumentTypeError):
        publish_content._version_arg(f"v{APP_VERSION}")


def test_version_at_reads_app_version_from_history():
    assert publish_content._version_at("HEAD") == APP_VERSION
    assert publish_content._version_at("no-such-ref-anywhere") is None


def test_retired_revisions_are_never_reused():
    manifest = _doc({"pack.de": {"path": "packs/de.v4.json", "revision": 4}},
                    retired={"gamedata": 3, "lang.en": True})
    assert publish_content._next_revision(manifest, "gamedata") == 4
    assert publish_content._next_revision(manifest, "pack.de") == 5
    # a bool is not a revision
    assert publish_content._next_revision(manifest, "lang.en") == 1


def test_unchanged_pack_is_recognized(tmp_path, monkeypatch):
    monkeypatch.setattr(publish_content, "OUT_DIR", str(tmp_path))
    published = {"lang": "de", "revision": 4, "ui": {"a": "x"}, "data": {}}
    (tmp_path / "packs").mkdir()
    (tmp_path / "packs" / "de.v4.json").write_text(json.dumps(published),
                                                    encoding="utf-8")
    previous = {"path": "packs/de.v4.json", "revision": 4}
    same = dict(published, revision=5)
    assert publish_content._same_pack(previous, same)
    assert not publish_content._same_pack(previous, dict(same, ui={"a": "y"}))
    assert not publish_content._same_pack({"path": "packs/gone.json"}, same)


def test_prepare_pack_publishes_only_what_the_device_accepts():
    pack, rejected_ui, _dropped = publish_content.prepare_pack("de", 1)
    from game.remote_content.packs import validate_pack
    ui, data = validate_pack(pack, "de")
    assert ui == pack["ui"] and data == pack["data"]
    assert not set(rejected_ui) & set(pack["ui"])


def test_fetch_survives_a_connection_cut_mid_body(monkeypatch, capsys):
    def cut(*_args, **_kwargs):
        raise http.client.IncompleteRead(b"partial", 100)

    monkeypatch.setattr(publish_content.urllib.request, "urlopen", cut)
    assert publish_content._fetch("https://example.invalid/x.json") is None
    assert "fetch failed" in capsys.readouterr().out


def test_glyph_gate_refuses_when_it_cannot_verify(monkeypatch):
    monkeypatch.setattr(publish_content, "_font_cmap", lambda _path: None)
    pack = {"ui": {"a": "Привет"}, "data": {}}
    font = publish_content.PIXEL_FONT
    assert not publish_content.check_glyph_coverage(pack, "ru", font)
    assert publish_content.check_glyph_coverage(pack, "ru", font,
                                                allow_unverified=True)


# --------------------------------------------------------- release gate


def test_release_check_fails_a_pack_clients_refuse(tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps(_doc({
        "pack.de": {"path": "packs/de.v1.json", "revision": 1}})),
        encoding="utf-8")
    (tmp_path / "packs").mkdir()
    (tmp_path / "packs" / "de.v1.json").write_text(json.dumps(
        {"lang": "de", "revision": 1, "ui": {"x": "y"}, "data": {}}),
        encoding="utf-8")
    fails, _warns = release_check.check_content(str(tmp_path))
    assert any("clients refuse" in line for line in fails)


def test_release_check_fails_an_entry_clients_drop(tmp_path):
    (tmp_path / "manifest.json").write_text(json.dumps(_doc({
        "lang.uk": {"path": "uk.v1.json", "revision": 1}})), encoding="utf-8")
    (tmp_path / "uk.v1.json").write_text("{}", encoding="utf-8")
    fails, _warns = release_check.check_content(str(tmp_path))
    assert any("lang.uk" in line for line in fails)


def test_release_check_warns_about_a_pack_behind_the_repo():
    pack, _rejected, _dropped = publish_content.prepare_pack("de", 1)
    stale = dict(pack, ui=dict(pack["ui"]))
    dropped_key = sorted(stale["ui"])[0]
    del stale["ui"][dropped_key]
    fails, warns = release_check._check_pack("pack.de", "de", stale)
    assert fails == []
    assert len(warns) == 1 and "1 strings missing" in warns[0]
    assert release_check._check_pack("pack.de", "de", pack) == ([], [])


# ------------------------------------------------------------- i18n tool


@pytest.fixture
def i18n_dirs(tmp_path, monkeypatch):
    for attr, sub in (("OUT_DIR", "out"), ("REJECT_DIR", "rejected"),
                      ("LANG_DIR", "lang")):
        (tmp_path / sub).mkdir()
        monkeypatch.setattr(i18n_tool, attr, str(tmp_path / sub))
    monkeypatch.setattr(i18n_tool, "LEDGER_PATH", str(tmp_path / "ledger.jsonl"))
    return tmp_path


def _write(path, payload):
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def test_merge_places_keys_that_moved_to_another_chunk(i18n_dirs, monkeypatch):
    """Content added mid-wave shifts chunk boundaries; translations made for
    the old boundaries must still land."""
    rows = {f"e{i}": {"description": f"Enemy {i}"} for i in range(4)}
    monkeypatch.setattr(i18n_tool, "_families",
                        lambda: {"enemies": ("enemies", rows)})
    _write(i18n_dirs / "lang" / "data_uk.json", {})
    # Translated as chunk 1 under an older layout; now e2/e3 sit in chunk 2.
    _write(i18n_dirs / "out" / "uk__enemies_1.json",
           {key: {"description": f"Ворог {key}"} for key in rows})
    i18n_tool.merge("uk")
    merged = json.loads((i18n_dirs / "lang" / "data_uk.json").read_text("utf-8"))
    assert set(merged["enemies"]) == set(rows)


def test_merge_fails_on_keys_no_content_matches(i18n_dirs, monkeypatch):
    monkeypatch.setattr(i18n_tool, "_families", lambda: {
        "enemies": ("enemies", {"e0": {"description": "Enemy"}})})
    _write(i18n_dirs / "lang" / "data_uk.json", {})
    _write(i18n_dirs / "out" / "uk__enemies.json",
           {"e0": {"description": "Ворог"}, "removed": {"description": "x"}})
    with pytest.raises(SystemExit) as exc:
        i18n_tool.merge("uk")
    assert exc.value.code == 1
    merged = json.loads((i18n_dirs / "lang" / "data_uk.json").read_text("utf-8"))
    assert merged["enemies"]["e0"]["description"] == "Ворог"


def test_merge_ui_ignores_batch_names_and_newer_fragment_wins(i18n_dirs,
                                                              monkeypatch):
    lang_dir = i18n_dirs / "lang"
    _write(lang_dir / "en.json", {"a": "A", "b": "B"})
    _write(lang_dir / "uk.json", {"a": "a-old", "b": "b-old"})
    monkeypatch.setattr(i18n_tool, "_ui_path",
                        lambda lang: str(lang_dir / f"{lang}.json"))
    old = i18n_dirs / "out" / "ui_uk__misc.json"
    new = i18n_dirs / "out" / "ui_uk__misc_2.json"
    _write(old, {"entries": {"a": "стара", "b": {"text": "Б"}}})
    _write(new, {"entries": {"a": {"text": "нова"}}})
    os.utime(old, (1_000_000, 1_000_000))
    i18n_tool.merge_ui("uk")
    merged = json.loads((lang_dir / "uk.json").read_text("utf-8"))
    assert merged == {"a": "нова", "b": "Б"}


@pytest.fixture
def qa_dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(i18n_tool, "QA_DIR", str(tmp_path / "qa"))
    monkeypatch.setattr(i18n_tool, "CALIBRATION_PATH",
                        str(tmp_path / "calibration.json"))
    (tmp_path / "qa").mkdir()
    return tmp_path


def test_qa_report_counts_a_round_once(qa_dirs):
    qa = qa_dirs / "qa"
    _write(qa / "qa_uk.meta.json", {"lang": "uk", "selectors": {"k1": "machine"}})
    _write(qa / "qa_uk.verdicts.json", {"k1": "homonym: x"})
    i18n_tool.qa_report("uk")
    with pytest.raises(SystemExit):
        i18n_tool.qa_report("uk")
    calibration = json.loads((qa_dirs / "calibration.json").read_text("utf-8"))
    assert calibration["selectors"]["machine"] == {"defects": 1, "clean": 0}


def test_glossary_words_come_from_source_columns_only(tmp_path, monkeypatch):
    glossary = tmp_path / "glossary.json"
    _write(glossary, {"terms": {"fighter": {
        "en": "fighter", "ru": "боец",
        "note": "NEVER an aircraft",
        "uk": "боєць (мн. бійці) — одно слово везде, НЕ «винищувач»"}}})
    monkeypatch.setattr(i18n_tool, "GLOSSARY_PATH", str(glossary))
    words = i18n_tool._glossary_words()
    assert {"fighter", "боец"} <= words
    assert not {"aircraft", "слово", "везде", "винищувач"} & words


@pytest.mark.parametrize("argv", [["merge_ui", "de"], ["merge"], ["qa-sample"]])
def test_cli_refuses_unknown_commands_and_missing_arguments(argv):
    with pytest.raises(SystemExit) as exc:
        i18n_tool.main(argv)
    assert exc.value.code == 2


def test_cli_without_a_command_is_status(monkeypatch):
    ran = []
    monkeypatch.setattr(i18n_tool, "status", lambda: ran.append("status"))
    i18n_tool.main([])
    assert ran == ["status"]


# ------------------------------------------------------- save scripts


def test_save_backup_never_overwrites_an_earlier_backup(tmp_path):
    save = tmp_path / "save.json"
    save.write_text("original", encoding="utf-8")
    first = save_safety.backup_save(str(save), "premax")
    save.write_text("max save", encoding="utf-8")
    second = save_safety.backup_save(str(save), "premax")
    assert first != second
    assert Path(first).read_text("utf-8") == "original"
    assert Path(second).read_text("utf-8") == "max save"
    assert save_safety.backup_save(str(tmp_path / "absent.json"), "x") is None


@pytest.mark.parametrize("argv, cwd, expected", [
    (["python.exe", "main.py"], "C:/dev/gladiator-idle-manager", True),
    (["/usr/bin/python3", "/root/gladiator-idle-manager/main.py"], "/", True),
    (["python3", "-m", "pytest", "tests/"], "/root/gladiator-idle-manager", False),
    (["vim", "/root/gladiator-idle-manager/main.py"], "/", False),
    (["python3", "main.py"], "/srv/other-project", False),
])
def test_game_process_match_is_narrow(argv, cwd, expected):
    """Only the game itself may be stopped — never a test run or an editor."""
    assert save_safety.is_game_process(argv, cwd) is expected
