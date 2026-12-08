# Build: 1
"""Regression gate for the scripts-screen audit (fix/audit-2026-12).

One test (or a small group) per finding, named after what the player saw.
The manager-level ones run anywhere; the widget and editor-screen ones build
real Kivy widgets and need the bundled fonts, like the widget section of
tests/test_scripting_screen_helpers.py.
"""
import json
import time
from types import SimpleNamespace

import pytest

from game.scripting.ast_nodes import (
    Program, Trigger, If, While, Assign, Action,
    BinOp, Const, GlobalVar, EngineField, Call,
)
from game.scripting.builtins import BUILTIN_CALLS, BUILTIN_CALL_ARITY
from game.scripting.manager import ScriptManager

# Long enough for a background run to fire a few actions, short enough to keep
# the suite fast.
RUN_SETTLE_S = 0.05
THREAD_JOIN_S = 2.0
DEEP_NESTING = 100_000


class _LogEngine:
    """Smallest engine a log-only program runs against."""
    def __init__(self):
        self.fighters = []
        self.event_log = []


def _farm_program(name="farm"):
    return Program(name=name, trigger=Trigger.ON_DEMAND, ops_per_sec=2000,
                   body=[While(Const(True), body=[Action("log", [Const("x")])])])


# ---------- import keeps names unique (#5) ----------

def test_import_program_of_an_existing_name_gets_a_suffix():
    mgr = ScriptManager()
    mgr.add_program(Program("farm", trigger=Trigger.ON_TICK))
    assert mgr.import_program_json(mgr.export_program_json(0)) is None
    assert [p.name for p in mgr.programs] == ["farm", "farm (2)"]
    keys = [mgr._program_key(p) for p in mgr.programs]
    assert len(set(keys)) == len(keys)


def test_import_bundle_dedupes_inside_and_against_kept_programs():
    src = ScriptManager()
    src.add_program(Program("a"))
    bundle = json.loads(src.export_all_json())
    bundle["programs"].append(dict(bundle["programs"][0]))  # same name twice
    dst = ScriptManager()
    dst.add_program(Program("a"))
    assert dst.import_all_json(json.dumps(bundle), replace=False) is None
    assert [p.name for p in dst.programs] == ["a", "a (2)", "a (3)"]
    assert dst.import_all_json(json.dumps(bundle), replace=True) is None
    assert [p.name for p in dst.programs] == ["a", "a (2)"]


def test_replace_with_a_single_program_replaces_the_list():
    """Replace used to fall through to the single-program path, which always
    appended: the red destructive button behaved exactly like Append."""
    mgr = ScriptManager()
    mgr.add_program(Program("old 1"))
    mgr.add_program(Program("old 2"))
    mgr.g_vars["counter"] = 3
    text = json.dumps(Program("new").to_dict())
    assert mgr.import_program_json(text, replace=True) is None
    assert [p.name for p in mgr.programs] == ["new"]
    assert mgr.g_vars == {"counter": 3}, "a single program carries no globals"


@pytest.mark.parametrize("importer", ["import_program_json", "import_all_json"])
def test_deeply_nested_import_is_an_error_not_a_crash(importer):
    """json.loads raises RecursionError on deep nesting; the import dialog
    has no handler of its own, so it used to reach the Kivy main loop."""
    text = "[" * DEEP_NESTING + "]" * DEEP_NESTING
    err = getattr(ScriptManager(), importer)(text)
    assert err and "invalid JSON" in err


# ---------- bookkeeping follows the program, not its name (#12) ----------

def test_rename_and_trigger_switch_keep_the_run_history():
    mgr = ScriptManager()
    p = Program("farm", trigger=Trigger.ON_BATTLE_END,
                body=[Assign("local", "x", BinOp("/", Const(1), Const(0)))])
    mgr.add_program(p)
    mgr.run_program_now(_LogEngine(), p)
    assert mgr.last_error_for(p) and mgr.last_run_for(p) is not None
    mgr.rename_program(p, "farm v2")
    p.trigger = Trigger.ON_TICK
    assert mgr.last_error_for(p), "the error the user opened the log for is gone"
    assert mgr.last_run_for(p) is not None


