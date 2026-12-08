"""Measure fault-localisation accuracy on the killed mutants of a target.

For each killed mutant (from the latest mutation result), localise each newly violated
requirement and check where the mutated line appears in the ranking.

Usage:
    python -m feedback.eval_localize targets/liquid_mixer
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

from reqcode import tracecheck
from . import localize


def latest_mutation(target: str) -> dict:
    files = sorted(tracecheck.RESULTS.glob(f"mutation_{target}_*.json"), key=lambda p: p.stat().st_mtime)
    if not files:
        raise SystemExit("run python -m reqcode.mutate first")
    return json.loads(files[-1].read_text(encoding="utf-8"))


def run(target_dir: Path) -> dict:
    spec = json.loads((target_dir / "target.json").read_text(encoding="utf-8"))
    mut = latest_mutation(spec["name"])
    reqs = tracecheck.load_requirements(spec)
    traces = tracecheck.build_traces(spec["inputs"], 200, 40, 1)
    base_src = (target_dir / spec["controller"]["source"]).read_text(encoding="utf-8")
    from reqcode.mutate import generate
    mutants = {m.id: src for m, src in generate(spec["controller"]["source"], base_src)}

    rows = []
    for row in mut["rows"]:
        if row["status"] != "killed" or row["id"] not in mutants:
            continue
        reqid = row["new_violations"][0]
        res = localize.localize(target_dir, reqid, controller_src=mutants[row["id"]],
                                traces=traces, requirements=reqs)
        ranks = [i for i, r in enumerate(res["ranking"], 1) if r["line"] == row["line"]]
        rank = ranks[0] if ranks else None
        # omission faults: the deleted line no longer exists; count a hit at the place
        # where code is missing (adjacent line or enclosing if)
        near = {row["line"] - 1, row["line"] + 1}
        near |= set(localize._enclosing_ifs(mutants[row["id"]].splitlines()).get(row["line"], []))
        near_ranks = [i for i, r in enumerate(res["ranking"], 1) if r["line"] == row["line"] or r["line"] in near]
        rank_near = near_ranks[0] if near_ranks else None
        rows.append({"mutant": row["id"], "line": row["line"], "kind": row["kind"], "reqid": reqid,
                     "rank": rank, "rank_adjacent": rank_near, "top": [r["line"] for r in res["ranking"][:5]]})
        print(f"{row['id']} L{row['line']:<3} {reqid:<7} rank={rank} adj={rank_near} top5={rows[-1]['top']}",
              flush=True)

    def acc(key: str, subset: list[dict]) -> dict:
        n = len(subset)
        return {f"top{k}": (sum(1 for r in subset if r[key] and r[key] <= k) / n if n else None) for k in (1, 3, 5)}

    deleted = [r for r in rows if r["kind"] == "statement deleted"]
    other = [r for r in rows if r["kind"] != "statement deleted"]
    return {"target": spec["name"], "n": len(rows),
            "exact_line": acc("rank", rows),
            "exact_line_excluding_deletions": acc("rank", other),
            "deletions_adjacent": acc("rank_adjacent", deleted),
            "combined_with_adjacent_for_deletions": acc("rank", other) if not deleted else
            {k: ((acc("rank", other)[k] or 0) * len(other) + (acc("rank_adjacent", deleted)[k] or 0) * len(deleted))
             / len(rows) for k in ("top1", "top3", "top5")},
            "rows": rows}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("target", type=Path)
    args = ap.parse_args()
    res = run(args.target)
    print(f"\n=== Fault localisation: {res['target']} (n={res['n']} killed mutants) ===")
    for key in ("exact_line", "exact_line_excluding_deletions", "deletions_adjacent",
                "combined_with_adjacent_for_deletions"):
        a = res[key]
        print(f"{key:<38} top-1 {a['top1'] or 0:.1%}  top-3 {a['top3'] or 0:.1%}  top-5 {a['top5'] or 0:.1%}")
    out = tracecheck.RESULTS / f"localize_{res['target']}_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.write_text(json.dumps(res, indent=2), encoding="utf-8")
    print(f"Saved: {out}")


if __name__ == "__main__":
    main()
