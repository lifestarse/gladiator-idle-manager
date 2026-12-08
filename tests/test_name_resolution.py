# Build: 4
"""Catch NameErrors that would only fire at runtime (on actual Kivy
event) by walking every method's co_names and checking each global
lookup resolves in the defining module's namespace.

This is the test that would have caught the v1.9.11 regression where
`_roster_callbacks` was used in on_enter but not re-exported to the
split screen package.
"""
import builtins
import sys

from tests._bytecode import class_functions, global_loads, module_functions


_BUILTIN_NAMES = set(dir(builtins))


def _module_of(cls):
    return sys.modules.get(cls.__module__)


def _check_class(cls, allow_missing=()):
    """For every method defined directly on `cls`, verify every global
    lookup resolves in the defining module's namespace.
    """
    allow_missing = set(allow_missing)
    mod = _module_of(cls)
    if mod is None:
        return []
    mod_globals = set(vars(mod).keys())

    problems = []
    for method in class_functions(cls):
        for referenced in global_loads(method.__code__):
            if referenced in mod_globals or referenced in _BUILTIN_NAMES:
                continue
            if referenced in allow_missing:
                continue
            problems.append((method.__qualname__, referenced))
    return problems


def test_roster_screen_names_resolve():
    from game.screens.roster import RosterScreen
    # Walk every mixin class too
    bad = []
    for cls in RosterScreen.__mro__:
        if cls.__name__ == "RosterScreen" or cls.__name__.endswith("Mixin"):
            bad.extend(_check_class(cls))
    assert not bad, f"Unresolved globals in roster: {bad}"


def test_forge_screen_names_resolve():
    from game.screens.forge import ForgeScreen
    bad = []
    for cls in ForgeScreen.__mro__:
        if cls.__name__ == "ForgeScreen" or cls.__name__.endswith("Mixin"):
            bad.extend(_check_class(cls))
    assert not bad, f"Unresolved globals in forge: {bad}"


def test_engine_names_resolve():
    from game.engine import GameEngine
    bad = []
    for cls in GameEngine.__mro__:
        if cls.__name__ == "GameEngine" or cls.__name__.endswith("Mixin"):
            bad.extend(_check_class(cls))
    assert not bad, f"Unresolved globals in engine: {bad}"


def test_no_missing_class_attrs_from_splits():
    """Classes that went through the mixin-splitter sometimes lose their
    module-level / class-level `UPPER_CASE = ...` constants because the
    splitter only moved FunctionDefs. This test checks a curated list of
    well-known constants that MUST exist on the split classes.
    """
    from game.battle import BattleManager
    from game.engine import GameEngine

    expected = [
        (BattleManager, "MAX_SKIP_BATTLE_TURNS"),
        (BattleManager, "_SKILL_SUMMARY_KEYS"),
        (GameEngine,   "MAX_BATTLE_LOG_LINES"),
        (GameEngine,   "BATTLE_LOG_HEAD"),
        (GameEngine,   "BATTLE_LOG_TAIL"),
    ]
    missing = [(cls.__name__, attr) for (cls, attr) in expected if not hasattr(cls, attr)]
    assert not missing, f"Split classes missing class-level constants: {missing}"


def test_walker_sees_nested_code_and_wrapped_functions():
    """The gates below are only as good as the walker: a global read inside a
    comprehension, lambda, nested def, staticmethod or property must count,
    and so must one in a module-level function."""
    import types

    mod = types.ModuleType("walker_probe")
    exec(
        "class Probe:\n"
        "    def comp(self):\n"
        "        return [MISSING_COMP for _ in self]\n"
        "    @staticmethod\n"
        "    def static():\n"
        "        return MISSING_STATIC\n"
        "    @property\n"
        "    def prop(self):\n"
        "        return (lambda: MISSING_LAMBDA)()\n"
        "def top():\n"
        "    def callback():\n"
        "        return MISSING_NESTED\n"
        "    return callback\n",
        vars(mod),
    )
    seen = {name for func in module_functions(mod)
            for name in global_loads(func.__code__)}
    assert {"MISSING_COMP", "MISSING_STATIC", "MISSING_LAMBDA",
            "MISSING_NESTED"} <= seen


def test_cross_package_name_resolution():
    """Walk every submodule of every split package and flag any function
    (module-level, method, static/class method, property accessor, and the
    closures/lambdas/comprehensions nested in them) that does LOAD_GLOBAL on
    a name defined in a sibling submodule but not imported. A submodule that
    fails to import is a finding too, not something to step over.

    This is the test that would have caught the NavBar/NavButton/theme/etc.
    crashes that only fire on clock tick.
    """
    import os
    import importlib

    PKGS = [
        "game.widgets", "game.models", "game.iap", "game.app",
        "game.engine", "game.cloud_save", "game.leaderboard",
        "game.data_loader", "game.ui_helpers", "game.scripting",
        "game.battle", "game.passives",
        "game.screens.roster", "game.screens.forge", "game.screens.arena",
        "game.screens.lore", "game.screens.more",
        "game.ads", "game.remote_content",
    ]

    # Names we intentionally resolve via lazy-import-inside-function:
    LAZY_OK = {"NavBar", "NavButton"}

    issues = []
    for pkg_name in PKGS:
        try:
            pkg = importlib.import_module(pkg_name)
        except Exception as e:
            issues.append(f"{pkg_name}: import FAIL {e}")
            continue
        pkg_dir = os.path.dirname(pkg.__file__)

        defined_in = {}
        submods = []
        for fn in sorted(os.listdir(pkg_dir)):
            if not fn.endswith(".py") or fn.startswith("__"):
                continue
            try:
                mod = importlib.import_module(f"{pkg_name}.{fn[:-3]}")
            except Exception as e:  # any import failure is a finding here
                issues.append(f"{pkg_name}.{fn[:-3]}: import FAIL {e}")
                continue
            submods.append(mod)
            for name in vars(mod):
                defined_in.setdefault(name, []).append(fn[:-3])

        for mod in submods:
            mod_globals = set(vars(mod).keys())
            for func in module_functions(mod):
                for n in global_loads(func.__code__):
                    if n in mod_globals or n in _BUILTIN_NAMES:
                        continue
                    if n in LAZY_OK:
                        continue
                    if n in defined_in:
                        issues.append(
                            f"{mod.__name__}.{func.__qualname__} uses {n!r} "
                            f"(defined in sibling {defined_in[n]})"
                        )

    assert not issues, "Cross-package name-resolution issues:\n  " + "\n  ".join(issues)
