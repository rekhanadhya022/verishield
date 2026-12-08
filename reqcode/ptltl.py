"""Evaluate FRET past-time metric temporal logic (ptExpanded) on a finite trace.

Syntax follows FRET's NuSMV grammar (tools/fret/fret-electron/support/NuSMVParser/NuSMV.g4):
  past unary : Y (previous), Z (weak previous), H (historically), O (once),
               H[a,b], O[a,b] (bounded)
  past binary: S (since), T (triggered), SI (since inclusive), optionally bounded S[a,b]
  logic      : ! & | xor -> <->        constants TRUE FALSE
  compare    : = != < <= > >=          arithmetic: + - * / ^ mod, function calls

Semantics at step i of a trace s_0 .. s_{n-1} (standard ptLTL, as used by FRET/Copilot):
  Y p      : i > 0 and p(i-1)
  Z p      : i = 0 or  p(i-1)
  H p      : p(j) for all j <= i
  O p      : p(j) for some j <= i
  p S q    : some j <= i with q(j) and p(k) for all j < k <= i
  p SI q   : some j <= i with q(j) and p(k) for all j <= k <= i
  p T q    : !(!p S !q)
  H[a,b] p : p(j) for all j in [i-b, i-a], j >= 0
  O[a,b] p : p(j) for some j in [i-b, i-a], j >= 0
A requirement formula holds at step i if evaluate(...)[i] is True. A monitor
reports a violation at the first step where it is False.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

Trace = list[dict[str, float | bool]]


class PtltlError(Exception):
    pass


# ---------------------------------------------------------------- lexer

_TOKEN_RE = re.compile(
    r"""
      (?P<ws>\s+)
    | (?P<bound>\[\s*-?\d+\s*,\s*-?\d+\s*\])
    | (?P<num>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)
    | (?P<word>[_a-zA-Z][_a-zA-Z0-9.]*)
    | (?P<op><->|->|<=|>=|!=|[!&|=<>+\-*/^(),])
    """,
    re.VERBOSE,
)

_UNARY = {"Y", "Z", "H", "O"}
_BINARY_TEMPORAL = {"S", "T", "SI"}


@dataclass
class _Tok:
    kind: str
    text: str


def _tokenize(text: str) -> list[_Tok]:
    out: list[_Tok] = []
    i = 0
    while i < len(text):
        m = _TOKEN_RE.match(text, i)
        if not m:
            raise PtltlError(f"unexpected character {text[i]!r} at {i}")
        kind, val = m.lastgroup, m.group()
        if kind == "word":
            if val in _UNARY or val in _BINARY_TEMPORAL:
                kind = "temporal"
            elif val in ("TRUE", "FALSE"):
                kind = "const"
            elif val.lower() == "xor":
                kind, val = "op", "xor"
            elif val.lower() == "mod":
                kind, val = "op", "mod"
            else:
                kind = "id"
        if kind != "ws":
            out.append(_Tok(kind, val))
        i = m.end()
    out.append(_Tok("eof", ""))
    return out


# ---------------------------------------------------------------- AST

@dataclass(frozen=True)
class Expr:
    op: str
    args: tuple = ()
    value: object = None
    bound: tuple[int, int] | None = None


_BP = {"<->": 10, "->": 10, "|": 20, "xor": 20, "&": 30, "S": 35, "T": 35, "SI": 35,
       "cmp": 40, "+": 50, "-": 50, "*": 60, "/": 60, "mod": 60, "^": 70}
_PREFIX_BP = 38   # !, Y, Z, H, O: operand binds tighter than S/T/&, looser than comparisons
_RIGHT = {"->", "^"}


class _Parser:
    def __init__(self, text: str):
        self.toks = _tokenize(text)
        self.i = 0

    @property
    def tok(self) -> _Tok:
        return self.toks[self.i]

    def advance(self) -> _Tok:
        t = self.tok
        self.i += 1
        return t

    def expect(self, text: str) -> None:
        if self.tok.text != text:
            raise PtltlError(f"expected {text!r}, found {self.tok.text!r}")
        self.advance()

    def parse(self) -> Expr:
        e = self.expr(0)
        if self.tok.kind != "eof":
            raise PtltlError(f"unexpected {self.tok.text!r}")
        return e

    def _bound(self) -> tuple[int, int] | None:
        if self.tok.kind == "bound":
            a, b = (int(x) for x in self.advance().text.strip("[]").split(","))
            return (a, b)
        return None

    def _infix(self):
        t = self.tok
        if t.kind == "op" and t.text in ("=", "!=", "<", "<=", ">", ">="):
            return t.text, _BP["cmp"]
        if t.kind == "op" and t.text in _BP:
            return t.text, _BP[t.text]
        if t.kind == "temporal" and t.text in _BINARY_TEMPORAL:
            return t.text, _BP[t.text]
        return None

    def expr(self, min_bp: int) -> Expr:
        left = self.prefix()
        while True:
            info = self._infix()
            if info is None:
                break
            op, bp = info
            if bp < min_bp or (bp == min_bp and op not in _RIGHT):
                break
            self.advance()
            bound = self._bound() if op in _BINARY_TEMPORAL else None
            right = self.expr(bp if op in _RIGHT else bp + 1)
            left = Expr(op, (left, right), bound=bound)
        return left

    def prefix(self) -> Expr:
        t = self.tok
        if t.kind == "op" and t.text == "!":
            self.advance()
            return Expr("!", (self.expr(_PREFIX_BP),))
        if t.kind == "op" and t.text == "-":
            self.advance()
            return Expr("neg", (self.expr(_BP["^"]),))
        if t.kind == "temporal" and t.text in _UNARY:
            self.advance()
            bound = self._bound()
            return Expr(t.text, (self.expr(_PREFIX_BP),), bound=bound)
        if t.kind == "op" and t.text == "(":
            self.advance()
            e = self.expr(0)
            self.expect(")")
            return e
        if t.kind == "const":
            self.advance()
            return Expr("const", value=(t.text == "TRUE"))
        if t.kind == "num":
            self.advance()
            return Expr("num", value=float(t.text))
        if t.kind == "id":
            self.advance()
            if self.tok.text == "(":
                self.advance()
                args = []
                if self.tok.text != ")":
                    args.append(self.expr(0))
                    while self.tok.text == ",":
                        self.advance()
                        args.append(self.expr(0))
                self.expect(")")
                return Expr("call", tuple(args), value=t.text)
            return Expr("var", value=t.text)
        raise PtltlError(f"unexpected {t.text!r}")


def parse(text: str) -> Expr:
    return _Parser(text).parse()


def to_smv(e: Expr) -> str:
    """Print an expression back in FRET/NuSMV syntax (fully parenthesised)."""
    op = e.op
    if op == "const":
        return "TRUE" if e.value else "FALSE"
    if op == "num":
        v = e.value
        return str(int(v)) if float(v).is_integer() else repr(v)
    if op == "var":
        return e.value
    if op == "call":
        return f"{e.value}(" + ",".join(to_smv(a) for a in e.args) + ")"
    if op == "neg":
        return f"(- {to_smv(e.args[0])})"
    b = f"[{e.bound[0]},{e.bound[1]}]" if e.bound else ""
    if op == "!" or op in _UNARY:
        return f"({op}{b} {to_smv(e.args[0])})"
    return f"({to_smv(e.args[0])} {op}{b} {to_smv(e.args[1])})"


def invariant_body(e: Expr) -> Expr | None:
    """For H p (or H p & H q ...), return p (p & q): the condition that must hold at
    EVERY step. A per-step monitor of the body fires at each bad step, while a monitor
    of H p latches after the first violation. Returns None if e is not of that form."""
    if e.op == "H" and e.bound is None:
        return e.args[0]
    if e.op == "&":
        a, b = invariant_body(e.args[0]), invariant_body(e.args[1])
        if a is not None and b is not None:
            return Expr("&", (a, b))
    return None


def variables(e: Expr) -> set[str]:
    if e.op == "var":
        return {e.value}
    out: set[str] = set()
    for a in e.args:
        out |= variables(a)
    return out


# ---------------------------------------------------------------- evaluation

FUNCTIONS = {
    "absReal": abs, "absInt": abs, "abs": abs,
    "sqrt": math.sqrt, "sin": math.sin, "cos": math.cos, "tan": math.tan,
    "asin": math.asin, "acos": math.acos, "atan": math.atan, "atan2": math.atan2,
    "exp": math.exp, "log": math.log, "min": min, "max": max,
}

_CMP = {
    "=": lambda a, b: a == b, "!=": lambda a, b: a != b,
    "<": lambda a, b: a < b, "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b, ">=": lambda a, b: a >= b,
}
_ARITH = {
    "+": lambda a, b: a + b, "-": lambda a, b: a - b, "*": lambda a, b: a * b,
    "/": lambda a, b: a / b, "^": lambda a, b: a ** b, "mod": lambda a, b: a % b,
}


def evaluate(formula: str | Expr, trace: Trace, constants: dict | None = None) -> list:
    """Value of the formula at every step of the trace."""
    e = parse(formula) if isinstance(formula, str) else formula
    env = constants or {}
    n = len(trace)

    def ev(x: Expr) -> list:
        op = x.op
        if op == "const" or op == "num":
            return [x.value] * n
        if op == "var":
            name = x.value
            if n and name not in trace[0] and name not in env:
                raise PtltlError(f"variable {name!r} not in trace")
            return [s.get(name, env.get(name)) for s in trace]
        if op == "call":
            fn = FUNCTIONS.get(x.value)
            if fn is None:
                raise PtltlError(f"unknown function {x.value!r}")
            cols = [ev(a) for a in x.args]
            return [fn(*vals) for vals in zip(*cols)] if cols else [fn()] * n
        if op == "neg":
            return [-v for v in ev(x.args[0])]
        if op == "!":
            return [not v for v in ev(x.args[0])]
        if op in _CMP:
            a, b = ev(x.args[0]), ev(x.args[1])
            return [_CMP[op](p, q) for p, q in zip(a, b)]
        if op in _ARITH:
            a, b = ev(x.args[0]), ev(x.args[1])
            return [_ARITH[op](p, q) for p, q in zip(a, b)]
        if op in ("&", "|", "xor", "->", "<->"):
            a, b = ev(x.args[0]), ev(x.args[1])
            f = {"&": lambda p, q: p and q, "|": lambda p, q: p or q,
                 "xor": lambda p, q: p != q, "->": lambda p, q: (not p) or q,
                 "<->": lambda p, q: p == q}[op]
            return [bool(f(bool(p), bool(q))) for p, q in zip(a, b)]
        if op == "Y":
            a = ev(x.args[0])
            return [False] + [bool(v) for v in a[:-1]] if n else []
        if op == "Z":
            a = ev(x.args[0])
            return [True] + [bool(v) for v in a[:-1]] if n else []
        if op in ("H", "O"):
            a = [bool(v) for v in ev(x.args[0])]
            if x.bound is None:
                out, acc = [], (op == "H")
                for v in a:
                    acc = (acc and v) if op == "H" else (acc or v)
                    out.append(acc)
                return out
            lo, hi = x.bound
            out = []
            for i in range(n):
                window = [a[j] for j in range(max(0, i - hi), i - lo + 1) if j >= 0]
                out.append(all(window) if op == "H" else any(window))
            return out
        if op in ("S", "SI", "T"):
            if op == "T":   # p T q = !(!p S !q)
                p, q = x.args
                return [not v for v in ev(Expr("S", (Expr("!", (p,)), Expr("!", (q,))), bound=x.bound))]
            p = [bool(v) for v in ev(x.args[0])]
            q = [bool(v) for v in ev(x.args[1])]
            inclusive = op == "SI"
            out = []
            if x.bound is None:
                holding = False
                for i in range(n):
                    if inclusive:
                        holding = p[i] and (q[i] or holding)
                    else:
                        holding = q[i] or (holding and p[i])
                    out.append(holding)
                return out
            lo, hi = x.bound
            for i in range(n):
                ok = False
                for j in range(max(0, i - hi), i - lo + 1):
                    if q[j] and all(p[k] for k in range(j if inclusive else j + 1, i + 1)):
                        ok = True
                        break
                out.append(ok)
            return out
        raise PtltlError(f"unsupported operator {op!r}")

    return ev(e)


def first_violation(formula: str | Expr, trace: Trace, constants: dict | None = None) -> int | None:
    """Index of the first step where the formula is False, or None."""
    for i, v in enumerate(evaluate(formula, trace, constants)):
        if not v:
            return i
    return None
