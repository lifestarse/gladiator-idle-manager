# Build: 5
"""Inline-editable cells for the Scratch-style script editor.

The whole point of this module is to KILL the popup chain. Before, editing a
single condition was:
    tap card -> popup "Edit block" -> button "Edit cond" -> popup "Edit expr"
    -> select category -> save -> save -> save  (5 taps)

After, expressions edit IN-PLACE: tap a pill -> picker expands right under it
-> pick value -> picker collapses. One tap per change.

Public widgets:
    ExpressionCell    — one Expression node (atomic OR compound)
    EnumPicker        — short list of localized choices (slot/class/source/...)
    TriggerPicker     — Trigger.ALL with localized labels
    BlockCard         — one Statement node with all its parameters inline
"""
from __future__ import annotations

from ._screen_imports import *  # noqa: F401,F403
from game.scripting.ast_nodes import (
    Statement, Expression,
    If, While, ForEach, Assign, Action, Break, Continue,
    BinOp, UnaryOp, Const, LocalVar, GlobalVar,
    FighterField, EngineField, Call,
    BIN_OPS, UNARY_OPS, ITERABLE_SOURCES, WRITABLE_FIGHTER_FIELDS,
    GLOBAL_VAR_PATTERN,
)
from game.scripting.builtins import (
    BUILTIN_FIELDS, BUILTIN_ENGINE_FIELDS, BUILTIN_CALLS, BUILTIN_CALL_ARITY,
    BUILTIN_ACTIONS,
)
from game.scripting import labels as L
from .blocks import expr_str, summarize, default_writable_fighter_field


# ---------- enum / source / trigger pickers ----------

class EnumPicker(BoxLayout):
    """Single-select horizontal picker for a small enum (~3-6 options).

    Each option is rendered as a pill — the current value's pill is highlighted.
    Tapping a pill commits immediately via the on_pick callback. No popup,
    no spinner — at this scale the row of pills is faster than a dropdown and
    keeps the surrounding context visible.

    ``_render`` is the ONLY source of pill text and it runs again on every
    pick, so a caller that patches ``child.text`` from outside loses its
    labels on the first tap. Options whose captions are symbols rather than
    words ("123", '"abc"') pass ``translate=False`` and put the literal
    caption in ``label_map``.
    """

    def __init__(self, options: tuple[str, ...], label_map: dict[str, str],
                 current: str | None, on_pick: Callable[[str], None],
                 *, translate: bool = True, **kw):
        """``current=None`` highlights nothing — for a value outside
        ``options``, so that every pill, the first one included, is a real
        change the tap writes through ``on_pick``."""
        super().__init__(orientation="horizontal", size_hint_y=None,
                          height=dp(32), spacing=dp(4), **kw)
        self._options = options
        self._label_map = label_map
        self._current = current
        self._on_pick = on_pick
        self._translate = translate
        self._render()

    @property
    def current(self) -> str | None:
        """The option currently selected, or None."""
        return self._current

    def _label_for(self, opt: str) -> str:
        label = self._label_map.get(opt, opt)
        return t(label) if self._translate else label

    def _render(self):
        self.clear_widgets()
        for opt in self._options:
            is_cur = (opt == self._current)
            color = ACCENT_GOLD if is_cur else BTN_PRIMARY
            self.add_widget(_btn(
                self._label_for(opt),
                lambda o=opt: self._pick(o),
                color=color, h=28,
            ))

    def _pick(self, opt: str):
        if opt == self._current:
            return
        self._current = opt
        self._render()
        self._on_pick(opt)


class TriggerPicker(BoxLayout):
    """Three-option picker for Trigger.ON_BATTLE_END / ON_TICK / ON_DEMAND."""

    def __init__(self, current: str, on_pick: Callable[[str], None], **kw):
        super().__init__(orientation="horizontal", size_hint_y=None,
                          height=dp(34), spacing=dp(4), **kw)
        self._current = current
        self._on_pick = on_pick
        self._render()

    def _render(self):
        self.clear_widgets()
        for trig in L.TRIGGER_ORDER:
            color = ACCENT_GOLD if trig == self._current else BTN_PRIMARY
            self.add_widget(_btn(
                t(L.TRIGGER_LABELS[trig]),
                lambda x=trig: self._pick(x),
                color=color, h=30,
            ))

    def _pick(self, trig: str):
        if trig == self._current:
            return
        self._current = trig
        self._render()
        self._on_pick(trig)


# ---------- expression cell ----------

# Fixed pill widths (dp). The operator pill is pinned so its label is never
# squeezed by a long operand next to it; the filter and "+ arg" handles are
# pinned so they read as handles rather than as full-width rows.
OP_PILL_W = 50
FILTER_BTN_W = 140
ADD_ARG_BTN_W = 140
ICON_BTN_W = 28
# Height (dp) of the "Done" button closing a picker category body.
DONE_BTN_H = 30

# Literal captions for the constant-type picker. These are symbols, not
# words — they read the same in every locale, so they bypass t() via
# EnumPicker(translate=False) instead of carrying nine identical JSON entries.
# ASCII only: the pills render in PixelFont, which has no ✓/✗ (they drew as
# "?/?"). T/F matches the True/False the value field shows for a bool.
CONST_TYPE_LABELS: dict[str, str] = {
    "int":  "123",
    "bool": "T/F",
    "str":  '"abc"',
}

# What a picker category body shows when the expression is not of its kind
# yet. Shown, not written: nothing is committed until the user changes an
# input or taps Done.
LOCAL_VAR_DEFAULT = "f"
GLOBAL_VAR_DEFAULT = "counter"
ENGINE_FIELD_DEFAULT = "gold"
FIGHTER_FIELD_DEFAULT = "hp"
# abs, not len: the default argument is Const(0), and len(0) fails at runtime
# (the language has no list values; len only fits strings).
CALL_DEFAULT = "abs"
CONST_TYPE_ORDER = ("int", "bool", "str")