def test_twin_programs_keep_separate_bookkeeping():
    mgr = ScriptManager()
    a, b = Program("x"), Program("x")
    mgr.programs.extend([a, b])  # equal content, as a raw import produced
    assert a == b and mgr._program_key(a) != mgr._program_key(b)


def test_remove_program_drops_its_bookkeeping():
    mgr = ScriptManager()
    p = Program("bad", body=[Assign("local", "x", BinOp("/", Const(1), Const(0)))])
    mgr.add_program(p)
    mgr.run_program_now(_LogEngine(), p)
    mgr.remove_program(0)
    assert not mgr.last_errors and not mgr.last_runs


# ---------- background run identity + isolation (#4, #20) ----------

@pytest.fixture
def running_farm():
    mgr = ScriptManager()
    p = _farm_program()
    mgr.add_program(p)
    engine = _LogEngine()
    assert mgr.run_on_demand_async(engine, p.name, program=p) is None
    yield mgr, p, engine
    mgr.cancel_async()
    if mgr._async_thread is not None:
        mgr._async_thread.join(THREAD_JOIN_S)


def test_background_run_is_found_after_a_rename(running_farm):
    mgr, p, _ = running_farm
    mgr.rename_program(p, "farm v2")
    assert mgr.async_running_program() is p
    assert mgr.async_running_name() == "farm v2"


def test_deleting_the_running_program_stops_its_run(running_farm):
    """Stop lives in that program's editor only; after a delete nothing could
    cancel the run, and it blocked every other background Run."""
    mgr, _, _ = running_farm
    thread = mgr._async_thread
    mgr.remove_program(0)
    thread.join(THREAD_JOIN_S)
    assert not thread.is_alive()


def test_edits_during_a_background_run_do_not_reach_it(running_farm):
    """The worker runs a copy: the editor mutating body lists on the main
    thread used to make the running iteration skip or repeat statements."""
    mgr, p, engine = running_farm
    loop_body = p.body[0].body
    loop_body.clear()
    loop_body.append(Action("log", [Const("edited")]))
    time.sleep(RUN_SETTLE_S)
    assert mgr.async_running_program() is p, "the run kept going"
    texts = {e["text"] for e in engine.event_log}
    assert texts == {"x"}, "the edit reached the running loop"


# ---------- builtin call arity (#8) ----------

def test_every_call_declares_its_arity():
    assert set(BUILTIN_CALL_ARITY) == set(BUILTIN_CALLS)


@pytest.mark.parametrize("name", sorted(BUILTIN_CALLS))
def test_call_arity_table_matches_runtime(name):
    lo, hi = BUILTIN_CALL_ARITY[name]
    BUILTIN_CALLS[name]([0] * lo) if name != "len" else BUILTIN_CALLS[name](["ab"])
    if lo:
        with pytest.raises(ValueError):
            BUILTIN_CALLS[name]([0] * (lo - 1))
    if hi is not None:
        with pytest.raises(ValueError):
            BUILTIN_CALLS[name]([0] * (hi + 1))


# ---------- online library manifest (#16) ----------

def test_manifest_display_fields_are_type_safe():
    from game.scripting.online_library import _validate_manifest
    payload = _validate_manifest({"scripts": [
        {"id": "a", "program": {}, "title": 5, "description": None,
         "author": "me", "tags": ["farm", 1, None]},
        {"id": "b", "program": {}, "tags": "farm"},
    ]})
    a, b = payload["scripts"]
    assert "title" not in a and "description" not in a and a["author"] == "me"
    assert a["tags"] == ["farm"]
    assert b["tags"] == []


def test_corrupt_library_cache_is_ignored(tmp_path, monkeypatch):
    from game.scripting import online_library as ol
    cache = tmp_path / "cache.json"
    monkeypatch.setattr(ol, "_cache_path", lambda: cache)
    for blob in ("[1, 2]", '{"_cached_at": "now", "payload": {}}'):
        cache.write_text(blob, encoding="utf-8")
        assert ol.load_cached() is None


# ---------- widgets ----------

@pytest.fixture(scope="module")
def kivy_fonts():
    import main  # noqa: F401 — registers PixelFont/BodyFont as a side effect


def _layout(widget):
    """Run the layout passes Kivy would run on the next frames, bottom-up."""
    for w in reversed(list(widget.walk(restrict=True))):
        if hasattr(w, "do_layout"):
            w.do_layout()


