"""Requirement-code check by trace testing.

1. Compile the target C code with its trace harness.
2. Generate input traces (random + simultaneous-edge traces).
3. Run the program and record inputs + outputs at every step.
4. Formalise each requirement with NASA FRET (past-time formula).
5. Evaluate each formula on each trace; a False value is a mismatch.

Usage:
    python -m reqcode.tracecheck targets/liquid_mixer [--traces 200] [--length 40]
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import random
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from srs2fret import dataset, fret
from . import ptltl

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
RESULTS = ROOT / "eval" / "results"


# ---------------------------------------------------------------- compiler

def find_cc() -> list[str]:
    """Return a C compiler command. Prefers gcc/clang on PATH, then GHC's bundled clang."""
    for name in ("gcc", "clang", "cc"):
        p = shutil.which(name)
        if p:
            return [p]
    ghc_root = Path(os.environ.get("GHCUP_INSTALL_BASE_PREFIX", "C:\\")) / "ghcup" / "ghc"
    for clang in sorted(ghc_root.glob("*/**/mingw/bin/clang.exe"), reverse=True):
        return [str(clang)]
    raise RuntimeError("No C compiler found (install GHC via GHCup, or gcc).")


def compile_target(target_dir: Path, sources: list[str], out_name: str) -> Path:
    BUILD.mkdir(exist_ok=True)
    exe = BUILD / (out_name + (".exe" if os.name == "nt" else ""))
    cmd = find_cc() + ["-std=c99", "-O1", "-Wall", "-Wno-unused-variable",
                       *[str(target_dir / s) for s in sources], "-o", str(exe)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError("Compilation failed:\n" + proc.stderr)
    return exe


# ---------------------------------------------------------------- traces

def random_traces(inputs: list[str], count: int, length: int, seed: int = 1,
                  toggle_p: float = 0.15) -> list[list[dict]]:
    rng = random.Random(seed)
    traces = []
    for _ in range(count):
        state = {k: rng.random() < 0.2 for k in inputs}
        tr = []
        for _ in range(length):
            for k in inputs:
                if rng.random() < toggle_p:
                    state[k] = not state[k]
            tr.append(dict(state))
        traces.append(tr)
    return traces


def edge_traces(inputs: list[str]) -> list[list[dict]]:
    """For each pair of inputs: both rise together, then hold, then fall.

    Finds conflicts that random traces rarely hit (e.g. start and emergency at once).
    """
    traces = []
    zero = {k: False for k in inputs}
    for a, b in itertools.combinations(inputs, 2):
        both = {**zero, a: True, b: True}
        traces.append([dict(zero), dict(both), dict(both), dict(zero), dict(zero)])
    for a in inputs:
        one = {**zero, a: True}
        traces.append([dict(one), dict(one), dict(zero), dict(one), dict(zero)])
    return traces


def run_program(exe: Path, inputs: list[str], trace: list[dict]) -> list[dict]:
    return run_program_batch(exe, inputs, [trace])[0]


def run_program_batch(exe: Path, inputs: list[str], traces: list[list[dict]],
                      timeout: float = 120, coverage: list | None = None) -> list[list[dict]]:
    """Run many traces in one process; the harness resets the controller on '#reset'.

    If `coverage` is a list, the set of executed source lines of each trace is appended
    to it (needs a binary built with VS_COVERAGE and an instrumented controller)."""
    lines = [",".join(inputs)]
    for i, tr in enumerate(traces):
        if i:
            lines.append("#reset")
        lines += [",".join(str(int(s[k])) for k in inputs) for s in tr]
    proc = subprocess.run([str(exe)], input="\n".join(lines) + "\n",
                          capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"Program failed (exit {proc.returncode}): {proc.stderr}")
    rows = proc.stdout.strip().splitlines()
    header = rows[0].split(",")
    out: list[list[dict]] = [[]]
    for r in rows[1:]:
        if r.startswith("#cov"):
            if coverage is not None:
                coverage.append({int(x) for x in r.split()[1:]})
            continue
        if r.startswith("#"):
            out.append([])
            continue
        out[-1].append({h: bool(int(v)) for h, v in zip(header, r.split(","))})
    if len(out) != len(traces):
        raise RuntimeError(f"expected {len(traces)} traces back, got {len(out)}")
    return out


# ---------------------------------------------------------------- check

@dataclass
class Mismatch:
    reqid: str
    fretish: str
    trace_id: str
    step: int
    state: dict
    previous_state: dict | None
    window_start: int = 0
    window: list[dict] = field(default_factory=list)   # steps leading up to the failure


@dataclass
class CheckReport:
    target: str
    requirements: int
    traces: int
    steps: int
    mismatches: list[Mismatch] = field(default_factory=list)
    outputs: dict = field(default_factory=dict, repr=False)   # trace id -> recorded trace

    def by_requirement(self) -> dict[str, list[Mismatch]]:
        out: dict[str, list[Mismatch]] = {}
        for m in self.mismatches:
            out.setdefault(m.reqid, []).append(m)
        return out


def load_requirements(spec: dict) -> list[tuple]:
    """(requirement, parsed pt formula) for the target's FRET project."""
    reqs = [r for r in dataset.load_all() if r.project == spec["fret_project"]]
    formal = fret.formalize([r.fulltext for r in reqs])
    return [(r, ptltl.parse(f["pt"])) for r, f in zip(reqs, formal) if f["ok"]]


def build_traces(inputs: list[str], n_random: int, length: int, seed: int) -> list[tuple[str, list[dict]]]:
    traces = [(f"edge-{i}", t) for i, t in enumerate(edge_traces(inputs))]
    traces += [(f"rand-{i}", t) for i, t in enumerate(random_traces(inputs, n_random, length, seed))]
    return traces


def check_target(target_dir: Path, n_random: int = 200, length: int = 40, seed: int = 1,
                 sources: list[str] | None = None, exe_name: str | None = None,
                 requirements: list[tuple] | None = None,
                 traces: list[tuple[str, list[dict]]] | None = None) -> CheckReport:
    spec = json.loads((target_dir / "target.json").read_text(encoding="utf-8"))
    exe = compile_target(target_dir, sources or spec["sources"], exe_name or spec["name"])
    inputs = spec["inputs"]
    parsed = requirements if requirements is not None else load_requirements(spec)
    traces = traces if traces is not None else build_traces(inputs, n_random, length, seed)

    report = CheckReport(spec["name"], len(parsed), len(traces), 0)
    outputs = run_program_batch(exe, inputs, [t for _, t in traces])
    report.outputs = {tid: tout for (tid, _), tout in zip(traces, outputs)}
    for (tid, _), tout in zip(traces, outputs):
        report.steps += len(tout)
        for req, formula in parsed:
            step = ptltl.first_violation(formula, tout)
            if step is not None:
                start = max(0, step - 5)
                report.mismatches.append(Mismatch(
                    req.reqid, req.fulltext, tid, step, tout[step],
                    tout[step - 1] if step > 0 else None,
                    start, tout[start:step + 1]))
    return report


def summarise(report: CheckReport) -> str:
    lines = [f"Target {report.target}: {report.requirements} requirements, "
             f"{report.traces} traces, {report.steps} steps"]
    by = report.by_requirement()
    if not by:
        lines.append("No mismatches found.")
    for reqid, ms in sorted(by.items()):
        first = min(ms, key=lambda m: (len(m.trace_id), m.step))
        true_inputs = [k for k, v in first.state.items() if v]
        lines.append(f"  MISMATCH {reqid}: {len(ms)} trace(s) | {first.fretish}")
        lines.append(f"     first seen: trace {first.trace_id} step {first.step}, true signals: {true_inputs}")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("target", type=Path)
    ap.add_argument("--traces", type=int, default=200)
    ap.add_argument("--length", type=int, default=40)
    ap.add_argument("--seed", type=int, default=1)
    args = ap.parse_args()
    rep = check_target(args.target, args.traces, args.length, args.seed)
    print(summarise(rep))
    RESULTS.mkdir(parents=True, exist_ok=True)
    out = RESULTS / f"reqcode_{rep.target}_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.write_text(json.dumps({
        "target": rep.target, "requirements": rep.requirements, "traces": rep.traces,
        "steps": rep.steps, "mismatches": [m.__dict__ for m in rep.mismatches]}, indent=2),
        encoding="utf-8")
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
