"""Evaluate the Shield on the original target and on seeded faults (killed mutants).

For each program version and trace:
  raw outputs    - what the controller wanted to send
  final outputs  - what the Shield released
Metrics:
  block rate         = (req, trace) violations on raw outputs that are gone on final outputs
                       / all (req, trace) violations on raw outputs
  monitor agreement  = steps where Copilot fired == steps where our independent ptLTL
                       evaluator says the per-step formula is false (on raw outputs)
  latency            = time of monitors + Shield per step (ns), mean / p99 / max
  false blocks       = steps where the Shield changed an output on a version with no violation

Usage:
    python -m shield.evaluate targets/liquid_mixer [--mutants N]
"""

from __future__ import annotations

import argparse
import json
import statistics
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from reqcode import ptltl, tracecheck
from . import build as sb

ROOT = Path(__file__).resolve().parents[1]


def run_trace(exe: Path, inputs: list[str], trace: list[dict]) -> list[dict]:
    lines = [",".join(inputs)] + [",".join(str(int(s[k])) for k in inputs) for s in trace]
    proc = subprocess.run([str(exe)], input="\n".join(lines) + "\n", capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr)
    rows = proc.stdout.strip().splitlines()
    head = rows[0].split(",")
    out = []
    for r in rows[1:]:
        vals = dict(zip(head, r.split(",")))
        out.append(vals)
    return out


def split(row: dict, inputs: list[str], outputs: list[str]) -> tuple[dict, dict, list[str], int]:
    ins = {k: bool(int(row[k])) for k in inputs}
    final = {**ins, **{o: bool(int(row[o])) for o in outputs}}
    raw = {**ins, **{o: bool(int(row["raw_" + o])) for o in outputs}}
    fired = [] if row["fired"] == "-" else row["fired"].split(";")
    return raw, final, fired, int(row["step_ns"])


def evaluate_version(exe: Path, spec: dict, reqs: list[sb.ShieldRequirement], traces: list,
                     workers: int = 8) -> dict:
    inputs, outputs = spec["inputs"], spec["outputs"]
    full = {r.reqid: ptltl.parse(r.pt) for r in reqs}
    body = {r.reqid: ptltl.parse(r.body) for r in reqs}
    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(lambda t: run_trace(exe, inputs, t[1]), traces))

    raw_viol, final_viol, ns = set(), set(), []
    agree = disagree = 0
    changed_steps = 0
    for (tid, _), rows in zip(traces, results):
        parsed = [split(r, inputs, outputs) for r in rows]
        raw_tr = [p[0] for p in parsed]
        fin_tr = [p[1] for p in parsed]
        ns += [p[3] for p in parsed]
        changed_steps += sum(1 for p in parsed if p[0] != p[1])
        for rid in full:
            if ptltl.first_violation(full[rid], raw_tr) is not None:
                raw_viol.add((rid, tid))
            if ptltl.first_violation(full[rid], fin_tr) is not None:
                final_viol.add((rid, tid))
        # monitor agreement: Copilot fired vs Python evaluation of the per-step body.
        # Copilot observes raw outputs at the current step, but its history of outputs is the
        # raw history too, so compare against the body evaluated on the raw trace.
        for rid, f in body.items():
            py = ptltl.evaluate(f, raw_tr)
            for step, p in enumerate(parsed):
                if (rid in p[2]) == (not py[step]):
                    agree += 1
                else:
                    disagree += 1
    return {"raw_violations": sorted(raw_viol), "final_violations": sorted(final_viol),
            "blocked": len(raw_viol - final_viol), "residual": sorted(final_viol),
            "new_on_final": sorted(final_viol - raw_viol), "steps": len(ns), "changed_steps": changed_steps,
            "agree": agree, "disagree": disagree, "ns": ns}


def run(target_dir: Path, max_mutants: int | None = None, n_random: int = 200, length: int = 40) -> dict:
    spec = json.loads((target_dir / "target.json").read_text(encoding="utf-8"))
    base = sb.build(target_dir)
    reqs, mon = base["requirements"], base["monitors"]
    traces = tracecheck.build_traces(spec["inputs"], n_random, length, 1)

    versions = [("original", base["shielded"])]
    muts = sorted(tracecheck.RESULTS.glob(f"mutation_{spec['name']}_*.json"), key=lambda p: p.stat().st_mtime)
    if muts:
        from reqcode.mutate import generate
        mres = json.loads(muts[-1].read_text(encoding="utf-8"))
        src = (target_dir / spec["controller"]["source"]).read_text(encoding="utf-8")
        gen = {m.id: s for m, s in generate(spec["controller"]["source"], src)}
        killed = [r["id"] for r in mres["rows"] if r["status"] == "killed" and r["id"] in gen]
        for mid in killed[:max_mutants]:
            p = ROOT / "build" / "shield" / "mutants" / f"{mid}.c"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(gen[mid], encoding="utf-8")
            b = sb.build(target_dir, source_override=p, monitors_dir=mon, name=f"{spec['name']}_{mid}")
            versions.append((mid, b["shielded"]))

    rows, all_ns = [], []
    tot_raw = tot_blocked = agree = disagree = 0
    for vid, exe in versions:
        r = evaluate_version(exe, spec, reqs, traces)
        all_ns += r["ns"]
        tot_raw += len(r["raw_violations"])
        tot_blocked += r["blocked"]
        agree += r["agree"]
        disagree += r["disagree"]
        residual_reqs = sorted({x[0] for x in r["residual"]})
        rows.append({"version": vid, "raw_violations": len(r["raw_violations"]), "blocked": r["blocked"],
                     "residual": len(r["residual"]), "residual_requirements": residual_reqs,
                     "new_on_final": len(r["new_on_final"]), "changed_steps": r["changed_steps"],
                     "steps": r["steps"]})
        print(f"{vid:<9} raw={len(r['raw_violations']):<4} blocked={r['blocked']:<4} "
              f"residual={len(r['residual']):<3} {','.join(residual_reqs)}", flush=True)

    ns_sorted = sorted(all_ns)
    return {
        "target": spec["name"], "versions": len(versions), "traces": len(traces),
        "block_rate": tot_blocked / tot_raw if tot_raw else None,
        "raw_violations": tot_raw, "blocked": tot_blocked,
        "monitor_agreement": agree / (agree + disagree) if agree + disagree else None,
        "monitor_steps_compared": agree + disagree,
        "latency_ns": {"mean": statistics.mean(all_ns), "p99": ns_sorted[int(0.99 * (len(ns_sorted) - 1))],
                       "max": ns_sorted[-1], "steps": len(all_ns)} if all_ns else None,
        "fallback_table": base["table"],
        "rows": rows,
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("target", type=Path)
    ap.add_argument("--mutants", type=int, default=None, help="max killed mutants to include")
    args = ap.parse_args()
    res = run(args.target, args.mutants)
    print(f"\n=== Shield: {res['target']} ({res['versions']} versions x {res['traces']} traces) ===")
    print(f"block rate        : {res['block_rate']:.1%}  ({res['blocked']}/{res['raw_violations']})")
    print(f"monitor agreement : {res['monitor_agreement']:.2%}  over {res['monitor_steps_compared']:,} checks")
    lat = res["latency_ns"]
    print(f"latency per step  : mean {lat['mean']:.0f} ns, p99 {lat['p99']} ns, max {lat['max']} ns")
    out = tracecheck.RESULTS / f"shield_{res['target']}_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