def _cell(expr, **kw):
    from game.screens.scripts.cells import ExpressionCell
    seen = []
    cell = ExpressionCell(expr, seen.append, **kw)
    return cell, seen


def _spinners(widget):
    from kivy.uix.spinner import Spinner
    return [w for w in widget.walk(restrict=True) if isinstance(w, Spinner)]


def test_browsing_categories_does_not_overwrite_the_expression(kivy_fonts):
    """Each category body used to write its default when shown: leafing
    through the category spinner turned g.counter into len(0)."""
    from game.localization import t
    from game.screens.scripts.cells import EXPR_CATS
    expr = GlobalVar("counter")
    cell, seen = _cell(expr, boolean_context=True)
    cell._toggle_picker()
    cat_spinner = _spinners(cell)[0]
    for _cid, key in EXPR_CATS:
        cat_spinner.text = t(key)
    assert seen == [] and cell.expr is expr


def test_engine_field_picker_stays_open_until_a_field_is_picked(kivy_fonts):
    from game.localization import t
    from game.scripting import labels as L
    cell, seen = _cell(Const(True), boolean_context=True)
    cell._toggle_picker()
    cell._show_category("field_engine")
    field_spinner = _spinners(cell._body)[0]
    assert seen == [] and cell._open, "the field list must still be there"
    field_spinner.text = t(L.ENGINE_FIELD_LABELS["victories"])
    assert cell.expr == BinOp(">=", EngineField("victories"), Const(0))


@pytest.mark.parametrize("boolean_context", [False, True])
def test_numeric_field_wraps_only_in_a_condition(kivy_fonts, boolean_context):
    """SET x := Gold used to become x := (Gold >= 0), i.e. True."""
    cell, _ = _cell(Const(0), boolean_context=boolean_context)
    cell._toggle_picker()
    cell._show_category("field_engine")
    done = cell._body.children[0]
    done.dispatch("on_release")
    expected = (BinOp(">=", EngineField("gold"), Const(0)) if boolean_context
                else EngineField("gold"))
    assert cell.expr == expected


def test_open_operand_picker_grows_the_compound_row(kivy_fonts):
    """The row was a fixed 36dp: an operand's picker drew over the widgets
    above it and the scroll view could not reach it."""
    cell, _ = _cell(BinOp(">=", EngineField("gold"), Const(0)),
                    boolean_context=True)
    row = cell.children[0]
    rhs = row.children[1]  # children are back to front: [×, rhs, op, lhs]
    _layout(cell)
    collapsed = row.height
    rhs._toggle_picker()
    _layout(cell)
    assert rhs.height > collapsed
    assert row.height >= rhs.height
    assert cell.height >= row.height


def test_call_default_runs_and_switching_function_fits_the_args(kivy_fonts):
    from game.localization import t
    from game.scripting import labels as L
    cell, _ = _cell(Const(0))
    cell._toggle_picker()
    cell._show_category("call")
    cell._call_add_arg()           # past the default function's maximum
    draft = cell._call_draft
    _lo, hi = BUILTIN_CALL_ARITY[draft.name]
    assert hi is None or len(draft.args) <= hi
    BUILTIN_CALLS[draft.name]([0] * len(draft.args))  # len(0) used to raise
    func_spinner = _spinners(cell._body)[0]
    func_spinner.text = t(L.CALL_LABELS.get("min", "min"))
    cell._set_call(Call("min", [Const(1), Const(2), Const(3)]))
    func_spinner.text = t(L.CALL_LABELS.get("abs", "abs"))
    assert cell.expr == Call("abs", [Const(1)])


def test_card_summary_follows_inline_edits(kivy_fonts):
    from game.screens.scripts.blocks import summarize
    from game.screens.scripts.cells import BlockCard
    node = If(cond=Const(True))
    card = BlockCard(node, 0, on_change=lambda n: None,
                     on_delete=lambda: None, on_move=lambda d: None)
    node.cond = BinOp("<", EngineField("gold"), Const(1000))
    card._changed()
    assert card._summary.text == summarize(node)


