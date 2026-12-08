# Build: 1
"""Bytecode walkers shared by the name-resolution gates.

tests/test_name_resolution.py (split packages) and
tests/test_scripting_screen_helpers.py (game.screens.scripts) ask the same
question — "does every module-global this code reads exist in its module?" —
so they share one walker instead of two copies that drift apart.
"""
import dis
from types import CodeType, FunctionType

_GLOBAL_LOAD_OPS = ("LOAD_GLOBAL", "LOAD_NAME")


def global_loads(code):
    """Every module-global name ``code`` and its nested code objects read.

    Recursing into co_consts matters: on 3.11 lambdas, nested defs (the usual
    Kivy callback inside a method), comprehensions and generator expressions
    are separate code objects, and they resolve module globals exactly like
    their parent. LOAD_ATTR / LOAD_FAST / LOAD_DEREF are attribute access,
    locals and closure cells, so they are not module-global lookups.
    """
    for instr in dis.get_instructions(code):
        if instr.opname in _GLOBAL_LOAD_OPS:
            # Python 3.11+ encodes a "push NULL" flag in the name tuple.
            name = (instr.argval[1] if isinstance(instr.argval, tuple)
                    else instr.argval)
            if isinstance(name, str):
                yield name
    for const in code.co_consts:
        if isinstance(const, CodeType):
            yield from global_loads(const)


def _unwrap(obj):
    """Plain functions behind ``obj``: the function itself, the one wrapped
    by staticmethod/classmethod, or a property's accessors."""
    if isinstance(obj, FunctionType):
        # functools.wraps-style decorators (Kivy's mainthread among them)
        # leave the real body on __wrapped__; check both.
        return [obj] + _unwrap(getattr(obj, "__wrapped__", None))
    if isinstance(obj, (staticmethod, classmethod)):
        return _unwrap(obj.__func__)
    if isinstance(obj, property):
        return [fn for acc in (obj.fget, obj.fset, obj.fdel)
                for fn in _unwrap(acc)]
    return []


def class_functions(cls):
    """Every function defined directly on ``cls`` (methods, static/class
    methods, property accessors)."""
    for member in vars(cls).values():
        yield from _unwrap(member)


def module_functions(mod):
    """Every function whose code lives in ``mod``: module-level functions and
    the functions of classes defined there. Names re-exported from a sibling
    are skipped here and checked in the module that defines them."""
    for obj in list(vars(mod).values()):
        if isinstance(obj, type):
            if obj.__module__ != mod.__name__:
                continue
            candidates = class_functions(obj)
        else:
            candidates = _unwrap(obj)
        for fn in candidates:
            if fn.__module__ == mod.__name__:
                yield fn
