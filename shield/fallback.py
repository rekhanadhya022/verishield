"""Derive Shield fallback actions from FRETish requirements.

For each requirement, the response part of the FRETish ("satisfy ...") says what the
output must be. The Shield fallback is the value that makes the response true:

    satisfy valve          -> valve := 1
    satisfy !valve         -> valve := 0
    satisfy alt <= 120     -> alt   := min(alt, 120)     (clamp)
    satisfy alt >= 2       -> alt   := max(alt, 2)
    satisfy mode = 3       -> mode  := 3
    satisfy if c then r    -> fallback of r (applied when the monitor fires)
    satisfy a & b          -> fallback of a and of b

Anything else gets no automatic fallback (Shield only logs; engineer must define one).
Every derived fallback is listed for engineer review before use.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

from srs2fret import fretish
from srs2fret.fretish import Node


@dataclass
class Action:
    output: str
    kind: str        # "set", "clamp_max", "clamp_min"
    value: float

    def c_code(self, target: str) -> str:
        lhs = f"{target}.{self.output}"
        v = repr(self.value) if not float(self.value).is_integer() else str(int(self.value))
        if self.kind == "set":
            return f"{lhs} = {v};"
        if self.kind == "clamp_max":
            return f"if ({lhs} > {v}) {lhs} = {v};"
        if self.kind == "clamp_min":
            return f"if ({lhs} < {v}) {lhs} = {v};"
        raise ValueError(self.kind)

    def describe(self) -> str:
        return {"set": f"{self.output} := {self.value:g}",
                "clamp_max": f"{self.output} := min({self.output}, {self.value:g})",
                "clamp_min": f"{self.output} := max({self.output}, {self.value:g})"}[self.kind]


@dataclass
class Fallback:
    reqid: str
    fretish: str
    actions: list[Action]
    note: str = ""

    def to_dict(self) -> dict:
        return {"reqid": self.reqid, "fretish": self.fretish, "note": self.note,
                "actions": [asdict(a) | {"text": a.describe()} for a in self.actions]}


def _num(n: Node) -> float | None:
    if n.op == "num":
        return float(n.value)
    if n.op == "neg" and n.args[0].op == "num":
        return -float(n.args[0].value)
    return None


def _actions(n: Node, outputs: set[str]) -> list[Action] | None:
    if n.op == "id" and n.value in outputs:
        return [Action(n.value, "set", 1)]
    if n.op == "not" and n.args[0].op == "id" and n.args[0].value in outputs:
        return [Action(n.args[0].value, "set", 0)]
    if n.op == "ite":
        return _actions(n.args[1], outputs)
    if n.op == "and":
        a, b = _actions(n.args[0], outputs), _actions(n.args[1], outputs)
        return (a or []) + (b or []) if (a or b) else None
    if n.op.startswith("rel:"):
        op = n.op[4:]
        left, right = n.args
        flip = {"<": ">", "<=": ">=", ">": "<", ">=": "<=", "=": "=", "!=": "!="}
        if left.op != "id" and right.op == "id":
            left, right, op = right, left, flip[op]
        if left.op == "id" and left.value in outputs and _num(right) is not None:
            v = _num(right)
            if op in ("<", "<="):
                return [Action(left.value, "clamp_max", v)]
            if op in (">", ">="):
                return [Action(left.value, "clamp_min", v)]
            if op == "=":
                return [Action(left.value, "set", v)]
    return None


def derive(reqid: str, text: str, outputs: list[str]) -> Fallback:
    req = fretish.parse(text)
    acts = _actions(req.response, set(outputs)) if req.response else None
    if not acts:
        return Fallback(reqid, text, [], "no automatic fallback: response is not a simple "
                                         "output assignment; Shield will only log")
    note = ""
    if any(a.kind != "set" for a in acts) and any(a.value != int(a.value) for a in acts):
        note = "strict bound: clamping to the limit value itself"
    return Fallback(reqid, text, acts, note)


def derive_all(requirements: list[tuple[str, str]], outputs: list[str]) -> list[Fallback]:
    return [derive(rid, text, outputs) for rid, text in requirements]
