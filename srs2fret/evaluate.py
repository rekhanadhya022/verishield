"""Evaluate SRS -> FRETish against FRET's hand-written case-study requirements.

Usage:
    python -m srs2fret.evaluate [--limit N] [--project NAME] [--model M] [--temperature T]

    python -m srs2fret.evaluate --rescore eval/results/srs2fret_XXXX.json

Metrics (all measured, nothing estimated):
  valid         - output passes our FRETish check and uses only known variables
  fret_valid    - NASA FRET's own formaliser accepts the output
  formula_match - FRET produces the same past-time formula as for FRET's own FRETish
  exact         - our canonical text form equals FRET's own FRETish
  part match    - scope / condition / component / timing / response equal
Two different FRETish texts can mean the same thing; formula_match catches many
of these, but it is still a lower bound (equal formulas imply equal meaning,
different formulas do not always imply different meaning).
"""

from __future__ import annotations

import argparse
import json
import statistics
import time
from datetime import datetime
from pathlib import Path

from . import converter, dataset, fret, fretish

RESULTS_DIR = Path(__file__).resolve().parents[1] / "eval" / "results"
PARTS = ("scope", "condition", "component", "timing", "response")


def score(predicted: str, expected: str) -> dict:
    exp = fretish.parse(expected)
    try:
        pred = fretish.parse(predicted)
    except fretish.FretishError:
        return {"exact": False, **{p: False for p in PARTS}}
    pp, ep = pred.parts(), exp.parts()
    return {"exact": pred.canonical() == exp.canonical(), **{p: pp[p] == ep[p] for p in PARTS}}


def run(limit: int | None, project: str | None, model: str, temperature: float) -> dict:
    pairs = dataset.ground_truth_pairs()
    if project:
        pairs = [p for p in pairs if p.project == project]
    if limit:
        pairs = pairs[:limit]
    pool = dataset.ground_truth_pairs()

    rows = []
    for i, req in enumerate(pairs, 1):
        examples = converter.select_examples(req, pool)
        t0 = time.perf_counter()
        res = converter.convert(req.rationale, req.component, req.variables, examples,
                                model=model, temperature=temperature)
        secs = time.perf_counter() - t0
        s = score(res.fretish, req.fulltext) if res.ok else {"exact": False, **{p: False for p in PARTS}}
        rows.append({
            "reqid": req.reqid, "project": req.project, "srs": req.rationale,
            "expected": req.fulltext, "predicted": res.fretish, "valid": res.ok,
            "repaired": res.repaired,
            "attempts": len(res.attempts), "seconds": round(secs, 1),
            "attempt_log": [a.__dict__ for a in res.attempts],
            "examples_used": [e.reqid for e in examples], **s,
        })
        print(f"[{i}/{len(pairs)}] {req.project}/{req.reqid}: valid={res.ok} exact={s['exact']} "
              f"attempts={len(res.attempts)} {secs:.0f}s", flush=True)

    return {"summary": summarise(rows, model, temperature), "rows": rows}


def add_fret_scores(rows: list[dict]) -> None:
    """Formalise predicted and expected texts with NASA FRET and compare formulas."""
    if not fret.available():
        for r in rows:
            r["fret_valid"] = None
            r["formula_match"] = None
        return
    texts = [r["expected"] for r in rows] + [r["predicted"] or "" for r in rows]
    out = fret.formalize(texts)
    exp, pred = out[:len(rows)], out[len(rows):]
    for r, e, p in zip(rows, exp, pred):
        r["fret_valid"] = bool(r["predicted"]) and p["ok"]
        r["fret_error"] = "" if p["ok"] else p.get("error", "")
        r["expected_pt"] = e.get("pt", "")
        r["predicted_pt"] = p.get("pt", "")
        r["formula_match"] = (r["fret_valid"] and e["ok"]
                              and fret.normalise_formula(e["pt"]) == fret.normalise_formula(p["pt"]))


def _rate(rows: list[dict], key: str):
    vals = [r[key] for r in rows if r.get(key) is not None]
    return sum(vals) / len(vals) if vals else None


def summarise(rows: list[dict], model: str, temperature: float) -> dict:
    add_fret_scores(rows)
    n = len(rows)
    summary = {
        "model": model, "temperature": temperature, "n": n,
        "valid_rate": sum(r["valid"] for r in rows) / n if n else 0,
        "fret_valid_rate": _rate(rows, "fret_valid"),
        "repaired_rate": _rate(rows, "repaired"),
        "formula_match_rate": _rate(rows, "formula_match"),
        "exact_rate": sum(r["exact"] for r in rows) / n if n else 0,
        **{f"{p}_match_rate": sum(r[p] for r in rows) / n if n else 0 for p in PARTS},
        "mean_attempts": statistics.mean(r["attempts"] for r in rows) if n else 0,
        "mean_seconds": statistics.mean(r["seconds"] for r in rows) if n else 0,
        "per_project": {},
    }
    for proj in sorted({r["project"] for r in rows}):
        pr = [r for r in rows if r["project"] == proj]
        summary["per_project"][proj] = {
            "n": len(pr),
            "valid_rate": sum(r["valid"] for r in pr) / len(pr),
            "formula_match_rate": _rate(pr, "formula_match"),
            "exact_rate": sum(r["exact"] for r in pr) / len(pr),
        }
    return summary


def _pct(x) -> str:
    return "n/a (FRET not available)" if x is None else f"{x:.1%}"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--project")
    ap.add_argument("--model", default=converter.DEFAULT_MODEL)
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--rescore", type=Path, help="re-score an existing result file (no LLM calls)")
    args = ap.parse_args()

    if args.rescore:
        out = json.loads(args.rescore.read_text(encoding="utf-8"))
        old = out["summary"]
        out["summary"] = summarise(out["rows"], old["model"], old["temperature"])
        path = args.rescore
    else:
        out = run(args.limit, args.project, args.model, args.temperature)
        RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        path = RESULTS_DIR / f"srs2fret_{datetime.now():%Y%m%d_%H%M%S}.json"
    path.write_text(json.dumps(out, indent=2), encoding="utf-8")

    s = out["summary"]
    print("\n=== SRS -> FRETish evaluation ===")
    print(f"model={s['model']} temperature={s['temperature']} n={s['n']}")
    print(f"valid (our check)   : {s['valid_rate']:.1%}")
    print(f"valid (NASA FRET)   : {_pct(s['fret_valid_rate'])}")
    if s.get("repaired_rate") is not None:
        print(f"  of which repaired : {_pct(s['repaired_rate'])}  (rule-based boolean rewrite)")
    print(f"formula match (FRET): {_pct(s['formula_match_rate'])}  (lower bound on correct meaning)")
    print(f"exact text match    : {s['exact_rate']:.1%}")
    for p in PARTS:
        print(f"  {p:<18}: {s[p + '_match_rate']:.1%}")
    print(f"mean attempts       : {s['mean_attempts']:.2f}")
    print(f"mean time / req     : {s['mean_seconds']:.1f}s")
    for proj, ps in s["per_project"].items():
        print(f"  {proj:<16} n={ps['n']:<3} valid={ps['valid_rate']:.0%} "
              f"formula={_pct(ps['formula_match_rate'])} exact={ps['exact_rate']:.0%}")
    print(f"\nSaved: {path}")


if __name__ == "__main__":
    main()
