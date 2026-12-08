"""Seed faults into target C code (mutation testing) and measure detection.

Each mutant changes ONE place in the code. A mutant is:
  killed      - the requirement-code check reports a new mismatch (fault found)
  survived    - behaviour changed (outputs differ) but no requirement was violated
  equivalent  - outputs identical to the original on every trace (cannot be found by any test)
  invalid     - does not compile

Detection rate = killed / (killed + survived). "Survived" mutants point at behaviour
that the requirements do not constrain (possible gaps in the SRS).

Usage:
    python -m reqcode.mutate targets/liquid_mixer [--traces 200] [--length 40]
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from . import tracecheck

ROOT = Path(__file__).resolve().parents[1]
MUTANTS_DIR = ROOT / "build" / "mutants"


# ---------------------------------------------------------------- code scanning

_SKIP_RE = re.compile(r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|^\s*#[^\n]*',
                      re.DOTALL | re.MULTILINE)
_TOKEN_RE = re.compile(r"&&|\|\||==|!=|<=|>=|(?<![<>=!-])[<>](?![=<>])|!(?!=)|\btrue\b|\bfalse\b")

_REPLACEMENTS = {
    "&&": ["||"], "||": ["&&"],
    "==": ["!="], "!=": ["=="],
    "<": ["<=", ">="], "<=": ["<", ">"], ">": [">=", "<="], ">=": [">", "<"],
    "true": ["false"], "false": ["true"],
    "!": [""],
}
_OPERATOR_NAME = {
    "&&": "logical operator", "||": "logical operator", "==": "relational operator",
    "!=": "relational operator", "<": "relational operator", "<=": "relational operator",
    ">": "relational operator", ">=": "relational operator", "true": "boolean constant",
    "false": "boolean constant", "!": "negation removed",
}
_ASSIGN_LINE_RE = re.compile(r"^(\s*)([A-Za-z_][\w.\->\[\]]*\s*=[^=].*;)(\s*(?:/\*.*\*/)?\s*)$")


@dataclass
class Mutant:
    id: str
    file: str
    line: int
    kind: str
    original: str
    mutated: str


def _code_mask(src: str) -> list[bool]:
    """True for characters that are real code (not comment, string or preprocessor line)."""
    mask = [True] * len(src)
    for m in _SKIP_RE.finditer(src):
        for i in range(m.start(), m.end()):
            mask[i] = False
    return mask


def _line_of(src: str, pos: int) -> int:
    return src.count("\n", 0, pos) + 1


def generate(file: str, src: str) -> list[tuple[Mutant, str]]:
    mask = _code_mask(src)
    lines = src.splitlines(keepends=True)
    out: list[tuple[Mutant, str]] = []

    # operator / constant replacements
    for m in _TOKEN_RE.finditer(src):
        if not mask[m.start()]:
            continue
        tok = m.group()
        for rep in _REPLACEMENTS[tok]:
            new_src = src[:m.start()] + rep + src[m.end():]
            ln = _line_of(src, m.start())
            mut_line = new_src.splitlines()[ln - 1]
            out.append((Mutant("", file, ln, _OPERATOR_NAME[tok] + f" {tok} -> {rep or '(none)'}",
                               lines[ln - 1].rstrip(), mut_line.rstrip()), new_src))

    # statement deletion (assignments only)
    offset = 0
    for ln, line in enumerate(lines, 1):
        if mask[offset] if offset < len(mask) else False:
            m = _ASSIGN_LINE_RE.match(line.rstrip("\n"))
            if m and not re.match(r"\s*(static|const|bool|int|double|float|char|lm_\w+)\b", line):
                new_line = f"{m.group(1)}/* deleted: {m.group(2)} */{m.group(3)}\n"
                new_src = "".join(lines[:ln - 1] + [new_line] + lines[ln:])
                out.append((Mutant("", file, ln, "statement deleted", line.rstrip(), new_line.rstrip()),
                            new_src))
        offset += len(line)

    for i, (mut, _) in enumerate(out, 1):
        mut.id = f"M{i:03d}"
    return out


# ---------------------------------------------------------------- run

def _output_signature(report: tracecheck.CheckReport, outputs: list[str]) -> dict:
    return {tid: [tuple(s[o] for o in outputs) for s in tr] for tid, tr in report.outputs.items()}


def run(target_dir: Path, n_random: int = 200, length: int = 40, seed: int = 1) -> dict:
    spec = json.loads((target_dir / "target.json").read_text(encoding="utf-8"))
    reqs = tracecheck.load_requirements(spec)
    traces = tracecheck.build_traces(spec["inputs"], n_random, length, seed)

    base = tracecheck.check_target(target_dir, requirements=reqs, traces=traces)
    base_pairs = {(m.reqid, m.trace_id) for m in base.mismatches}
    base_sig = _output_signature(base, spec["outputs"])

    rows = []
    for file in spec["mutate"]:
        src = (target_dir / file).read_text(encoding="utf-8")
        for mut, new_src in generate(file, src):
            work = MUTANTS_DIR / spec["name"] / mut.id
            if work.exists():
                shutil.rmtree(work)
            work.mkdir(parents=True)
            for f in set(spec["sources"]) | set(spec.get("copy", [])) | {"target.json"}:
                shutil.copy(target_dir / f, work / f)
            (work / file).write_text(new_src, encoding="utf-8")
            row = asdict(mut)
            try:
                rep = tracecheck.check_target(work, requirements=reqs, traces=traces,
                                              exe_name=f"{spec['name']}_{mut.id}")
            except RuntimeError as e:
                row.update(status="invalid", error=str(e)[:300], new_violations=[])
                rows.append(row)
                continue
            new_pairs = {(m.reqid, m.trace_id) for m in rep.mismatches} - base_pairs
            new_reqs = sorted({r for r, _ in new_pairs})
            if new_pairs:
                status = "killed"
            elif _output_signature(rep, spec["outputs"]) == base_sig:
                status = "equivalent"
            else:
                status = "survived"
            row.update(status=status, new_violations=new_reqs)
            rows.append(row)
            print(f"{mut.id} {status:<10} line {mut.line:<3} {mut.kind:<40} {','.join(new_reqs)}", flush=True)

    counts = {s: sum(r["status"] == s for r in rows) for s in ("killed", "survived", "equivalent", "invalid")}
    relevant = counts["killed"] + counts["survived"]
    return {
        "target": spec["name"], "traces": len(traces), "mutants": len(rows), **counts,
        "detection_rate": counts["killed"] / relevant if relevant else None,
        "baseline_mismatched_requirements": sorted({m.reqid for m in base.mismatches}),
        "rows": rows,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("target", type=Path)
    ap.add_argument("--traces", type=int, default=200)
    ap.add_argument("--length", type=int, default=40)
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args()
    res = run(args.target, args.traces, args.length, args.seed)
    print(f"\n=== Fault seeding: {res['target']} ===")
    print(f"mutants {res['mutants']}: killed {res['killed']}, survived {res['survived']}, "
          f"equivalent {res['equivalent']}, invalid {res['invalid']}")
    if res["detection_rate"] is not None:
        print(f"detection rate (killed / behaviour-changing): {res['detection_rate']:.1%}")
    out = tracecheck.RESULTS / f"mutation_{res['target']}_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
