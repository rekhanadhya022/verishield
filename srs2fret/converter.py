"""SRS sentence -> FRETish, using a local LLM served by Ollama.

Every LLM answer is checked with srs2fret.fretish. If the check fails, the
error is given back to the LLM and it tries again (at most `max_attempts`).
Nothing here is trusted until the engineer accepts it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import fret, fretish
from .dataset import FretRequirement, Variable

DEFAULT_MODEL = "qwen2.5-coder:7b"

SYSTEM_PROMPT = """You translate one software requirement written in plain English into FRETish, \
the structured requirement language of NASA FRET.

FRETish template (parts in [ ] are optional, keep this order):
  [scope] [condition] <component> shall [timing] satisfy <response>

scope:     in <mode> mode | only in <mode> mode | while <expr> | after <expr> | before <expr>
condition: whenever <expr> | upon <expr> | when <expr> | if <expr> | unless <expr>
           (several conditions may be joined: "when a, and when b")
timing:    always | never | eventually | immediately | initially | finally |
           at the next timepoint | within <N> <unit> | for <N> <unit> | after <N> <unit> |
           until <expr> | before <expr>
           units: ticks, milliseconds, seconds, minutes, hours
response:  a boolean expression

Expressions:
  boolean:    !x   x & y   x | y   x => y   x <=> y   if x then y   true   false
  comparison: =  !=  <  <=  >  >=          (single "=" means equality; numbers only)
  arithmetic: +  -  *  /  ^  mod
  functions:  absReal(x) for absolute value (do NOT write abs)
A boolean variable is used directly: write  valve  or  !valve,
never  valve = true  or  valve = false.

Rules:
1. Output exactly one line: the FRETish requirement. No explanation, no quotes, no code block.
2. Use the component name given to you.
3. Use ONLY the variable names in the given list, spelled exactly as listed (case matters).
4. Do not invent variables or numbers that are not in the requirement.
5. If the requirement says something must hold at all times, use "always".
"""

# Hand-written UAV examples (not part of any evaluation set).
BUILTIN_EXAMPLES: list[tuple[str, str, list[Variable], str]] = [
    (
        "The altitude of the UAV shall never exceed 120 metres.",
        "UAV",
        [Variable("altitude", "double", "Input")],
        "UAV shall always satisfy altitude <= 120",
    ),
    (
        "When the battery level falls below 15 percent, the flight controller shall command "
        "return to launch within 2 seconds.",
        "flight_controller",
        [Variable("battery_pct", "double", "Input"), Variable("rtl_cmd", "boolean", "Output")],
        "when battery_pct < 15 the flight_controller shall within 2 seconds satisfy rtl_cmd",
    ),
    (
        "In hover mode, the horizontal speed shall remain below 2 m/s.",
        "UAV",
        [Variable("hover", "boolean", "Mode"), Variable("speed_mps", "double", "Input")],
        "in hover mode UAV shall always satisfy speed_mps < 2",
    ),
]


@dataclass
class Attempt:
    raw: str
    fretish: str
    message: str
    ok: bool


@dataclass
class ConversionResult:
    srs_text: str
    fretish: str = ""
    ok: bool = False
    repaired: bool = False      # True if the accepted text came from the rule-based repair
    attempts: list[Attempt] = field(default_factory=list)


def format_variables(variables: list[Variable]) -> str:
    lines = []
    for v in sorted(variables, key=lambda v: v.name):
        info = ", ".join(x for x in (v.data_type, v.id_type) if x)
        desc = f" - {v.description}" if v.description else ""
        lines.append(f"- {v.name}" + (f" ({info})" if info else "") + desc)
    return "\n".join(lines) if lines else "(none given)"


def user_message(srs_text: str, component: str, variables: list[Variable]) -> str:
    return (f"Component: {component}\n"
            f"Variables:\n{format_variables(variables)}\n"
            f"Requirement: {srs_text}")


_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")
_PREFIX_RE = re.compile(r"^(fretish|answer|output|requirement)\s*:\s*", re.IGNORECASE)


def clean_output(raw: str) -> str:
    """Take the first meaningful line of an LLM answer and strip decoration."""
    text = _FENCE_RE.sub("", raw.strip())
    for line in text.splitlines():
        line = line.strip().strip("`").strip()
        if not line:
            continue
        line = _PREFIX_RE.sub("", line)
        if len(line) >= 2 and line[0] == line[-1] and line[0] in "\"'":
            line = line[1:-1].strip()
        return line
    return ""


def select_examples(target: FretRequirement, pool: list[FretRequirement], k: int = 5) -> list[FretRequirement]:
    """Pick k examples from OTHER projects (no leakage), preferring varied timing words."""
    candidates = [p for p in pool
                  if p.project != target.project and p.reqid != target.reqid and p.rationale
                  and fretish.check(p.fulltext).ok]
    candidates.sort(key=lambda p: (p.project, p.reqid))
    chosen: list[FretRequirement] = []
    seen_timing: set[str] = set()
    for p in candidates:
        timing = fretish.parse(p.fulltext).timing.split(" ")[0] if p.fulltext else ""
        if timing not in seen_timing:
            chosen.append(p)
            seen_timing.add(timing)
        if len(chosen) == k:
            return chosen
    for p in candidates:
        if len(chosen) == k:
            break
        if p not in chosen:
            chosen.append(p)
    return chosen


def build_messages(srs_text: str, component: str, variables: list[Variable],
                   examples: list[FretRequirement]) -> list[dict]:
    msgs = [{"role": "system", "content": SYSTEM_PROMPT}]
    for text, comp, vars_, answer in BUILTIN_EXAMPLES:
        msgs.append({"role": "user", "content": user_message(text, comp, vars_)})
        msgs.append({"role": "assistant", "content": answer})
    for ex in examples:
        used = fretish.parse(ex.fulltext).identifiers
        ex_vars = [v for v in ex.variables if v.name in used] or ex.variables[:10]
        msgs.append({"role": "user", "content": user_message(ex.rationale, ex.component, ex_vars)})
        msgs.append({"role": "assistant", "content": ex.fulltext})
    msgs.append({"role": "user", "content": user_message(srs_text, component, variables)})
    return msgs


def _chat(model: str, messages: list[dict], temperature: float) -> str:
    import ollama  # imported here so tests do not need the server
    resp = ollama.chat(model=model, messages=messages,
                       options={"temperature": temperature, "num_predict": 200})
    return resp["message"]["content"]


RETRY_TEMPERATURE_STEP = (0.0, 0.4, 0.7)   # added to the base temperature per attempt

_BOOL_TYPES = {"boolean", "bool"}


def repair_boolean_comparisons(text: str, variables: list[Variable]) -> str:
    """Rewrite  b = true -> b,  b = false -> !b  (and != forms) for BOOLEAN variables only.

    FRET does not allow comparing with true/false; these rewrites keep the meaning exactly.
    """
    bools = {v.name for v in variables if v.data_type.lower() in _BOOL_TYPES}
    if not bools:
        return text
    names = "|".join(re.escape(n) for n in sorted(bools, key=len, reverse=True))

    def sub(m: re.Match) -> str:
        name = m.group("n1") or m.group("n2")
        op, lit = m.group("op1") or m.group("op2"), (m.group("l1") or m.group("l2")).lower()
        positive = (lit == "true") == (op == "=")
        return name if positive else f"!{name}"

    pattern = re.compile(
        rf"\b(?P<n1>{names})\s*(?P<op1>!=|=)\s*(?P<l1>true|false)\b"
        rf"|\b(?P<l2>true|false)\s*(?P<op2>!=|=)\s*(?P<n2>{names})\b", re.IGNORECASE)
    return pattern.sub(sub, text)


def fret_validate(text: str) -> str:
    """Return '' if NASA FRET accepts the text, else FRET's error message."""
    [res] = fret.formalize([text])
    return "" if res["ok"] else f"NASA FRET rejected it: {res.get('error', 'unknown error')}"


