# Build: 11
"""ScriptManager — owns the program list, persistent globals, trigger dispatch.

Responsibilities:
- Hold list[Program] with unique names (see ``unique_program_name``).
- Hold persistent g_vars dict (survives save/load).
- Dispatch on_battle_end / on_tick / on_demand.
- Track per-program tick accumulators (for on_tick scheduling).
- Catch any ScriptError per-program; one bad program does not block others.
- Track ``last_runs`` (last timestamp + actions fired + error) for the UI's
  "Run log" panel so the user can see whether each program is doing anything.
- to_dict / from_dict for save migration.

Split into sibling mixins: sync runs + RunStats in managerrunmixin.py,
background force-run in managerasyncmixin.py, save/import-export/seeding
in managerpersistmixin.py. This module composes them and keeps __init__.
"""
from __future__ import annotations
import threading
from typing import Any

from .ast_nodes import Program
from .managerrunmixin import _ManagerRunMixin, RunStats  # noqa: F401
from .managerasyncmixin import _ManagerAsyncMixin
from .managerpersistmixin import _ManagerPersistMixin, _SEEDED_FLAG  # noqa: F401


# Marker word placed in the parenthesised suffix of a duplicated program's
# name ("Farm" -> "Farm (copy)" -> "Farm (copy 2)").
COPY_MARKER = "copy"


class ScriptManager(_ManagerRunMixin, _ManagerAsyncMixin, _ManagerPersistMixin):
    def __init__(self):
        self.programs: list[Program] = []
        self.g_vars: dict[str, Any] = {}
        # accumulated seconds since last fire, keyed by _program_key (the
        # program's runtime uid, so a rename keeps the accumulator).
        self._tick_accum: dict[int, float] = {}
        # last error message per program (for UI display); not persisted.
        self.last_errors: dict[int, str] = {}
        # last RunStats per program (UI "Run log" panel); not persisted.
        # Keyed by the same _program_key as last_errors so they line up.
        self.last_runs: dict[int, RunStats] = {}
        # Async force-run state. Only one background script can run at a
        # time — sharing engine state across two concurrent interpreters
        # would race horribly on every gold/HP/inventory mutation.
        self._async_thread: threading.Thread | None = None
        # The Program object the background run belongs to. Identity, not the
        # name: the editor renames programs while they run.
        self._async_program: Program | None = None
        self._cancel_flag = threading.Event()
        # Raw program dicts from the save that this build could not parse
        # (e.g. written by a newer build). Not shown or run; to_dict writes
        # them back so they survive until a build that understands them.
        self._unparsed_programs: list[dict] = []

    # ---------- naming ----------

    def unique_program_name(self, base: str, *, marker: str = "",
                            exclude: Program | None = None) -> str:
        """Return ``base`` decorated so no *other* program carries that name.

        Names are how the player tells programs apart on the list, in the run
        log and in exports, and ``run_on_demand`` addresses programs by name.
        (The run bookkeeping is keyed by ``Program.uid``, not by name.) The
        invariant belongs to the list, not to any single caller — every entry
        point that adds, imports or renames a program goes through this method
        or through ``add_program`` / ``rename_program``.

        ``marker`` is an optional word for the parenthesised suffix:
        ``marker="copy"`` yields "Farm (copy)", "Farm (copy 2)", ...; the empty
        default yields "Farm", "Farm (2)", ... ``exclude`` is the program being
        renamed, so keeping its own name is not treated as a collision.
        """
        taken = {p.name for p in self.programs if p is not exclude}
        candidate = f"{base} ({marker})" if marker else base
        n = 1
        while candidate in taken:
            n += 1
            candidate = f"{base} ({marker} {n})" if marker else f"{base} ({n})"
        return candidate

    def rename_program(self, p: Program, new_name: str) -> str:
        """Rename ``p`` and return the name actually applied.

        A blank ``new_name`` keeps the current one. Idempotent: re-applying a
        program's own name is not a collision with itself.
        """
        candidate = (new_name or "").strip() or p.name
        p.name = self.unique_program_name(candidate, exclude=p)
        return p.name

    # ---------- mutation ----------

    def add_program(self, p: Program) -> None:
        """Append ``p``, renaming it when its name is already taken."""
        p.name = self.unique_program_name(p.name, exclude=p)
        self.programs.append(p)

    def remove_program(self, index: int) -> None:
        if 0 <= index < len(self.programs):
            self._forget_program(self.programs.pop(index))

    def has_program(self, p: Program) -> bool:
        """Whether this exact Program object is in the list.

        Identity, not ``in``: Program is a dataclass, so ``in`` compares
        content and would accept a deleted program that has an equal twin.
        """
        return any(x is p for x in self.programs)

    def _forget_program(self, p: Program) -> None:
        """Drop the bookkeeping of a program that left the list, and stop its
        background run — nothing else can: Stop lives in that program's
        editor, which no longer opens."""
        key = self._program_key(p)
        self._tick_accum.pop(key, None)
        self.last_errors.pop(key, None)
        self.last_runs.pop(key, None)
        if self.async_running_program() is p:
            self.cancel_async()

    def move_program(self, index: int, delta: int) -> None:
        new = index + delta
        if 0 <= index < len(self.programs) and 0 <= new < len(self.programs):
            self.programs[index], self.programs[new] = self.programs[new], self.programs[index]

    def reset_globals(self) -> None:
        self.g_vars.clear()
