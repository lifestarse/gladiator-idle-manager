# Build: 5
"""ScriptManager _ManagerPersistMixin — save dicts, import/export, example seeding."""
from __future__ import annotations
import json
import logging

from .ast_nodes import Program
from .templates import template_by_id

_log = logging.getLogger(__name__)

# Internal flag-key in g_vars marking "default example programs already inserted".
# Persisted via save/load like any other global, so we don't re-seed on each launch.
_SEEDED_FLAG = "_examples_seeded"

# Templates seeded into a brand-new save (see templates.py: "bench tired" +
# "activate ready" auto-rotate fighters in and out of the active roster).
SEEDED_TEMPLATE_IDS = ("t1", "t2")

# What Program.from_dict raises on a program dict it can't build: unknown node
# kind / trigger / non-string name / out-of-range field (ValueError), missing
# key (KeyError), wrong JSON shape (TypeError / AttributeError), pathological
# nesting (RecursionError), int(inf) from JSON Infinity / 1e999 (OverflowError).
_PROGRAM_BUILD_ERRORS = (ValueError, KeyError, TypeError, AttributeError,
                         OverflowError, RecursionError)


def _parse_json(text: str):
    """json.loads for the importers. Returns (data, error message or None).

    RecursionError is listed because the C decoder raises it — not a
    ValueError — on deeply nested input, and an uncaught one would escape the
    import dialog's button handler and crash the app.
    """
    try:
        return json.loads(text), None
    except (ValueError, TypeError, RecursionError) as e:
        return None, f"invalid JSON: {e}"


class _ManagerPersistMixin:
    # ---------- lifecycle ----------

    def to_dict(self) -> dict:
        return {
            # Programs this build couldn't parse ride along untouched, so
            # loading a newer build's save doesn't delete them on next save.
            "programs": ([p.to_dict() for p in self.programs]
                         + list(self._unparsed_programs)),
            "g_vars": dict(self.g_vars),
        }

    @classmethod
    def from_dict(cls, d: dict | None) -> "ScriptManager":
        m = cls()
        if not d:
            return m
        programs_raw = d.get("programs") or []
        if not isinstance(programs_raw, list):
            _log.warning("[ScriptManager] save 'programs' is %s, not a list — ignored",
                         type(programs_raw).__name__)
            programs_raw = []
        for raw in programs_raw:
            try:
                p = Program.from_dict(raw)
            except _PROGRAM_BUILD_ERRORS as e:
                # Typically a program saved by a newer build (unknown block
                # kind). Keep the raw dict so to_dict writes it back instead
                # of the next autosave erasing it for good.
                _log.warning("[ScriptManager] keeping unparsed program %r: %s",
                             raw.get("name") if isinstance(raw, dict) else raw, e)
                m._unparsed_programs.append(raw)
                continue
            m.add_program(p)
        g_vars = d.get("g_vars") or {}
        if not isinstance(g_vars, dict):
            _log.warning("[ScriptManager] save 'g_vars' is %s, not an object — reset",
                         type(g_vars).__name__)
            g_vars = {}
        m.g_vars = dict(g_vars)
        return m

    # ---------- import / export ----------

    EXPORT_KIND_PROGRAM = "gladiator_script_v1"
    EXPORT_KIND_BUNDLE  = "gladiator_scripts_bundle_v1"

    def export_program_json(self, index: int) -> str:
        """Serialize a single program (by index) to a sharable JSON string.

        Wraps the raw program dict with a `kind` discriminator so the
        importer can refuse pasted unrelated JSON early.
        """
        if not (0 <= index < len(self.programs)):
            raise IndexError(f"program index out of range: {index}")
        payload = {
            "kind": self.EXPORT_KIND_PROGRAM,
            "program": self.programs[index].to_dict(),
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)

    def export_all_json(self) -> str:
        """Serialize all programs + persistent globals as a bundle."""
        payload = {
            "kind": self.EXPORT_KIND_BUNDLE,
            "programs": [p.to_dict() for p in self.programs],
            "g_vars": dict(self.g_vars),
        }
        return json.dumps(payload, ensure_ascii=False, indent=2)

    def _replace_programs(self, new_progs: list[Program]) -> None:
        """Swap the whole program list, forgetting the old programs' runs
        (and the unparsed ones kept from the save)."""
        for old in self.programs:
            self._forget_program(old)
        self.programs = []
        self._unparsed_programs = []
        for p in new_progs:
            self.add_program(p)

    def import_program_json(self, text: str, replace: bool = False) -> str | None:
        """Import one program from JSON text. Returns error message or None.

        Accepts either the wrapped form (`{"kind": "...", "program": {...}}`)
        or a raw program dict, so quick paste-friendly export still works.
        `replace=False` appends it (a name clash is resolved by add_program:
        "Farm" -> "Farm (2)"); `replace=True` makes it the only program, the
        same thing Replace does with a bundle. Globals are left alone: a
        single program carries none.
        """
        data, err = _parse_json(text)
        if err:
            return err
        raw = None
        if isinstance(data, dict):
            if data.get("kind") == self.EXPORT_KIND_PROGRAM:
                raw = data.get("program")
            elif "name" in data and "body" in data:
                raw = data
        if not isinstance(raw, dict):
            return "not a program payload"
        try:
            p = Program.from_dict(raw)
        except _PROGRAM_BUILD_ERRORS as e:
            return f"could not build program: {e}"
        if replace:
            self._replace_programs([p])
        else:
            self.add_program(p)
        return None

    def import_all_json(self, text: str, replace: bool = True) -> str | None:
        """Import a bundle. `replace=True` overwrites the program list and
        g_vars; `False` appends programs and merges g_vars (existing keys
        win). Returns error message or None on success. Imported programs get
        unique names (add_program), within the bundle and against the programs kept.
        """
        data, err = _parse_json(text)
        if err:
            return err
        if not isinstance(data, dict) or data.get("kind") != self.EXPORT_KIND_BUNDLE:
            return "not a script bundle"
        progs_raw = data.get("programs", [])
        if not isinstance(progs_raw, list):
            return "bundle missing programs list"
        new_progs = []
        for raw in progs_raw:
            try:
                new_progs.append(Program.from_dict(raw))
            except _PROGRAM_BUILD_ERRORS as e:
                return f"could not build program: {e}"
        new_globals = data.get("g_vars", {}) or {}
        if not isinstance(new_globals, dict):
            return "bundle g_vars must be an object"
        if replace:
            self._replace_programs(new_progs)
            self.g_vars = dict(new_globals)
        else:
            for p in new_progs:
                self.add_program(p)
            for k, v in new_globals.items():
                self.g_vars.setdefault(k, v)
        return None

    def seed_examples_if_needed(self) -> bool:
        """Insert built-in example programs on first run.

        Idempotent via the `_examples_seeded` flag in g_vars (persisted in
        save). Returns True if anything was added — caller may want to
        save() right away so the flag survives a crash.
        """
        if self.g_vars.get(_SEEDED_FLAG):
            return False
        for tid in SEEDED_TEMPLATE_IDS:
            self.add_program(template_by_id(tid).factory())
        self.g_vars[_SEEDED_FLAG] = True
        return True
