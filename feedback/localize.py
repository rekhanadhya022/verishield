"""Map a requirement violation to ranked code lines.

Two signals are combined:
  1. Static backward slice from the outputs named in the requirement's response
     (out->X = ...  ->  variables on the right  ->  their assignments  ->  enclosing ifs).
  2. Spectrum-based fault localisation (Ochiai) over many traces: lines executed
     more in traces that violate the requirement than in traces that satisfy it.

score = Ochiai, but lines outside the slice are ranked after lines inside it.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from reqcode import ptltl, tracecheck
from srs2fret import fretish
from . import instrument

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "build" / "localize"

_ASSIGN = re.compile(r"(?:\bout->|\b)([A-Za-z_]\w*)\s*(?<![=!<>])=(?!=)\s*(.*?);")
_IDENT = re.compile(r"\b[A-Za-z_]\w*\b")
_C_WORDS = {"if", "else", "true", "false", "bool", "int", "double", "return", "in", "out", "prev"}


@dataclass
class RankedLine:
    line: int
    code: str
    score: float
    in_slice: bool
    failed_hits: int
    passed_hits: int


def _enclosing_ifs(lines: list[str]) -> dict[int, list[int]]:
    """line -> list of enclosing 'if' line numbers (by brace nesting)."""
    stack: list[int | None] = []
    out: dict[int, list[int]] = {}
    for ln, text in enumerate(lines, 1):
        code = re.sub(r"/\*.*?\*/|//.*$", "", text)
        out[ln] = [x for x in stack if x is not None]
        for ch in code:
            if ch == "{":
                stack.append(ln if re.match(r"\s*(?:\}\s*else\s+)?if\b", code) else None)
            elif ch == "}" and stack:
                stack.pop()
    return out


def static_slice(src: str, outputs: set[str]) -> set[int]:
    lines = src.splitlines()
    assigns: dict[str, list[tuple[int, set[str]]]] = {}
    for ln, text in enumerate(lines, 1):
        code = re.sub(r"/\*.*?\*/|//.*$", "", text)
        for m in _ASSIGN.finditer(code):
            rhs_ids = set(_IDENT.findall(m.group(2))) - _C_WORDS
            assigns.setdefault(m.group(1), []).append((ln, rhs_ids))
    enclosing = _enclosing_ifs(lines)

    wanted, seen, result = set(outputs), set(), set()
    while wanted:
        var = wanted.pop()
        if var in seen:
            continue
        seen.add(var)
        for ln, rhs in assigns.get(var, []):
            result.add(ln)
            wanted |= rhs
            for if_ln in enclosing.get(ln, []):
                result.add(if_ln)
                cond = re.sub(r"/\*.*?\*/|//.*$", "", lines[if_ln - 1])
                wanted |= set(_IDENT.findall(cond)) - _C_WORDS
    return result


_TRUE_WORDS = {"true", "1"}
_FALSE_WORDS = {"false", "0"}


def expected_value_sites(src: str, expected: dict[str, float], slice_lines: set[int]) -> dict[int, float]:
    """Lines that would PRODUCE the value the requirement expects, and the ifs guarding them.

    expected: output -> value the requirement needs (from the Shield fallback, e.g. valve_2 -> 0).
    Follows out->X = v; to the assignments of v with a literal of the right value.
    Returns line -> bonus (guarding if: 1.0, assignment: 0.5).
    """
    lines = src.splitlines()
    enclosing = _enclosing_ifs(lines)
    bonus: dict[int, float] = {}
    for out, value in expected.items():
        want = _TRUE_WORDS if value else _FALSE_WORDS
        # variables whose value flows directly into the output
        carriers = {out}
        for ln, text in enumerate(lines, 1):
            m = re.search(rf"\bout->{re.escape(out)}\s*=\s*([A-Za-z_]\w*)\s*[;&|]", text)
            if m:
                carriers.add(m.group(1))
        for ln, text in enumerate(lines, 1):
            if ln not in slice_lines:
                continue
            code = re.sub(r"/\*.*?\*/|//.*$", "", text)
            for var in carriers:
                m = re.search(rf"\b{re.escape(var)}\s*=\s*(\w+)\s*;", code)
                if m and m.group(1).lower() in want:
                    bonus[ln] = max(bonus.get(ln, 0), 0.5)
                    for if_ln in enclosing.get(ln, []):
                        bonus[if_ln] = max(bonus.get(if_ln, 0), 1.0)
    return bonus


def response_outputs(fretish_text: str, outputs: list[str]) -> set[str]:
    req = fretish.parse(fretish_text)
    return (req.response.identifiers() if req.response else set()) & set(outputs)


def spectrum(target_dir: Path, controller_src: str, formula, traces: list, spec: dict,
             tag: str = "spec") -> tuple[list[set[int]], list[bool]]:
    """Coverage per trace and whether the trace violates the formula."""
    work = WORK / f"{spec['name']}_{tag}"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    for f in set(spec["sources"]) | set(spec.get("copy", [])):
        shutil.copy(target_dir / f, work / f)
    ctl = spec["controller"]["source"]
    (work / ctl).write_text(instrument.instrument(controller_src), encoding="utf-8")
    exe = work / "cov.exe"
    cmd = tracecheck.find_cc() + ["-std=c99", "-O0", "-DVS_COVERAGE", "-Wno-unused-variable",
                                  *[str(work / s) for s in spec["sources"]], "-o", str(exe)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError("instrumented build failed:\n" + proc.stderr[-2000:])
    cov: list[set[int]] = []
    outs = tracecheck.run_program_batch(exe, spec["inputs"], [t for _, t in traces], coverage=cov)
    failed = [ptltl.first_violation(formula, o) is not None for o in outs]
    return cov, failed


def rank(controller_src: str, cov: list[set[int]], failed: list[bool], slice_lines: set[int],
         bonus: dict[int, float] | None = None) -> list[RankedLine]:
    bonus = bonus or {}
    total_failed = sum(failed)
    lines = controller_src.splitlines()
    candidates = set().union(*cov) if cov else set()
    out = []
    for ln in candidates:
        if ln < 1 or ln > len(lines):
            continue
        ef = sum(1 for c, f in zip(cov, failed) if f and ln in c)
        ep = sum(1 for c, f in zip(cov, failed) if not f and ln in c)
        denom = math.sqrt(total_failed * (ef + ep)) if total_failed and (ef + ep) else 0
        score = (ef / denom if denom else 0.0) + bonus.get(ln, 0.0)
        out.append(RankedLine(ln, lines[ln - 1].strip(), round(score, 4), ln in slice_lines, ef, ep))
    # lines never executed can still be the fault (e.g. a guarded assignment that never ran)
    for ln, b in bonus.items():
        if ln not in candidates and 1 <= ln <= len(lines):
            out.append(RankedLine(ln, lines[ln - 1].strip(), round(b, 4), ln in slice_lines, 0, 0))
    out.sort(key=lambda r: (not r.in_slice, -r.score, r.line))
    return out


def localize(target_dir: Path, reqid: str, controller_src: str | None = None,
             traces: list | None = None, requirements: list | None = None) -> dict:
    spec = json.loads((target_dir / "target.json").read_text(encoding="utf-8"))
    src = controller_src if controller_src is not None else \
        (target_dir / spec["controller"]["source"]).read_text(encoding="utf-8")
    reqs = requirements or tracecheck.load_requirements(spec)
    req, formula = next((r, f) for r, f in reqs if r.reqid == reqid)
    traces = traces or tracecheck.build_traces(spec["inputs"], 200, 40, 1)
    cov, failed = spectrum(target_dir, src, formula, traces, spec, tag=re.sub(r"\W", "_", reqid))
    sl = static_slice(src, response_outputs(req.fulltext, spec["outputs"]))
    from shield import fallback as fb
    fbk = fb.derive(reqid, req.fulltext, spec["outputs"])
    expected = {a.output: a.value for a in fbk.actions if a.kind == "set"}
    bonus = expected_value_sites(src, expected, sl)
    ranked = rank(src, cov, failed, sl, bonus)
    return {"reqid": reqid, "fretish": req.fulltext, "failed_traces": sum(failed),
            "traces": len(failed), "slice": sorted(sl), "ranking": [r.__dict__ for r in ranked]}
