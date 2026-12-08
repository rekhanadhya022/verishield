"""FRETish structural checker.

A recursive-descent parser that follows FRET's grammar
(tools/fret/fret-electron/app/parser/Requirement.g4):

    [scope] [condition] component shall [probability] [timing] satisfy <expr>

It is used to reject malformed LLM output before it reaches FRET, and to
compare two requirements part by part. It is deliberately a little more
lenient than FRET on expression typing (bool vs numeric). FRET's own parser
remains the final authority once it runs in the pipeline.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# ---------------------------------------------------------------- lexer

KEYWORDS = {
    "after", "always", "and", "at", "before", "during", "eventually", "except",
    "false", "finally", "first", "for", "if", "immediately", "in", "initially",
    "is", "last", "mod", "mode", "never", "next", "not", "occurrence", "of",
    "only", "or", "previous", "probability", "same", "satisfy", "shall", "the",
    "then", "timepoint", "true", "unless", "until", "upon", "what", "when",
    "whenever", "where", "while", "with", "within", "xor",
}

UNIT_RE = re.compile(
    r"^(hours?|microsec(ond)?s?|millisec(ond)?s?|minutes?|sec(ond)?s?|ticks?)$",
    re.IGNORECASE,
)

QUALIFIERS = {"upon", "whenever", "when", "unless", "where", "if"}
SIMPLE_TIMINGS = {"immediately", "initially", "finally", "eventually", "always", "never"}

_TOKEN_RE = re.compile(
    r"""
      (?P<ws>\s+)
    | (?P<str>"(?:\\.|[^"\\])*")
    | (?P<num>\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)
    | (?P<word>[A-Za-z][A-Za-z0-9_.%]*)
    | (?P<op><=>|<->|<=|>=|!=|->|=>|[<>=!~&|^*/+\-(),])
    """,
    re.VERBOSE,
)


@dataclass
class Token:
    kind: str  # 'kw', 'id', 'num', 'op', 'unit', 'eof'
    text: str
    pos: int

    def is_kw(self, *words: str) -> bool:
        return self.kind == "kw" and self.text in words

    def is_op(self, *ops: str) -> bool:
        return self.kind == "op" and self.text in ops


class FretishError(Exception):
    def __init__(self, message: str, pos: int):
        super().__init__(message)
        self.pos = pos


def tokenize(text: str) -> list[Token]:
    tokens: list[Token] = []
    i = 0
    while i < len(text):
        m = _TOKEN_RE.match(text, i)
        if not m:
            raise FretishError(f"unexpected character {text[i]!r}", i)
        kind = m.lastgroup
        value = m.group()
        if kind == "word":
            low = value.lower()
            if low in KEYWORDS:
                tokens.append(Token("kw", low, i))
            elif UNIT_RE.match(value):
                tokens.append(Token("unit", low, i))
            else:
                tokens.append(Token("id", value, i))
        elif kind == "str":
            tokens.append(Token("id", value, i))
        elif kind != "ws":
            tokens.append(Token(kind, value, i))
        i = m.end()
    tokens.append(Token("eof", "", len(text)))
    return tokens


# ---------------------------------------------------------------- AST

@dataclass(frozen=True)
class Node:
    op: str              # 'id', 'num', 'bool', 'not', 'neg', 'and', 'or', 'xor', 'implies',
                         # 'iff', 'rel:<op>', 'arith:<op>', 'call', 'ite', 'occ:<prev|next>'
    args: tuple = ()
    value: str = ""

    def canonical(self) -> str:
        """Canonical text: fully parenthesised, & and | operands sorted."""
        if self.op in ("id", "num", "bool"):
            return self.value
        if self.op == "not":
            inner = self.args[0]
            if inner.op == "not":                     # !!x -> x
                return inner.args[0].canonical()
            return f"!{inner.canonical()}"
        if self.op == "neg":
            return f"-{self.args[0].canonical()}"
        if self.op in ("and", "or"):
            sym = "&" if self.op == "and" else "|"
            parts = sorted(a.canonical() for a in _flatten(self, self.op))
            return "(" + f" {sym} ".join(parts) + ")"
        if self.op in ("xor", "implies", "iff"):
            sym = {"xor": "xor", "implies": "=>", "iff": "<=>"}[self.op]
            return f"({self.args[0].canonical()} {sym} {self.args[1].canonical()})"
        if self.op.startswith("rel:") or self.op.startswith("arith:"):
            sym = self.op.split(":", 1)[1]
            return f"({self.args[0].canonical()} {sym} {self.args[1].canonical()})"
        if self.op == "call":
            return f"{self.value}(" + ", ".join(a.canonical() for a in self.args) + ")"
        if self.op == "ite":
            return f"(if {self.args[0].canonical()} then {self.args[1].canonical()})"
        if self.op.startswith("occ:"):
            which = self.op.split(":", 1)[1]
            return f"(at the {which} occurrence of {self.args[0].canonical()}, {self.args[1].canonical()})"
        raise ValueError(self.op)

    def identifiers(self) -> set[str]:
        if self.op == "id":
            return {self.value}
        out: set[str] = set()
        for a in self.args:
            out |= a.identifiers()
        return out


def _flatten(node: Node, op: str) -> list[Node]:
    if node.op != op:
        return [node]
    out: list[Node] = []
    for a in node.args:
        out.extend(_flatten(a, op))
    return out


# ---------------------------------------------------------------- result

@dataclass
class Condition:
    qualifier: str
    expr: Node
    is_value: str = ""   # "", "true" or "false" (from "... is true")
    connective: str = ""  # "", "and" or "or" (before 2nd+ conditions)

    def canonical(self) -> str:
        s = f"{self.qualifier} {self.expr.canonical()}"
        if self.is_value:
            s += f" is {self.is_value}"
        return f"{self.connective} {s}".strip()


@dataclass
class Requirement:
    text: str
    freeform: bool = False
    scope: str = ""             # canonical text, '' if none
    conditions: list[Condition] = field(default_factory=list)
    component: str = ""
    probability: str = ""
    timing: str = ""            # canonical text, '' if none
    response: Node | None = None
    identifiers: set[str] = field(default_factory=set)   # variables used in expressions

    @property
    def condition(self) -> str:
        return ", ".join(c.canonical() for c in self.conditions)

    def canonical(self) -> str:
        if self.freeform:
            return self.text.strip()
        parts = [self.scope, self.condition, f"{self.component} shall",
                 self.probability, self.timing,
                 f"satisfy {self.response.canonical() if self.response else ''}"]
        return " ".join(p for p in parts if p)

    def parts(self) -> dict[str, str]:
        return {
            "scope": self.scope,
            "condition": self.condition,
            "component": self.component,
            "timing": self.timing,
            "response": self.response.canonical() if self.response else "",
        }


# ---------------------------------------------------------------- parser

# binding powers (higher binds tighter)
_BP = {
    "implies": 10, "iff": 10,
    "or": 20, "xor": 20,
    "and": 30,
    "rel": 40,
    "add": 50,
    "mul": 60,
    "pow": 80,
}
_NOT_BP = 35   # '!' operand: tighter than '&', looser than relational
_NEG_BP = 70

# FRET's grammar separates bool_expr and numeric_expr.
# A variable or function call can be either; everything else has one kind.
_NUMERIC_ONLY = {"num", "neg"}
_BOOL_ONLY = {"bool", "not", "and", "or", "xor", "implies", "iff", "ite"}


def _kind(node: Node) -> str:
    if node.op in _NUMERIC_ONLY or node.op.startswith("arith:"):
        return "numeric"
    if node.op in _BOOL_ONLY or node.op.startswith("rel:") or node.op.startswith("occ:"):
        return "bool"
    return "any"   # id, call


class _Parser:
    def __init__(self, text: str):
        self.text = text
        self.toks = tokenize(text)
        self.i = 0
        self.ids: set[str] = set()

    # -- helpers
    @property
    def tok(self) -> Token:
        return self.toks[self.i]

    def peek(self, k: int = 1) -> Token:
        return self.toks[min(self.i + k, len(self.toks) - 1)]

    def advance(self) -> Token:
        t = self.tok
        self.i += 1
        return t

    def fail(self, msg: str) -> FretishError:
        t = self.tok
        found = "end of text" if t.kind == "eof" else repr(t.text)
        return FretishError(f"{msg}, found {found}", t.pos)

    def expect_kw(self, *words: str) -> Token:
        if not self.tok.is_kw(*words):
            raise self.fail(f"expected {' or '.join(repr(w) for w in words)}")
        return self.advance()

    def expect_op(self, op: str) -> Token:
        if not self.tok.is_op(op):
            raise self.fail(f"expected {op!r}")
        return self.advance()

    def opt_comma(self) -> None:
        if self.tok.is_op(","):
            self.advance()

    # -- top level
    def parse(self) -> Requirement:
        req = Requirement(text=self.text)
        if len(self.toks) == 2 and self.toks[0].kind == "id" and self.toks[0].text.startswith('"'):
            req.freeform = True
            return req
        req.scope = self.parse_scope()
        req.conditions = self.parse_conditions()
        req.component = self.parse_component()
        req.probability = self.parse_probability()
        req.timing = self.parse_timing()
        self.expect_kw("satisfy")
        req.response = self.parse_expr(0)
        if self.tok.kind != "eof":
            raise self.fail("expected end of requirement")
        req.identifiers = set(self.ids)
        return req

    # -- scope
    def parse_scope(self) -> str:
        t = self.tok
        out: list[str] = []
        if t.is_kw("only"):
            out.append(self.advance().text)
            if self.tok.is_kw("during", "in") or (self.tok.is_kw("when", "if") and self.peek().is_kw("in")):
                out += self._mode_prefix()
                out.append(self.parse_scope_mode())
            elif self.tok.is_kw("while"):
                out.append(self.advance().text)
                out.append(self.parse_expr(0).canonical())
            elif self.tok.is_kw("after", "before"):
                out.append(self.advance().text)
                out.append(self.parse_mode_or_condition())
            else:
                raise self.fail("expected 'during', 'in', 'while', 'after' or 'before' after 'only'")
        elif t.is_kw("except"):
            out.append(self.advance().text)
            if self.tok.is_kw("during", "in") or (self.tok.is_kw("when", "if") and self.peek().is_kw("in")):
                out += self._mode_prefix()
                out.append(self.parse_scope_mode())
            elif self.tok.is_kw("while"):
                out.append(self.advance().text)
                out.append(self.parse_expr(0).canonical())
            else:
                raise self.fail("expected 'during', 'in' or 'while' after 'except'")
        elif t.is_kw("when", "if") and (self.peek().is_kw("in") or (self.peek().is_kw("not") and self.peek(2).is_kw("in"))):
            out.append(self.advance().text)
            if self.tok.is_kw("not"):
                out.append(self.advance().text)
            out.append(self.expect_kw("in").text)
            out.append(self.parse_scope_mode())
        elif t.is_kw("in", "during"):
            out.append(self.advance().text)
            out.append(self.parse_scope_mode())
        elif t.is_kw("unless") and self.peek().is_kw("in"):
            out += [self.advance().text, self.advance().text]
            out.append(self.parse_scope_mode())
        elif t.is_kw("while"):
            out.append(self.advance().text)
            out.append(self.parse_expr(0).canonical())
        elif t.is_kw("after", "before"):
            out.append(self.advance().text)
            out.append(self.parse_mode_or_condition())
        else:
            return ""
        self.opt_comma()
        return " ".join(out)

    def _mode_prefix(self) -> list[str]:
        out = []
        if self.tok.is_kw("during"):
            out.append(self.advance().text)
        else:
            if self.tok.is_kw("when", "if"):
                out.append(self.advance().text)
            out.append(self.expect_kw("in").text)
        return out

    def parse_scope_mode(self) -> str:
        if self.tok.is_kw("mode"):
            self.advance()
            name = self._expect_id("mode name")
            return f"mode {name}"
        name = self._expect_id("mode name")
        if self.tok.is_kw("mode"):
            self.advance()
        return f"mode {name}"

    def parse_mode_or_condition(self) -> str:
        if self.tok.is_kw("mode") or (self.tok.kind == "id" and self.peek().is_kw("mode")):
            return self.parse_scope_mode()
        return self.parse_expr(0).canonical()

    def _expect_id(self, what: str) -> str:
        if self.tok.kind != "id":
            raise self.fail(f"expected {what}")
        return self.advance().text

    # -- conditions
    def parse_conditions(self) -> list[Condition]:
        conds: list[Condition] = []
        if self.tok.is_kw("and") and self.peek().is_kw(*QUALIFIERS):
            self.advance()
        if not self.tok.is_kw(*QUALIFIERS):
            return conds
        conds.append(self._qualified(""))
        while True:
            save = self.i
            self.opt_comma()
            after_comma = self.i
            connective = ""
            if self.tok.is_kw("and", "or"):
                connective = self.advance().text
            if self.tok.is_kw(*QUALIFIERS):
                conds.append(self._qualified(connective))
                continue
            # trailing comma is allowed, a dangling and/or is not
            self.i = after_comma if not connective else save
            break
        return conds

    def _qualified(self, connective: str) -> Condition:
        q = self.advance().text
        expr = self.parse_expr(0)
        is_value = ""
        if self.tok.is_kw("is"):
            self.advance()
            is_value = self.expect_kw("true", "false").text
        return Condition(q, expr, is_value, connective)

    # -- component
    def parse_component(self) -> str:
        if self.tok.is_kw("shall"):
            self.advance()
            if self.tok.is_kw("the"):
                self.advance()
            return self._expect_id("component name")
        if self.tok.is_kw("the"):
            self.advance()
        name = self._expect_id("component name (or 'shall')")
        self.expect_kw("shall")
        return name

    # -- probability
    def parse_probability(self) -> str:
        save = self.i
        self.opt_comma()
        if not self.tok.is_kw("with"):
            self.i = save
            return ""
        self.advance()
        self.expect_kw("probability")
        if not self.tok.is_op("<", "<=", ">", ">=", "=", "!="):
            raise self.fail("expected relational operator after 'probability'")
        rel = self.advance().text
        if self.tok.kind != "num":
            raise self.fail("expected probability number")
        num = self.advance().text
        self.opt_comma()
        return f"with probability {rel} {num}"

    # -- timing
    def parse_timing(self) -> str:
        save = self.i
        self.opt_comma()
        t = self.tok
        if t.is_kw(*SIMPLE_TIMINGS):
            out = self.advance().text
        elif t.is_kw("within", "for", "after"):
            word = self.advance().text
            out = f"{word} {self._duration()}"
        elif t.is_kw("until", "before"):
            word = self.advance().text
            out = f"{word} {self.parse_expr(0).canonical()}"
        elif t.is_kw("at") and self.peek().is_kw("the") and self.peek(2).is_kw("first", "same", "next", "last"):
            self.advance(); self.advance()
            which = self.advance().text
            self.expect_kw("timepoint")
            out = f"at the {which} timepoint"
        else:
            self.i = save
            return ""
        self.opt_comma()
        return out

    def _duration(self) -> str:
        if self.tok.kind != "num":
            raise self.fail("expected a number for the duration")
        n = self.advance().text
        if self.tok.kind != "unit":
            raise self.fail("expected a time unit (ticks, seconds, milliseconds, ...)")
        unit = self.advance().text
        return f"{n} {_normalise_unit(unit)}"

    # -- expressions (Pratt parser over FRET's bool_expr / numeric_expr)
    def parse_expr(self, min_bp: int) -> Node:
        left = self._prefix()
        while True:
            t = self.tok
            info = self._infix(t)
            if info is None:
                break
            name, bp, right_assoc = info
            if bp < min_bp or (bp == min_bp and not right_assoc):
                break
            self.advance()
            right = self.parse_expr(bp if right_assoc else bp + 1)
            self._check_operands(name, t, left, right)
            if name == "rel":
                left = Node(f"rel:{t.text}", (left, right))
                if self._infix(self.tok) and self._infix(self.tok)[0] == "rel":
                    raise self.fail("chained comparison is not allowed")
            elif name in ("add", "mul", "pow"):
                sym = "mod" if t.is_kw("mod") else t.text
                left = Node(f"arith:{sym}", (left, right))
            else:
                left = Node(name, (left, right))
        return left

    def _check_operands(self, name: str, op: Token, *operands: Node) -> None:
        needs = "numeric" if name in ("rel", "add", "mul", "pow") else "bool"
        for o in operands:
            if _kind(o) not in (needs, "any"):
                if needs == "numeric" and o.op == "bool":
                    hint = ("'true'/'false' cannot be compared; "
                            "for a boolean variable write  x  or  !x  instead of  x = true / x = false")
                elif needs == "numeric":
                    hint = f"'{op.text}' needs numbers or variables on both sides"
                else:
                    hint = f"'{op.text}' needs boolean expressions on both sides"
                raise FretishError(hint, op.pos)

    def _infix(self, t: Token):
        if t.is_op("->", "=>"):
            return ("implies", _BP["implies"], True)
        if t.is_op("<->", "<=>"):
            return ("iff", _BP["iff"], True)
        if t.is_op("|"):
            return ("or", _BP["or"], False)
        if t.is_kw("xor"):
            return ("xor", _BP["xor"], False)
        if t.is_op("&"):
            return ("and", _BP["and"], False)
        if t.is_op("<", "<=", ">", ">=", "=", "!="):
            return ("rel", _BP["rel"], False)
        if t.is_op("+", "-"):
            return ("add", _BP["add"], False)
        if t.is_op("*", "/") or t.is_kw("mod"):
            return ("mul", _BP["mul"], False)
        if t.is_op("^"):
            return ("pow", _BP["pow"], True)
        return None

    def _prefix(self) -> Node:
        t = self.tok
        if t.is_op("!", "~"):
            self.advance()
            operand = self.parse_expr(_NOT_BP)
            if _kind(operand) == "numeric":
                raise FretishError("'!' needs a boolean expression", t.pos)
            return Node("not", (operand,))
        if t.is_op("-"):
            self.advance()
            operand = self.parse_expr(_NEG_BP)
            if _kind(operand) == "bool":
                raise FretishError("'-' needs a number or variable", t.pos)
            return Node("neg", (operand,))
        if t.is_op("("):
            self.advance()
            inner = self.parse_expr(0)
            self.expect_op(")")
            return inner
        if t.is_kw("if"):
            self.advance()
            cond = self.parse_expr(0)
            self.expect_kw("then")
            then = self.parse_expr(0)
            return Node("ite", (cond, then))
        if t.is_kw("at") and self.peek().is_kw("the") and self.peek(2).is_kw("previous", "next"):
            self.advance(); self.advance()
            which = self.advance().text
            self.expect_kw("occurrence")
            self.expect_kw("of")
            a = self.parse_expr(0)
            self.expect_op(",")
            b = self.parse_expr(0)
            return Node(f"occ:{which}", (a, b))
        if t.is_kw("true", "false"):
            self.advance()
            return Node("bool", value=t.text)
        if t.kind == "num":
            self.advance()
            return Node("num", value=t.text)
        if t.kind == "id":
            self.advance()
            if self.tok.is_op("("):
                self.advance()
                args: list[Node] = []
                if not self.tok.is_op(")"):
                    args.append(self.parse_expr(0))
                    while self.tok.is_op(","):
                        self.advance()
                        args.append(self.parse_expr(0))
                self.expect_op(")")
                return Node("call", tuple(args), t.text)
            self.ids.add(t.text)
            return Node("id", value=t.text)
        raise self.fail("expected an expression")


def _normalise_unit(unit: str) -> str:
    u = unit.lower()
    for full, prefixes in (("hours", ("hour",)), ("microseconds", ("microsec",)),
                           ("milliseconds", ("millisec",)), ("minutes", ("minute",)),
                           ("seconds", ("sec",)), ("ticks", ("tick",))):
        if u.startswith(prefixes):
            return full
    return u


# ---------------------------------------------------------------- public API

@dataclass
class CheckResult:
    ok: bool
    requirement: Requirement | None = None
    error: str = ""
    error_pos: int = -1
    unknown_identifiers: list[str] = field(default_factory=list)

    def message(self) -> str:
        if self.error:
            return f"Syntax error at character {self.error_pos}: {self.error}"
        if self.unknown_identifiers:
            return "Unknown variable(s): " + ", ".join(self.unknown_identifiers)
        return "OK"


def parse(text: str) -> Requirement:
    """Parse FRETish text. Raises FretishError on a syntax error."""
    cleaned = text.strip()
    if cleaned.endswith("."):
        cleaned = cleaned[:-1].rstrip()
    return _Parser(cleaned).parse()


def check(text: str, known_variables: set[str] | None = None) -> CheckResult:
    """Check syntax and, if a variable list is given, that every variable is known."""
    try:
        req = parse(text)
    except FretishError as e:
        return CheckResult(ok=False, error=str(e), error_pos=e.pos)
    unknown: list[str] = []
    if known_variables is not None:
        unknown = sorted(req.identifiers - set(known_variables))
    return CheckResult(ok=not unknown, requirement=req, unknown_identifiers=unknown)