# Categories shown in the expression picker. Order matches the picker rows.
EXPR_CATS: tuple[tuple[str, str], ...] = (
    ("value",          "scr_expr_cat_value"),
    ("var_local",      "scr_expr_cat_var_local"),
    ("var_global",     "scr_expr_cat_var_global"),
    ("field_fighter",  "scr_expr_cat_field_fighter"),
    ("field_engine",   "scr_expr_cat_field_engine"),
    ("op",             "scr_expr_cat_op"),
    ("call",           "scr_expr_cat_call"),
)


def _guess_category(expr) -> str:
    """Best-effort initial picker tab based on current expression type."""
    if isinstance(expr, Const):        return "value"
    if isinstance(expr, LocalVar):     return "var_local"
    if isinstance(expr, GlobalVar):    return "var_global"
    if isinstance(expr, EngineField):  return "field_engine"
    if isinstance(expr, FighterField): return "field_fighter"
    if isinstance(expr, BinOp):        return "op"
    if isinstance(expr, UnaryOp):      return "op"
    if isinstance(expr, Call):         return "call"
    return "value"


class ExpressionCell(BoxLayout):
    """Inline expression editor. See module docstring."""

    def __init__(self, expr: Expression, on_change: Callable[[Expression], None],
                 *, allow_op: bool = True, boolean_context: bool = False, **kw):
        """
        :param expr:       initial expression
        :param on_change:  called every time the expression is replaced
        :param allow_op:   if False, picker hides the "BinOp/UnaryOp" tab.
                           Useful when the cell is itself an operand of an
                           op (prevents the user from nesting "a > b > c"
                           which can't parse).
        :param boolean_context: the expression is a condition (IF / WHILE
                           condition, FOR filter). Only there does picking a
                           numeric field produce `field >= 0` ready to edit;
                           a SET value or an action argument needs the field
                           itself, and wrapping it there turned
                           `SET x := Gold` into `x := (Gold >= 0)`.
        """
        super().__init__(orientation="vertical", size_hint_y=None,
                          spacing=dp(2), **kw)
        self.bind(minimum_height=self.setter("height"))
        self._expr = expr
        self._on_change = on_change
        self._allow_op = allow_op
        self._boolean_context = boolean_context
        self._open = False
        self._render_collapsed()

    # ---------- external API ----------

    @property
    def expr(self) -> Expression:
        return self._expr

    def _commit(self, new_expr: Expression):
        self._expr = new_expr
        self._on_change(new_expr)
        # Stay open if compound (so user can keep editing operands), collapse
        # if atomic (no further sub-editing needed at this level).
        if isinstance(new_expr, (BinOp, UnaryOp)):
            self._render_compound()
            self._open = False
        else:
            self._render_collapsed()
            self._open = False

    # ---------- rendering ----------

    def _render_collapsed(self):
        self.clear_widgets()
        if isinstance(self._expr, (BinOp, UnaryOp)):
            self._render_compound()
            return
        pill = _btn(expr_str(self._expr),
                    on_press=self._toggle_picker,
                    color=BTN_PRIMARY, h=32)
        self.add_widget(pill)

    def _render_compound(self):
        """Render BinOp / UnaryOp as a horizontal row of sub-cells.

        Layout discipline (was a mess before, sub-cells overflowed):

            BinOp:    [ lhs    ] [op] [ rhs    ] [×]
                       flex 1    50dp  flex 1    24dp
            UnaryOp:  [op] [ operand            ] [×]
                       50dp  flex 1               24dp

        The operator pill has a fixed width so its label never gets squeezed.
        The unwrap "×" is also fixed but smaller — it's a recovery handle
        (drop the operator wrapper, keep the operand), not a primary action,
        so we don't want it competing with the op for tap-target space.

        The row's height follows its tallest child: an operand sub-cell
        grows by its whole picker when the user opens it, and a fixed-height
        row left that picker drawn over the widgets above it, outside the
        scroll view's content height. Every child is pinned to the row's top
        so the pills stay level with the open picker's header.
        """
        self.clear_widgets()
        row = BoxLayout(orientation="horizontal", size_hint_y=None,
                        spacing=dp(4))
        row.bind(minimum_height=row.setter("height"))
        top = {"top": 1}

        if isinstance(self._expr, BinOp):
            row.add_widget(ExpressionCell(
                self._expr.lhs,
                lambda new: self._update_binop_lhs(new),
                allow_op=False, size_hint_x=1, pos_hint=top,
            ))
            op_pill = _btn(
                t(L.OP_LABELS.get(self._expr.op, self._expr.op)),
                on_press=self._open_op_picker,
                color=ACCENT_GOLD, w=OP_PILL_W, h=32,
            )
            op_pill.pos_hint = top
            row.add_widget(op_pill)
            row.add_widget(ExpressionCell(
                self._expr.rhs,
                lambda new: self._update_binop_rhs(new),
                allow_op=False, size_hint_x=1, pos_hint=top,
            ))
        elif isinstance(self._expr, UnaryOp):
            op_pill = _btn(
                t(L.UNARY_OP_LABELS.get(self._expr.op, self._expr.op)),
                on_press=self._open_op_picker,
                color=ACCENT_GOLD, w=OP_PILL_W, h=32,
            )
            op_pill.pos_hint = top
            row.add_widget(op_pill)
            row.add_widget(ExpressionCell(
                self._expr.operand,
                lambda new: self._update_unary_operand(new),
                allow_op=False, size_hint_x=1, pos_hint=top,
            ))

        # Single unwrap "×" — collapses the operator, keeps the lhs (BinOp)
        # or the operand (UnaryOp). One handle per compound, not the two-
        # button cluster that confused users in the previous build.
        # PNG icon (PixelFont can't render the × glyph).
        unwrap = MinimalButton(
            text="", icon_source="icons/ic_close.png",
            size_hint_y=None, height=dp(ICON_BTN_W),
            size_hint_x=None, width=dp(ICON_BTN_W),
            btn_color=ACCENT_RED, text_color=TEXT_PRIMARY,
            pos_hint=top,
        )
        # Resolve the kept operand at TAP time, not render time: operand
        # sub-cells replace self._expr without re-rendering this row, so a
        # snapshot taken here would silently revert the user's last edit.
        unwrap.bind(on_release=lambda *_: self._commit(
            self._expr.lhs if isinstance(self._expr, BinOp)
            else self._expr.operand))
        row.add_widget(unwrap)
        self.add_widget(row)

    def _update_binop_lhs(self, new_lhs):
        self._expr = BinOp(self._expr.op, new_lhs, self._expr.rhs)
        self._on_change(self._expr)

    def _update_binop_rhs(self, new_rhs):
        self._expr = BinOp(self._expr.op, self._expr.lhs, new_rhs)
        self._on_change(self._expr)

    def _update_unary_operand(self, new_op):
        self._expr = UnaryOp(self._expr.op, new_op)
        self._on_change(self._expr)

    # ---------- picker ----------

    def _toggle_picker(self):
        if self._open:
            self._render_collapsed()
            self._open = False
            return
        self._open = True
        self.clear_widgets()

        # Compact header — one row: [current value text] [× close]
        # The label is read-only; the close icon explicitly collapses the
        # picker. Previously the header itself was a tappable pill that
        # duplicated the picker body's selection — visually noisy and
        # users tried clicking it to "open something" when it actually
        # closed the editor.
        header = BoxLayout(orientation="horizontal", size_hint_y=None,
                            height=dp(32), spacing=dp(4))
        header_lbl = Label(
            text=expr_str(self._expr), size_hint_x=1,
            font_size="12sp", color=TEXT_PRIMARY, bold=True,
            halign="left", valign="middle",
        )
        _bind_wrap(header_lbl)
        header.add_widget(header_lbl)
        close = MinimalButton(
            text="", icon_source="icons/ic_close.png",
            size_hint_x=None, width=dp(36),
            size_hint_y=None, height=dp(30),
            btn_color=BTN_PRIMARY, text_color=TEXT_PRIMARY,
        )
        close.bind(on_release=lambda *_: self._toggle_picker())
        header.add_widget(close)
        self.add_widget(header)

        # Category — single Spinner instead of 3 rows of 7 buttons. Same
        # information density, ~80px less vertical space, no confusion
        # about which button is "selected".
        cats = [c for c in EXPR_CATS if self._allow_op or c[0] != "op"]
        cat_labels = [t(ckey) for _cid, ckey in cats]
        # Best-guess initial category — same logic as before.
        initial_cid = _guess_category(self._expr)
        initial_label = t(dict(cats).get(initial_cid, cats[0][1]))
        self._cat_label_to_id = {t(ckey): cid for cid, ckey in cats}
        cat_spinner = Spinner(
            text=initial_label,
            values=cat_labels,
            size_hint_y=None, height=dp(36),
            font_size="12sp",
        )
        cat_spinner.bind(text=lambda _sp, val: self._show_category(
            self._cat_label_to_id.get(val, initial_cid)))
        self.add_widget(cat_spinner)

        # Category-specific body
        self._body = BoxLayout(orientation="vertical", size_hint_y=None,
                                spacing=dp(4), padding=[dp(4), dp(4)])
        self._body.bind(minimum_height=self._body.setter("height"))
        _bg(self._body, PICKER_BG)
        self.add_widget(self._body)
        self._show_category(initial_cid)

    def _open_op_picker(self):
        """Replace the picker body with an operator chooser. Mutates self._expr's
        op field directly when the user picks a new one."""
        self._open = True
        self.clear_widgets()
        self.add_widget(_btn(
            expr_str(self._expr), on_press=self._render_compound,
            color=PILL_BG_HOT, h=32,
        ))
        body = BoxLayout(orientation="vertical", size_hint_y=None, spacing=dp(2))
        body.bind(minimum_height=body.setter("height"))
        _bg(body, PICKER_BG)
        if isinstance(self._expr, BinOp):
            body.add_widget(_section_label(t("scr_pick_op")))
            ops_grid = BoxLayout(orientation="vertical", size_hint_y=None,
                                  spacing=dp(2))
            ops_grid.bind(minimum_height=ops_grid.setter("height"))
            current_row = BoxLayout(orientation="horizontal",
                                     size_hint_y=None, height=dp(30),
                                     spacing=dp(2))
            for i, op in enumerate(L.OP_ORDER):
                color = ACCENT_GOLD if op == self._expr.op else BTN_PRIMARY
                current_row.add_widget(_btn(
                    t(L.OP_LABELS[op]),
                    on_press=lambda o=op: self._set_binop_op(o),
                    color=color, h=28,
                ))
                if (i + 1) % 5 == 0:
                    ops_grid.add_widget(current_row)
                    current_row = BoxLayout(orientation="horizontal",
                                             size_hint_y=None, height=dp(30),
                                             spacing=dp(2))
            ops_grid.add_widget(current_row)
            body.add_widget(ops_grid)
        elif isinstance(self._expr, UnaryOp):
            body.add_widget(_section_label(t("scr_pick_op")))
            row = BoxLayout(orientation="horizontal", size_hint_y=None,
                             height=dp(30), spacing=dp(2))
            for op in ("not", "-"):
                color = ACCENT_GOLD if op == self._expr.op else BTN_PRIMARY
                row.add_widget(_btn(
                    t(L.UNARY_OP_LABELS[op]),
                    on_press=lambda o=op: self._set_unary_op(o),
                    color=color, h=28,
                ))
            body.add_widget(row)
        self.add_widget(body)

    def _set_binop_op(self, op: str):
        if op not in BIN_OPS:
            return
        self._expr = BinOp(op, self._expr.lhs, self._expr.rhs)
        self._on_change(self._expr)
        self._render_compound()

    def _set_unary_op(self, op: str):
        if op not in UNARY_OPS:
            return
        self._expr = UnaryOp(op, self._expr.operand)
        self._on_change(self._expr)
        self._render_compound()

    # ---------- per-category bodies ----------
    #
    # Opening a category only SHOWS its body. Every body used to write its
    # default the moment it was built, so leafing through the category
    # spinner replaced the expression with each category's default (and, in a
    # condition, wrapped a field into a comparison that collapsed the picker
    # before its field spinner could be used). Now an input the user changes
    # writes, and "Done" writes what the body shows as it is.

    def _show_category(self, cat: str):
        self._body.clear_widgets()
        if cat == "value":
            self._cat_value()
        elif cat == "var_local":
            self._cat_var(local=True)
        elif cat == "var_global":
            self._cat_var(local=False)
        elif cat == "field_engine":
            self._cat_field_engine()
        elif cat == "field_fighter":
            self._cat_field_fighter()
        elif cat == "op":
            self._cat_op()
        elif cat == "call":
            self._cat_call()

    def _add_done_button(self, build: Callable[[], Expression | None]):
        """Close the body with a "Done" button committing `build()`.

        `build` returns the node the body currently shows, or None when its
        inputs don't form a valid one yet (the button then does nothing).
        """
        def _done():
            node = build()
            if node is not None:
                self._commit(node)
        self._body.add_widget(_btn(t("scr_inline_done"), on_press=_done,
                                   color=ACCENT_GOLD, h=DONE_BTN_H))

    def _comparison_ready(self, field: Expression, field_name: str,
                          numeric_fields) -> Expression:
        """A picked field, as the expression the cell should hold.

        In a condition a bare numeric field is never what the user means, so
        it arrives as `field >= 0` ready to be edited into e.g.
        `Gold >= 1000`. Anywhere else the field stays bare. Boolean fields
        (alive, has_weapon, is_active) stay bare everywhere — `if f.alive:`
        is the natural form for those.
        """
        if self._boolean_context and field_name in numeric_fields:
            return BinOp(">=", field, Const(0))
        return field

    def _cat_value(self):
        cur_val = getattr(self._expr, "value", 0) if isinstance(self._expr, Const) else 0
        # Type pills. bool before int: bool IS an int in Python, so testing
        # int first would classify True as an integer.
        type_pick = EnumPicker(
            options=CONST_TYPE_ORDER,
            label_map=CONST_TYPE_LABELS,
            current=("bool" if isinstance(cur_val, bool)
                     else "int" if isinstance(cur_val, int)
                     else "str"),
            on_pick=lambda t_: self._value_change(type_=t_),
            translate=False,
        )
        self._body.add_widget(_section_label(t("scr_expr_type")))
        self._body.add_widget(type_pick)
        # Value text field
        self._body.add_widget(_section_label(t("scr_pick_value")))
        ti = TextInput(text=str(cur_val), multiline=False,
                        size_hint_y=None, height=dp(36))
        ti.bind(text=lambda *_: self._value_change(text=ti.text))
        self._body.add_widget(ti)
        self._value_text = ti
        self._value_type = type_pick.current
        self._add_done_button(lambda: self._const_from_inputs(ti.text))

    def _const_from_inputs(self, text: str) -> Const | None:
        """The Const the value body's type + text describe, or None while
        the text is not a valid value of that type yet."""
        try:
            if self._value_type == "int":
                v = int(text) if text.strip() else 0
            elif self._value_type == "bool":
                v = text.strip().lower() in ("true", "1", "yes", "y", "✓")
            else:
                v = text
            return Const(v)
        except (ValueError, TypeError):
            return None

    def _value_change(self, type_: str | None = None, text: str | None = None):
        if type_ is not None:
            self._value_type = type_
        if text is None:
            text = self._value_text.text if hasattr(self, "_value_text") else ""
        node = self._const_from_inputs(text)
        if node is None:
            return  # silent — user is still typing
        self._expr = node
        self._on_change(self._expr)

    def _cat_var(self, *, local: bool):
        default = LOCAL_VAR_DEFAULT if local else GLOBAL_VAR_DEFAULT
        cur = (self._expr.name if isinstance(self._expr, (LocalVar, GlobalVar))
               else default)
        self._body.add_widget(_section_label(t("scr_expr_local_name")
                                              if local else t("scr_expr_global_name")))
        ti = TextInput(text=cur, multiline=False, size_hint_y=None, height=dp(36))

        def _node() -> Expression | None:
            name = ti.text.strip() or default
            try:
                return LocalVar(name) if local else GlobalVar(name)
            except ValueError:
                return None  # not a valid global name (yet)

        def _typed(*_):
            node = _node()
            if node is not None:
                self._expr = node
                self._on_change(self._expr)
        ti.bind(text=_typed)
        self._body.add_widget(ti)
        self._add_done_button(_node)

    def _cat_field_engine(self):
        cur = (self._expr.field_name if isinstance(self._expr, EngineField)
               else ENGINE_FIELD_DEFAULT)
        self._body.add_widget(_section_label(t("scr_pick_field")))
        opts = sorted(BUILTIN_ENGINE_FIELDS)
        loc_to_int = {t(L.ENGINE_FIELD_LABELS.get(o, o)): o for o in opts}
        cur_label = t(L.ENGINE_FIELD_LABELS.get(cur, cur))
        sp = Spinner(text=cur_label, values=sorted(loc_to_int.keys()),
                     size_hint_y=None, height=dp(36))

        def _node() -> Expression:
            internal = loc_to_int.get(sp.text, cur)
            return self._comparison_ready(
                EngineField(internal), internal, L.NUMERIC_ENGINE_FIELDS)
        sp.bind(text=lambda *_: self._commit(_node()))
        self._body.add_widget(sp)
        self._add_done_button(_node)

    def _cat_field_fighter(self):
        cur_var = LOCAL_VAR_DEFAULT
        cur_field = FIGHTER_FIELD_DEFAULT
        if isinstance(self._expr, FighterField):
            if isinstance(self._expr.fighter, LocalVar):
                cur_var = self._expr.fighter.name
            cur_field = self._expr.field_name
        self._body.add_widget(_section_label(t("scr_expr_fighter_var")))
        ti_var = TextInput(text=cur_var, multiline=False, size_hint_y=None, height=dp(36),
                            hint_text=t("scr_expr_fighter_hint"))
        self._body.add_widget(ti_var)
        self._body.add_widget(_section_label(t("scr_pick_field")))
        opts = sorted(BUILTIN_FIELDS.keys())
        loc_to_int = {t(L.FIGHTER_FIELD_LABELS.get(o, o)): o for o in opts}
        cur_label = t(L.FIGHTER_FIELD_LABELS.get(cur_field, cur_field))
        sp = Spinner(text=cur_label, values=sorted(loc_to_int.keys()),
                     size_hint_y=None, height=dp(36))

        def _field() -> tuple[FighterField, str]:
            name = ti_var.text.strip() or LOCAL_VAR_DEFAULT
            internal = loc_to_int.get(sp.text, cur_field)
            return FighterField(LocalVar(name), internal), internal

        def _node() -> Expression:
            field, internal = _field()
            return self._comparison_ready(field, internal,
                                          L.NUMERIC_FIGHTER_FIELDS)

        def _typed(*_):
            # Typing the fighter variable writes the bare field and keeps the
            # picker open: wrapping (and so collapsing) on the first
            # keystroke would take the input away mid-word. The comparison
            # wrap comes with the field pick or Done.
            self._expr = _field()[0]
            self._on_change(self._expr)
        ti_var.bind(text=_typed)
        sp.bind(text=lambda *_: self._commit(_node()))
        self._body.add_widget(sp)
        self._add_done_button(_node)

    def _cat_op(self):
        """Wrap current expression in a BinOp (or pick a unary)."""
        # Two buttons: "compare/calc (binary)" and "negate (unary)".
        msg = _section_label(t("scr_pick_op"))
        self._body.add_widget(msg)
        row = BoxLayout(orientation="horizontal", size_hint_y=None,
                         height=dp(36), spacing=dp(4))
        row.add_widget(_btn(
            "a " + t(L.OP_LABELS[">="]) + " b",
            on_press=lambda: self._wrap_binop(">="),
            color=ACCENT_GOLD, h=32,
        ))
        row.add_widget(_btn(
            t(L.UNARY_OP_LABELS["not"]) + " a",
            on_press=lambda: self._wrap_unary("not"),
            color=ACCENT_GOLD, h=32,
        ))
        self._body.add_widget(row)

    def _wrap_binop(self, op: str):
        # Use current expr as lhs, Const(0) as rhs by default.
        self._commit(BinOp(op, self._expr, Const(0)))

    def _wrap_unary(self, op: str):
        self._commit(UnaryOp(op, self._expr))

    # ----- function call -----
    #
    # The body edits a draft Call: the cell's own expression when it already
    # is one, otherwise a default that is only written once the user changes
    # something (function, an argument, the argument count) or taps Done.

    def _cat_call(self):
        if isinstance(self._expr, Call):
            self._call_draft = self._expr
        else:
            self._call_draft = Call(CALL_DEFAULT, _fit_call_args(CALL_DEFAULT, []))
        self._body.add_widget(_section_label(t("scr_expr_func")))
        opts = sorted(BUILTIN_CALLS.keys())
        loc_to_int = {t(L.CALL_LABELS.get(o, o)): o for o in opts}
        cur_name = self._call_draft.name
        sp = Spinner(text=t(L.CALL_LABELS.get(cur_name, cur_name)),
                     values=sorted(loc_to_int.keys()),
                     size_hint_y=None, height=dp(36))

        def _pick(*_):
            name = loc_to_int.get(sp.text, self._call_draft.name)
            # Arguments carry over, trimmed / padded to the new function's
            # arity — min(a, b, c) switched to abs keeps a, not three args
            # abs() refuses at runtime.
            self._set_call(Call(name, _fit_call_args(name, self._call_draft.args)))
            self._render_call_args()
        sp.bind(text=_pick)
        self._body.add_widget(sp)
        self._body.add_widget(_section_label(t("scr_expr_args")))
        self._call_args_box = BoxLayout(orientation="vertical",
                                        size_hint_y=None, spacing=dp(2))
        self._call_args_box.bind(
            minimum_height=self._call_args_box.setter("height"))
        self._body.add_widget(self._call_args_box)
        self._render_call_args()
        self._add_done_button(lambda: self._call_draft)

    def _render_call_args(self):
        """One sub-cell per argument, a remove handle while the function
        takes fewer, and "+ arg" while it takes more."""
        box = self._call_args_box
        box.clear_widgets()
        call = self._call_draft
        lo, hi = _call_arity(call.name)
        for i, a in enumerate(call.args):
            row = BoxLayout(orientation="horizontal", size_hint_y=None,
                            spacing=dp(4))
            row.bind(minimum_height=row.setter("height"))
            row.add_widget(ExpressionCell(
                a,
                lambda new, idx=i: self._update_call_arg(idx, new),
                allow_op=False, size_hint_x=1, pos_hint={"top": 1},
            ))
            if len(call.args) > lo:
                remove = MinimalButton(
                    text="", icon_source="icons/ic_close.png",
                    size_hint_y=None, height=dp(ICON_BTN_W),
                    size_hint_x=None, width=dp(ICON_BTN_W),
                    btn_color=ACCENT_RED, text_color=TEXT_PRIMARY,
                    pos_hint={"top": 1},
                )
                remove.bind(on_release=lambda *_, idx=i: self._call_remove_arg(idx))
                row.add_widget(remove)
            box.add_widget(row)
        if hi is None or len(call.args) < hi:
            box.add_widget(_btn(
                "+ " + t("scr_block_arg"), on_press=self._call_add_arg,
                color=BTN_PRIMARY, w=ADD_ARG_BTN_W, h=28,
            ))

    def _set_call(self, call: Call):
        self._call_draft = call
        self._expr = call
        self._on_change(call)

    def _update_call_arg(self, idx: int, new):
        args = list(self._call_draft.args)
        if 0 <= idx < len(args):
            args[idx] = new
            self._set_call(Call(self._call_draft.name, args))

    def _call_add_arg(self):
        _lo, hi = _call_arity(self._call_draft.name)
        if hi is not None and len(self._call_draft.args) >= hi:
            return
        self._set_call(Call(self._call_draft.name,
                            list(self._call_draft.args) + [Const(0)]))
        self._render_call_args()

    def _call_remove_arg(self, idx: int):
        args = list(self._call_draft.args)
        if 0 <= idx < len(args):
            args.pop(idx)
            self._set_call(Call(self._call_draft.name, args))
            self._render_call_args()