def test_enum_picker_with_an_unknown_value_highlights_nothing(kivy_fonts):
    """buy_item("relic") used to show the first slot selected, and tapping
    that pill wrote nothing."""
    from game.screens.scripts.cells import EnumPicker
    from game.scripting import labels as L
    picked = []
    picker = EnumPicker(options=L.SLOT_OPTIONS, label_map=L.SLOT_LABELS,
                        current=None, on_pick=picked.append)
    picker._pick(L.SLOT_OPTIONS[0])
    assert picked == [L.SLOT_OPTIONS[0]]


def test_const_type_captions_are_ascii():
    """PixelFont has no ✓/✗; they rendered as "?/?"."""
    from game.screens.scripts.cells import CONST_TYPE_LABELS
    assert all(label.isascii() for label in CONST_TYPE_LABELS.values())


# ---------- editor screen ----------

@pytest.fixture
def editor(kivy_fonts, monkeypatch):
    from kivy.app import App
    from game.screens.scripts import ScriptEditorScreen
    mgr = ScriptManager()
    toasts = []
    saves = []
    app = SimpleNamespace(
        engine=SimpleNamespace(scripts=mgr,
                               save_async=lambda: saves.append(1)),
        show_toast=toasts.append, saves=saves)
    monkeypatch.setattr(App, "get_running_app", staticmethod(lambda: app))
    screen = ScriptEditorScreen(name="script_editor_test")
    p = Program("farm", trigger=Trigger.ON_DEMAND)
    mgr.add_program(p)
    screen.program = p
    screen._take_snapshot()
    yield screen, mgr, p, toasts
    for clock in (screen._save_clock, screen._snapshot_clock):
        if clock is not None:
            clock.cancel()


def _edit(screen, p, text):
    p.body.append(Action("log", [Const(text)]))
    screen._on_changed()


def test_redo_inside_the_debounce_keeps_the_fresh_edit(editor):
    screen, _, p, _ = editor
    _edit(screen, p, "one")
    screen._flush_pending_snapshot()
    screen._undo()
    _edit(screen, p, "two")      # snapshot still debounced
    screen._redo()
    assert [a.args[0].value for a in p.body] == ["two"]
    assert not screen.can_redo


def test_run_stop_is_not_an_undo_step(editor):
    """enabled was part of each snapshot: after Run, the first Undo
    "reverted" only that flag, showed "Reverted", and changed nothing."""
    screen, _, p, _ = editor
    _edit(screen, p, "one")
    screen._flush_pending_snapshot()
    depth = len(screen._undo_stack)
    p.enabled = not p.enabled    # Run / Stop: outside the edit flow
    screen._take_snapshot()      # what the stale debounce handle triggered
    assert len(screen._undo_stack) == depth
    enabled = p.enabled
    screen._undo()
    assert p.body == []
    assert p.enabled == enabled


def test_snapshot_timer_clears_its_handle(editor):
    screen, _, p, _ = editor
    _edit(screen, p, "one")
    screen._snapshot_clock.cancel()
    screen._on_snapshot_timer(0)
    assert screen._snapshot_clock is None


def test_leaving_without_edits_does_not_save(editor):
    """on_pre_leave wrote the whole save on every list <-> editor hop."""
    from kivy.app import App
    screen, _, _, _ = editor
    saves = App.get_running_app().saves
    screen._flush_save_now()
    assert saves == []
    screen._schedule_save()
    screen._flush_save_now()
    assert saves == [1] and screen._save_clock is None


def test_undo_keeps_the_program_object(editor):
    screen, mgr, p, _ = editor
    _edit(screen, p, "one")
    screen._flush_pending_snapshot()
    screen._undo()
    assert mgr.programs[0] is p and screen._program() is p


def test_editor_follows_its_program_not_an_index(editor):
    screen, mgr, p, _ = editor
    mgr.programs.insert(0, Program("other"))
    assert screen._program() is p
    mgr.remove_program(1)
    assert screen._program() is None


def test_run_stop_toggle_ignores_a_tap_on_the_flip_frame(editor, monkeypatch):
    screen, _, _, _ = editor
    calls = []
    monkeypatch.setattr(screen, "_run_now", lambda: calls.append("run"))
    monkeypatch.setattr(screen, "_stop_now", lambda: calls.append("stop"))
    screen.is_running = True
    screen.is_running = False   # the run ended on this frame's Clock tick
    screen._toggle_run()
    assert calls == []
