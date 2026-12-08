# Build: 4
"""Interpreter expression evaluators (`_eval_*`) — one method per Expression node."""
from __future__ import annotations

from . import ast_nodes as ast
from .builtins import BUILTIN_FIELDS, BUILTIN_ENGINE_FIELDS, BUILTIN_CALLS
from .errors import ScriptError

# Size caps on values arithmetic can produce. The interpreter's step limits
# count nodes, not the cost of an operation, so without these `x = x * x`
# doubles its bit length every iteration (freezing the thread long before any
# step limit) and `"a" * 10**9` allocates a gigabyte. The int cap is also what
# keeps a global JSON-serializable: Python 3.11 refuses to str() an int over
# 4300 digits, which used to make every later save() fail.
# 1024 bits = the range a float covers; far beyond any gold/stat value.
MAX_INT_BITS = 1024
MAX_STR_LEN = 10_000


def _check_value_size(value):
    """Raise ScriptError if an arithmetic result is over the size caps."""
    if isinstance(value, int) and not isinstance(value, bool):
        if value.bit_length() > MAX_INT_BITS:
            raise ScriptError(f"number too large (over {MAX_INT_BITS} bits)")
    elif isinstance(value, str) and len(value) > MAX_STR_LEN:
        raise ScriptError(f"text too long (over {MAX_STR_LEN} characters)")
    return value


def _check_repeat_size(lhs, rhs):
    """Pre-check `str * int` BEFORE Python allocates the result."""
    for text, count in ((lhs, rhs), (rhs, lhs)):
        if isinstance(text, str) and isinstance(count, int):
            if len(text) * max(0, count) > MAX_STR_LEN:
                raise ScriptError(
                    f"text too long (over {MAX_STR_LEN} characters)")


class _InterpreterEvalMixin:
    def _eval_Const(self, node: ast.Const):
        return node.value

    def _eval_LocalVar(self, node: ast.LocalVar):
        if node.name not in self.locals:
            raise ScriptError(f"local variable {node.name!r} is not defined")
        return self.locals[node.name]

    def _eval_GlobalVar(self, node: ast.GlobalVar):
        return self.g_vars.get(node.name, 0)

    def _eval_FighterField(self, node: ast.FighterField):
        fighter = self._eval(node.fighter)
        if fighter is None:
            return None
        accessor = BUILTIN_FIELDS.get(node.field_name)
        if accessor is None:
            raise ScriptError(f"unknown fighter field: {node.field_name!r}")
        try:
            with self._state_lock:
                return accessor(fighter)
        except Exception as e:
            raise ScriptError(f"reading fighter.{node.field_name} failed: {e}") from e

    def _eval_EngineField(self, node: ast.EngineField):
        accessor = BUILTIN_ENGINE_FIELDS.get(node.field_name)
        if accessor is None:
            raise ScriptError(f"unknown engine field: {node.field_name!r}")
        try:
            with self._state_lock:
                return accessor(self.engine)
        except Exception as e:
            raise ScriptError(f"reading engine.{node.field_name} failed: {e}") from e

    def _eval_BinOp(self, node: ast.BinOp):
        op = node.op
        if op == "and":
            return self._truthy(self._eval(node.lhs)) and self._truthy(self._eval(node.rhs))
        if op == "or":
            return self._truthy(self._eval(node.lhs)) or self._truthy(self._eval(node.rhs))
        lhs = self._eval(node.lhs)
        rhs = self._eval(node.rhs)
        try:
            if op == "+":  return _check_value_size(lhs + rhs)
            if op == "-":  return _check_value_size(lhs - rhs)
            if op == "*":
                _check_repeat_size(lhs, rhs)
                return _check_value_size(lhs * rhs)
            if op == "/":
                if rhs == 0: raise ScriptError("division by zero")
                return lhs / rhs
            if op == "%":
                if rhs == 0: raise ScriptError("modulo by zero")
                return lhs % rhs
            if op == "==": return lhs == rhs
            if op == "!=": return lhs != rhs
            if op == "<":  return lhs < rhs
            if op == "<=": return lhs <= rhs
            if op == ">":  return lhs > rhs
            if op == ">=": return lhs >= rhs
        except ScriptError:
            raise
        except Exception as e:
            raise ScriptError(f"binary {op} failed: {e}") from e
        raise ScriptError(f"unknown binary op: {op}")

    def _eval_UnaryOp(self, node: ast.UnaryOp):
        v = self._eval(node.operand)
        if node.op == "not": return not self._truthy(v)
        if node.op == "-":   return -v
        raise ScriptError(f"unknown unary op: {node.op}")

    def _eval_Call(self, node: ast.Call):
        fn = BUILTIN_CALLS.get(node.name)
        if fn is None:
            raise ScriptError(f"unknown call: {node.name!r}")
        args = [self._eval(a) for a in node.args]
        try:
            return fn(args)
        except ScriptError:
            raise
        except Exception as e:
            raise ScriptError(f"call {node.name!r} failed: {e}") from e
