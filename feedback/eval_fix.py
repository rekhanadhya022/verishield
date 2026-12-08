"""Measure the feedback loop on all killed mutants: does it produce a VALID fix?

A fix is valid only if it compiles, the minimised regression test passes, the violated
requirement passes on all check traces, and no other requirement gets new failures.
Reports which method produced each fix (local LLM or template repair).

Usage:
    python -m feedback.eval_fix targets/liquid_mixer [--limit N]
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import datetime
from pathlib import Path

from reqcode import tracecheck
from reqcode.mutate import generate
from . import propose


def run(target_dir: Path, limit: int | None = None) -> dict:
    spec = json.loads((target_dir / "target.json").read_text(encoding="utf-8"))
    files = sorted(tracecheck.RESULTS.glob(f"mutation_{spec['name']}_*.json"), key=lambda p: p.stat().st_mtime)
    mres = json.loads(files[-1].read_text(encoding="utf-8"))
    src = (target_dir / spec["controller"]["source"]).read_text(encoding="utf-8")
    gen = {m.id: s for m, s in generate(spec["controller"]["source"], src)}
    reqs = tracecheck.load_requirements(spec)
    traces = tracecheck.build_traces(spec["inputs"], 200, 40, 1)
    killed = [r for r in mres["rows"] if r["status"] == "killed" and r["id"] in gen][:limit]

    rows = []
    for r in killed:
        t0 = time.perf_counter()
        p = propose.propose(target_dir, r["new_violations"][0], gen[r["id"]],
                            traces=traces, requirements=reqs, save=False)
        fix = p.get("code_fix") or {}
        restored = bool(fix) and fix["source"].strip() == src.strip()
        rows.append({"mutant": r["id"], "kind": r["kind"], "line": r["line"], "reqid": r["new_violations"][0],
                     "status": p["status"], "method": fix.get("method") or
                     ("requirement" if p.get("requirement_fix") else None),
                     "restores_original": restored,
                     "llm_attempts": sum(1 for a in p.get("attempts", []) if a["kind"] == "llm"),
                     "regression_steps": len(p.get("regression_test", {}).get("inputs", [])),
                     "seconds": round(time.perf_counter() - t0, 1)})
        print(f"{r['id']} {r['kind'][:30]:<30} {rows[-1]['status']:<26} via {rows[-1]['method']} "
              f"restores={restored} {rows[-1]['seconds']}s", flush=True)

    n = len(rows)
    code = [x for x in rows if x["status"] == "code_fix_proposed"]
    return {"target": spec["name"], "n": n,
            "valid_code_fix_rate": len(code) / n if n else None,
            "by_llm": sum(1 for x in code if x["method"] == "llm"),
            "by_template": sum(1 for x in code if x["method"] == "template"),
            "restores_original": sum(1 for x in rows if x["restores_original"]),
            "requirement_fix": sum(1 for x in rows if x["status"] == "requirement_fix_proposed"),
            "no_valid_fix": sum(1 for x in rows if x["status"] == "no_valid_fix"),
            "mean_regression_steps": sum(x["regression_steps"] for x in rows) / n if n else None,
            "rows": rows}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("target", type=Path)
    ap.add_argument("--limit", type=int)
    args = ap.parse_args()
    res = run(args.target, args.limit)
    print(f"\n=== Feedback fixes: {res['target']} (n={res['n']} killed mutants) ===")
    print(f"valid code fix      : {res['valid_code_fix_rate']:.1%}  (LLM {res['by_llm']}, template {res['by_template']})")
    print(f"restores original   : {res['restores_original']}")
    print(f"requirement fix     : {res['requirement_fix']}")
    print(f"no valid fix        : {res['no_valid_fix']}")
    print(f"regression test len : {res['mean_regression_steps']:.1f} steps (mean)")
    out = tracecheck.RESULTS / f"fix_{res['target']}_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