def _call_arity(name: str) -> tuple[int, int | None]:
    """(min, max) args of a builtin call; an unknown name (hand-written
    JSON) gets no bounds so the editor neither drops nor invents args."""
    return BUILTIN_CALL_ARITY.get(name, (0, None))


def _fit_call_args(name: str, args) -> list:
    """`args` trimmed to `name`'s maximum and padded with Const(0) to its
    minimum."""
    lo, hi = _call_arity(name)
    fitted = list(args) if hi is None else list(args)[:hi]
    fitted.extend(Const(0) for _ in range(lo - len(fitted)))
    return fitted


# ---------- block card ----------

class BlockCard(BoxLayout):
    """Visual + edit surface for one Statement node.

    The card shows a coloured stripe (category), a TAG (IF/FOR/DO/...), and
    an inline parameter editor below the title row — NO popup. Reorder/delete
    live in the right-edge buttons.

    ``_build`` is re-entrant: it is called from five places whenever an edit
    changes what the card has to show. Everything it touches therefore has to
    be rebuildable — which is why the canvas background is created once in
    ``__init__`` and only recoloured here, rather than appended to
    ``canvas.before`` per rebuild (``clear_widgets`` does not touch the
    canvas, so that would stack rectangles and pos/size observers without
    bound).
    """

    STRIPE_W = 4
    TAG_W = 48
    HANDLE_W = 32

    def __init__(self, node: Statement, depth: int,
                 *, on_change: Callable[[Statement], None],
                 on_delete: Callable[[], None],
                 on_move: Callable[[int], None],
                 **kw):
        super().__init__(orientation="vertical", size_hint_y=None,
                          spacing=dp(2),
                          padding=[dp(8 + depth * 16), dp(4), dp(8), dp(4)],
                          **kw)
        self.bind(minimum_height=self.setter("height"))
        self._node = node
        self._on_change = on_change
        self._on_delete = on_delete
        self._on_move = on_move
        with self.canvas.before:
            Color(*BG_CARD)
            self._bg_base = Rectangle(pos=self.pos, size=self.size)
            self._tint = Color(1, 1, 1, CARD_TINT_ALPHA)
            self._bg_tint = Rectangle(pos=self.pos, size=self.size)
        self.bind(pos=self._resync_bg, size=self._resync_bg)
        self._build()

    def _resync_bg(self, *_):
        for rect in (self._bg_base, self._bg_tint):
            rect.pos = self.pos
            rect.size = self.size

    def _build(self):
        self.clear_widgets()
        col = L.CATEGORY_COLORS[L.category_of(self._node)]
        self._tint.rgba = (col[0], col[1], col[2], CARD_TINT_ALPHA)

        # Title row: TAG + summary + reorder buttons
        title = BoxLayout(orientation="horizontal", size_hint_y=None,
                          height=dp(32), spacing=dp(4))
        # Vertical stripe
        stripe = BoxLayout(size_hint_x=None, width=dp(self.STRIPE_W))
        _bg(stripe, col)
        title.add_widget(stripe)
        # TAG
        tag = Label(text=self._tag_text(), size_hint_x=None, width=dp(self.TAG_W),
                     font_size="11sp", bold=True, color=col,
                     halign="center", valign="middle")
        _bind_wrap(tag)
        title.add_widget(tag)
        # Summary — kept as an attribute: inline edits refresh its text in
        # _changed without rebuilding the card (see there).
        self._summary = Label(text=summarize(self._node), font_size="12sp",
                              halign="left", valign="middle")
        _bind_wrap(self._summary)
        title.add_widget(self._summary)
        # Move up / down / delete — use PNG icons because PixelFont has no
        # arrow / cross glyphs (they'd render as "?" boxes otherwise).
        for icon_src, cb in (
            ("icons/ic_up.png",    lambda: self._on_move(-1)),
            ("icons/ic_down.png",  lambda: self._on_move(+1)),
            ("icons/ic_close.png", lambda: self._on_delete()),
        ):
            b = MinimalButton(text="", icon_source=icon_src,
                                size_hint_x=None, width=dp(self.HANDLE_W),
                                size_hint_y=None, height=dp(28),
                                btn_color=BTN_PRIMARY,
                                text_color=TEXT_PRIMARY)
            b.bind(on_release=lambda *_, fn=cb: fn())
            title.add_widget(b)
        self.add_widget(title)

        # Parameter editor (inline)
        self._add_params()

    def _changed(self):
        """Report an edit of this card's node: refresh the title's summary,
        then tell the owner. Every inline editor goes through here — the
        summary is built once per _build, and inline edits don't rebuild, so
        it kept describing the node as it was before the edit."""
        self._summary.text = summarize(self._node)
        self._on_change(self._node)

    def _tag_text(self) -> str:
        n = self._node
        if isinstance(n, If):       return "IF"
        if isinstance(n, While):    return "WHILE"
        if isinstance(n, ForEach):  return "FOR"
        if isinstance(n, Action):   return "DO"
        if isinstance(n, Assign):   return "SET"
        if isinstance(n, Break):    return "BRK"
        if isinstance(n, Continue): return "CONT"
        return "?"

    def _add_params(self):
        n = self._node
        if isinstance(n, (If, While)):
            self._param_label(t("scr_block_cond"))
            self.add_widget(ExpressionCell(
                n.cond,
                lambda new: (setattr(n, "cond", new), self._changed()),
                boolean_context=True,
            ))
        elif isinstance(n, ForEach):
            # var_name + source on one row
            row = BoxLayout(orientation="horizontal", size_hint_y=None,
                             height=dp(36), spacing=dp(4))
            ti = TextInput(text=n.var_name, multiline=False,
                            size_hint_x=0.4, size_hint_y=None, height=dp(36))
            ti.bind(text=lambda *_: (setattr(n, "var_name", ti.text or LOCAL_VAR_DEFAULT),
                                       self._changed()))
            row.add_widget(ti)
            row.add_widget(Label(text=t("scr_kw_in"), size_hint_x=None, width=dp(24),
                                  font_size="11sp"))
            # source picker
            loc_to_int = {t(L.SOURCE_LABELS[s]): s for s in L.SOURCE_ORDER}
            sp = Spinner(text=t(L.SOURCE_LABELS.get(n.source, n.source)),
                          values=[t(L.SOURCE_LABELS[s]) for s in L.SOURCE_ORDER],
                          size_hint_x=0.6, size_hint_y=None, height=dp(36))
            def _src_change(*_):
                new_src = loc_to_int.get(sp.text, n.source)
                if new_src in ITERABLE_SOURCES:
                    n.source = new_src
                    self._changed()
            sp.bind(text=_src_change)
            row.add_widget(sp)
            self.add_widget(row)
            # where (optional filter)
            self._param_label(t("scr_block_filter"))
            if n.where is not None:
                self.add_widget(ExpressionCell(
                    n.where,
                    lambda new: (setattr(n, "where", new), self._changed()),
                    boolean_context=True,
                ))
                self.add_widget(_btn(
                    t("scr_block_remove_where"),
                    on_press=lambda: (setattr(n, "where", None),
                                       self._changed(), self._build()),
                    color=ACCENT_RED, w=FILTER_BTN_W, h=28,
                ))
            else:
                self.add_widget(_btn(
                    "+ " + t("scr_block_filter"),
                    on_press=lambda: (setattr(n, "where", Const(True)),
                                       self._changed(), self._build()),
                    color=BTN_PRIMARY, w=FILTER_BTN_W, h=28,
                ))
        elif isinstance(n, Assign):
            self._add_assign_params(n)
        elif isinstance(n, Action):
            self._add_action_params(n)
        # Break / Continue have no params

    def _param_label(self, text_):
        self.add_widget(_section_label(text_))

    def _add_assign_params(self, n: Assign):
        # target_kind picker (local / global / fighter_field)
        row = BoxLayout(orientation="horizontal", size_hint_y=None,
                         height=dp(34), spacing=dp(4))
        for kind, label in (
            ("local",          t("scr_btn_assign_local")),
            ("global",         t("scr_btn_assign_global")),
            ("fighter_field",  t("scr_btn_assign_field")),
        ):
            color = ACCENT_GOLD if kind == n.target_kind else BTN_PRIMARY
            row.add_widget(_btn(
                label,
                on_press=lambda k=kind: self._set_assign_kind(n, k),
                color=color, h=30,
            ))
        self.add_widget(row)
        # Name editor
        if n.target_kind in ("local", "global"):
            self._param_label(
                t("scr_block_local_name") if n.target_kind == "local"
                else t("scr_block_global_name")
            )
            ti = TextInput(text=n.name, multiline=False, size_hint_y=None, height=dp(36))
            def _save_name(*_):
                new = ti.text.strip()
                if not new:
                    return
                if n.target_kind == "global":
                    import re
                    if not re.match(GLOBAL_VAR_PATTERN, new):
                        return
                n.name = new
                self._changed()
            ti.bind(text=_save_name)
            self.add_widget(ti)
        elif n.target_kind == "fighter_field":
            self._param_label(t("scr_block_fighter_field"))
            opts = sorted(WRITABLE_FIGHTER_FIELDS)
            loc_to_int = {t(L.FIGHTER_FIELD_LABELS.get(o, o)): o for o in opts}
            sp = Spinner(
                text=t(L.FIGHTER_FIELD_LABELS.get(n.name, n.name)),
                values=sorted(loc_to_int.keys()),
                size_hint_y=None, height=dp(36),
            )
            def _save_field(*_):
                n.name = loc_to_int.get(sp.text, n.name)
                self._changed()
            sp.bind(text=_save_field)
            self.add_widget(sp)
            # Fighter expression
            self._param_label(t("scr_expr_fighter_var"))
            self.add_widget(ExpressionCell(
                n.fighter or LocalVar(LOCAL_VAR_DEFAULT),
                lambda new: (setattr(n, "fighter", new), self._changed()),
                allow_op=False,
            ))
        # Value expression
        self._param_label(t("scr_expr_value"))
        self.add_widget(ExpressionCell(
            n.value,
            lambda new: (setattr(n, "value", new), self._changed()),
        ))

    def _set_assign_kind(self, n: Assign, kind: str):
        if kind == n.target_kind:
            return
        # Reset name to sensible default per kind so previous junk doesn't
        # leak through (e.g. switching from "fighter_field" with name="is_active"
        # to "local" should not leave the local var named "is_active").
        n.target_kind = kind
        if kind == "local":
            n.name = "x"
            n.fighter = None
        elif kind == "global":
            n.name = "counter"
            n.fighter = None
        elif kind == "fighter_field":
            n.name = default_writable_fighter_field()
            n.fighter = LocalVar(LOCAL_VAR_DEFAULT)
        self._on_change(n)
        self._build()

    def _add_action_params(self, n: Action):
        # Action name picker
        self._param_label(t("scr_block_action"))
        # Show current name as a pill that opens the palette grouped by cat.
        # The actual category palette is in popups.py; here we re-use it via
        # a side-effect-free callback.
        cur_meta = L.ACTION_META.get(n.name, {})
        label = t(cur_meta.get("label", n.name)) if cur_meta else n.name
        available = L.is_action_available(n.name) if cur_meta else True
        if not available:
            # In the card itself, the action name pill keeps its accent colour
            # (so it's still clearly the editable handle), but we append the
            # short unavailable tag inline so the user spots it at a glance
            # without opening the picker.
            label = label + "  " + t("scr_act_unavailable")
        pill = _btn(
            label,
            on_press=lambda: self._open_action_picker(n),
            color=ACCENT_GOLD, h=32,
        )
        self.add_widget(pill)
        desc_key = cur_meta.get("desc")
        if desc_key:
            self.add_widget(_section_label(t(desc_key), h=18))
        if not available:
            warn = Label(
                text="[!] " + t("scr_act_unavailable_long"),
                size_hint_y=None, height=dp(36), font_size="10sp",
                color=ACCENT_AMBER,
                halign="left", valign="middle",
            )
            _bind_wrap(warn, WRAP_INSET_DP)
            self.add_widget(warn)
        # Per-arg editors
        meta = L.ACTION_META.get(n.name, {})
        arg_labels = meta.get("arg_labels", [])
        spec = BUILTIN_ACTIONS.get(n.name, {})
        amin = spec.get("args", (0, 0))[0]
        # Pad / shrink args to spec.
        while len(n.args) < amin:
            n.args.append(Const(0))
        for i, a in enumerate(n.args):
            arg_key = arg_labels[i] if i < len(arg_labels) else None
            if arg_key is None:
                # Implicit fighter — show a small "f" label, not editable
                self._param_label(t("scr_expr_fighter_var"))
            else:
                self._param_label(t(arg_key))
            # Check for enum vocabulary
            vocab = L.ARG_VOCABULARIES.get((n.name, i))
            if vocab is not None:
                # An argument outside the vocabulary (imported or hand-written
                # JSON: buy_item("relic"), or an expression) highlights no
                # pill. Showing vocab[0] instead claimed a value the AST does
                # not hold, and tapping that pill was a no-op.
                cur_val = a.value if isinstance(a, Const) else None
                if cur_val not in vocab:
                    cur_val = None
                # Build label map dynamically. BUYABLE_SLOT_OPTIONS is a
                # subset of SLOT_OPTIONS and shares the same labels — we
                # treat both as "use SLOT_LABELS".
                if vocab is L.SLOT_OPTIONS or vocab is L.BUYABLE_SLOT_OPTIONS:
                    lmap = L.SLOT_LABELS
                elif vocab is L.CLASS_OPTIONS:
                    lmap = L.CLASS_LABELS
                else:
                    lmap = {v: v for v in vocab}
                self.add_widget(EnumPicker(
                    options=vocab, label_map=lmap, current=cur_val,
                    on_pick=lambda v, idx=i: self._set_action_arg_const(n, idx, v),
                ))
            else:
                self.add_widget(ExpressionCell(
                    a,
                    lambda new, idx=i: self._set_action_arg(n, idx, new),
                ))

    def _set_action_arg(self, n: Action, idx: int, new):
        if 0 <= idx < len(n.args):
            n.args[idx] = new
            self._changed()

    def _set_action_arg_const(self, n: Action, idx: int, value):
        if 0 <= idx < len(n.args):
            n.args[idx] = Const(value)
            self._changed()

    def _open_action_picker(self, n: Action):
        # Defer to popups.open_action_picker; that one is grouped by category
        # so 16 actions are tractable. The popup is a rare action (changing the
        # very kind of side-effect) so accepting a modal here is fine.
        from .popups import open_action_picker
        open_action_picker(
            current=n.name,
            on_pick=lambda new_name: self._switch_action(n, new_name),
        )

    def _switch_action(self, n: Action, new_name: str):
        """Replace action name and reset args to spec defaults."""
        from .popups import default_action_args
        n.name = new_name
        n.args = default_action_args(new_name)
        self._on_change(n)
        # Rebuild the card: the name pill and per-arg editors still show
        # the previous action otherwise.
        self._build()