def default_validator():
    return fret_validate if fret.available() else None


def convert(srs_text: str, component: str, variables: list[Variable],
            examples: list[FretRequirement] | None = None, *,
            model: str = DEFAULT_MODEL, temperature: float = 0.0,
            max_attempts: int = 3, chat=_chat, validator="default") -> ConversionResult:
    """`validator`: callable(text) -> '' or error. "default" uses NASA FRET when available."""
    if validator == "default":
        validator = default_validator()
    result = ConversionResult(srs_text=srs_text)
    messages = build_messages(srs_text, component, variables, examples or [])
    known = {v.name for v in variables}

    def validate(text: str) -> tuple[str, bool]:
        check = fretish.check(text, known)
        message, ok = check.message(), check.ok
        if ok and validator:
            fret_error = validator(text)
            if fret_error:
                message, ok = fret_error, False
        return message, ok

    for attempt in range(max_attempts):
        step = RETRY_TEMPERATURE_STEP[min(attempt, len(RETRY_TEMPERATURE_STEP) - 1)]
        raw = chat(model, messages, temperature + step)
        candidate = clean_output(raw)
        message, ok = validate(candidate)
        result.attempts.append(Attempt(raw, candidate, message, ok))
        if not ok:
            repaired = repair_boolean_comparisons(candidate, variables)
            if repaired != candidate:
                r_message, r_ok = validate(repaired)
                result.attempts.append(Attempt("", repaired, "auto-repair (boolean comparison): "
                                               + r_message, r_ok))
                if r_ok:
                    result.fretish, result.ok, result.repaired = repaired, True, True
                    return result
        if ok:
            result.fretish, result.ok = candidate, True
            return result
        messages = messages + [
            {"role": "assistant", "content": candidate},
            {"role": "user", "content": f"That is not valid. {message}. "
                                        f"Reply again with only the corrected FRETish line."},
        ]
    result.fretish = result.attempts[-1].fretish if result.attempts else ""
    return result
