"""Propose a fix for a requirement violation, with a regression test, for engineer approval.

Pipeline for one violation (target, requirement):
  1. Regression test: the shortest failing trace (prefix cut + input-change removal).
  2. Localise: ranked code lines (feedback.localize).
  3. Code fix: the local LLM proposes line edits (JSON). The tool validates each proposal:
       - it compiles,
       - the regression test now passes,
       - the violated requirement passes on all check traces,
       - no other requirement gets new failing traces.
     Failed validations are returned to the LLM (max attempts).
  4. If no code fix passes because fixing one requirement breaks another (conflict),
     the LLM proposes a corrected FRETish requirement; it is validated by NASA FRET
     and by re-checking the code against the corrected requirement.
Nothing is applied: the proposal is stored for engineer approval.

Usage:
    python -m feedback.propose targets/liquid_mixer LM-011 [--source path/to/faulty.c]
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import shutil
import subprocess
import uuid
from datetime import datetime
from pathlib import Path

from reqcode import ptltl, tracecheck
from srs2fret import converter, fret, fretish
from . import localize

ROOT = Path(__file__).resolve().parents[1]
PROPOSALS = ROOT / "data" / "proposals"
WORK = ROOT / "build" / "propose"


# ---------------------------------------------------------------- regression test

def minimise_trace(exe: Path, inputs: list[str], trace: list[dict], formula) -> list[dict]:
    """Shortest prefix that still fails, then undo input changes that are not needed."""
    def fails(t: list[dict]) -> bool:
        out = tracecheck.run_program_batch(exe, inputs, [t])[0]
        return ptltl.first_violation(formula, out) is not None

    out = tracecheck.run_program_batch(exe, inputs, [trace])[0]
    step = ptltl.first_violation(formula, out)
    t = [dict(s) for s in trace[:step + 1]]
    changed = True
    while changed:
        changed = False
        for i in range(len(t)):
            for k in inputs:
                prev = t[i - 1][k] if i else False
                if t[i][k] != prev:
                    cand = [dict(s) for s in t]
                    cand[i][k] = prev
                    if fails(cand):
                        t, changed = cand, True
        # drop leading all-false steps
        while len(t) > 1 and not any(t[0].values()) and fails(t[1:]):
            t, changed = t[1:], True
    return t


def trace_table(trace: list[dict], outputs: list[dict] | None = None) -> str:
    keys = list(trace[0].keys())
    rows = ["step | " + " ".join(keys) + (" || " + " ".join(outputs[0].keys()) if outputs else "")]
    for i, s in enumerate(trace):
        row = f"{i:>4} | " + " ".join(str(int(s[k])) for k in keys)
        if outputs:
            row += " || " + " ".join(str(int(v)) for k, v in outputs[i].items() if k not in s)
        rows.append(row)
    return "\n".join(rows)


# ---------------------------------------------------------------- build + check helpers

def _workspace(target_dir: Path, spec: dict, controller_src: str, tag: str) -> Path:
    work = WORK / f"{spec['name']}_{tag}"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    for f in set(spec["sources"]) | set(spec.get("copy", [])) | {"target.json"}:
        shutil.copy(target_dir / f, work / f)
    (work / spec["controller"]["source"]).write_text(controller_src, encoding="utf-8")
    return work


def _compile(work: Path, spec: dict, name: str) -> tuple[Path | None, str]:
    exe = work / f"{name}.exe"
    proc = subprocess.run(tracecheck.find_cc() + ["-std=c99", "-O1", "-Wno-unused-variable",
                                                  *[str(work / s) for s in spec["sources"]], "-o", str(exe)],
                          capture_output=True, text=True)
    return (exe if proc.returncode == 0 else None), proc.stderr[-1500:]


def _failing_pairs(exe: Path, spec: dict, reqs: list, traces: list) -> set[tuple[str, str]]:
    outs = tracecheck.run_program_batch(exe, spec["inputs"], [t for _, t in traces])
    bad = set()
    for (tid, _), o in zip(traces, outs):
        for r, f in reqs:
            if ptltl.first_violation(f, o) is not None:
                bad.add((r.reqid, tid))
    return bad


def apply_edits(src: str, edits: list[dict]) -> str:
    lines = src.splitlines()
    for e in sorted(edits, key=lambda e: -int(e["line"])):
        ln = int(e["line"])
        if not 1 <= ln <= len(lines):
            raise ValueError(f"line {ln} out of range")
        new = str(e.get("new", ""))
        indent = re.match(r"\s*", lines[ln - 1]).group()
        lines[ln - 1:ln] = [indent + x.strip() if x.strip() else "" for x in new.splitlines()] or [""]
    return "\n".join(lines) + "\n"


def is_real_conflict(reg_trace: list[dict], reg_out: list[dict], bodies: dict[str, object],
                     outputs: list[str]) -> bool:
    """True if, at the last step of the regression trace, NO assignment of the outputs makes all
    given requirements (per-step bodies) hold. Then the requirements conflict and no code can
    satisfy them; otherwise the problem is in the code and the requirement must not be weakened."""
    import itertools
    used = sorted({v for b in bodies.values() for v in ptltl.variables(b)} & set(outputs))
    if not used or len(used) > 12:
        return False
    history = [dict(o) for o in reg_out]
    for values in itertools.product([False, True], repeat=len(used)):
        trial = [dict(s) for s in history]
        trial[-1].update(dict(zip(used, values)))
        if all(ptltl.evaluate(b, trial)[-1] for b in bodies.values()):
            return False
    return True


def numbered(src: str) -> str:
    return "\n".join(f"{i:>3}: {l}" for i, l in enumerate(src.splitlines(), 1))


# ---------------------------------------------------------------- LLM

CODE_PROMPT = """You fix ONE line of C code so that it satisfies a formal requirement.
You get the requirement, a failing input trace, the expected output, the full source for context,
and a short list of suspicious lines. Choose ONE suspicious line and give its corrected text.
Answer with JSON only: {"explanation": "<one sentence>", "line": <number from the suspicious list>, "new": "<complete corrected line>"}
Rules:
- The new text replaces the whole line. Keep the same braces: if the old line ends with "{", the new line must too.
- Do not add new variables or functions. Only use names that already appear in the source."""

REQ_PROMPT = """Two or more requirements conflict: the code cannot satisfy all of them on the given input trace.
Propose a corrected version of the FIRST requirement in FRETish that resolves the conflict,
keeping its intent (usually by adding an exception for the higher-priority condition).
FRETish grammar: [scope] [condition] <component> shall [timing] satisfy <boolean expression>
Use only existing variable names. Boolean variables are used directly (x or !x).
Put the exception INSIDE the satisfy expression, for example:
  original : when start_button pump shall immediately satisfy if ! level_high then pump_on
  corrected: when start_button pump shall immediately satisfy if (! level_high & ! stop_button) then pump_on
Do not use the words "except" or "unless" after "satisfy".
Answer with JSON only: {"explanation": "<one sentence>", "fretish": "<corrected requirement>"}"""


def _llm_json(system: str, user: str, model: str, temperature: float) -> dict:
    import ollama
    resp = ollama.chat(model=model, format="json", options={"temperature": temperature, "num_predict": 400},
                       messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
    try:
        return json.loads(resp["message"]["content"])
    except json.JSONDecodeError:
        return {}


# ---------------------------------------------------------------- main entry

def propose(target_dir: Path, reqid: str, controller_src: str | None = None, *,
            model: str = converter.DEFAULT_MODEL, max_attempts: int = 3,
            traces: list | None = None, requirements: list | None = None, save: bool = True,
            llm=_llm_json) -> dict:
    spec = json.loads((target_dir / "target.json").read_text(encoding="utf-8"))
    src = controller_src if controller_src is not None else \
        (target_dir / spec["controller"]["source"]).read_text(encoding="utf-8-sig")
    src = src.lstrip("﻿")
    reqs = requirements or tracecheck.load_requirements(spec)
    req, formula = next((r, f) for r, f in reqs if r.reqid == reqid)
    traces = traces or tracecheck.build_traces(spec["inputs"], 200, 40, 1)
    pid = f"{datetime.now():%Y%m%d_%H%M%S}_{reqid}_{uuid.uuid4().hex[:6]}"

    work = _workspace(target_dir, spec, src, pid + "_orig")
    exe, err = _compile(work, spec, "orig")
    if exe is None:
        raise RuntimeError("current code does not compile:\n" + err)
    before = _failing_pairs(exe, spec, reqs, traces)
    failing = sorted({tid for r, tid in before if r == reqid})
    if not failing:
        return {"id": pid, "reqid": reqid, "status": "no_violation"}

    # 1. regression test
    tmap = dict(traces)
    shortest = min(failing, key=lambda tid: len(tmap[tid]))
    reg_trace = minimise_trace(exe, spec["inputs"], tmap[shortest], formula)
    reg_out = tracecheck.run_program_batch(exe, spec["inputs"], [reg_trace])[0]

    # 2. localise
    loc = localize.localize(target_dir, reqid, controller_src=src, traces=traces, requirements=reqs)
    top = loc["ranking"][:5]

    # 3. code fix
    out_names = spec["outputs"]
    from shield import fallback as fb
    expected = {a.output: a.value for a in fb.derive(reqid, req.fulltext, out_names).actions}
    last = reg_out[-1]
    wrong = [f"{o} is {int(last[o])} but the requirement needs {o} = {int(v)}"
             for o, v in expected.items() if o in last and int(last[o]) != int(v)]
    src_lines = src.splitlines()
    suspicious = [r for r in top if 1 <= r["line"] <= len(src_lines)]
    context = (f"Requirement {reqid} (FRETish): {req.fulltext}\n"
               f"Plain text: {req.rationale or '-'}\n\n"
               f"Failing input trace (regression test) and the program outputs:\n"
               f"{trace_table(reg_trace, [{k: o[k] for k in out_names} for o in reg_out])}\n"
               f"At the last step: {'; '.join(wrong) or 'the requirement is violated'}.\n\n"
               f"Source ({spec['controller']['source']}):\n{numbered(src)}\n\n"
               f"Suspicious lines (most suspicious first):\n"
               + "\n".join(f"  line {r['line']}: {src_lines[r['line'] - 1].strip()}" for r in suspicious))
    attempts = []
    feedback_msg = ""
    accepted = None

    def validate_candidate(new_src: str, tag: str, att: dict) -> dict | None:
        w = _workspace(target_dir, spec, new_src, f"{pid}_{tag}")
        fexe, cerr = _compile(w, spec, "fix")
        if fexe is None:
            att.update(ok=False, reason="does not compile: " + cerr.strip().splitlines()[-1][:200]
                       if cerr.strip() else "does not compile")
            return None
        after = _failing_pairs(fexe, spec, reqs, traces)
        reg_fixed = ptltl.first_violation(
            formula, tracecheck.run_program_batch(fexe, spec["inputs"], [reg_trace])[0]) is None
        still = sorted({t for r, t in after if r == reqid})
        new_breaks = sorted({r for r, t in after - before if r != reqid})
        ok = reg_fixed and not still and not new_breaks
        att.update(ok=ok, regression_test_passes=reg_fixed, still_failing_traces=len(still),
                   newly_broken=new_breaks,
                   reason="valid" if ok else
                   (f"breaks {', '.join(new_breaks)}" if new_breaks else
                    f"{reqid} still fails on {len(still)} trace(s)"))
        if not ok:
            return None
        return {"source": new_src, "method": att["kind"],
                "diff": "".join(difflib.unified_diff(src.splitlines(True), new_src.splitlines(True),
                                                     spec["controller"]["source"] + " (current)",
                                                     spec["controller"]["source"] + " (proposed)"))}

    allowed = {r["line"] for r in suspicious}
    for k in range(max_attempts):
        answer = llm(CODE_PROMPT, context + feedback_msg, model, [0.0, 0.4, 0.7][min(k, 2)])
        edits = answer.get("edits") or ([{"line": answer.get("line"), "new": answer.get("new", "")}]
                                        if answer.get("line") is not None else [])
        att = {"kind": "llm", "explanation": answer.get("explanation", ""), "edits": edits}
        try:
            if not edits:
                raise ValueError("no edit returned")
            for e in edits:
                if int(e["line"]) not in allowed:
                    raise ValueError(f"line {e['line']} is not in the suspicious list")
                old = src_lines[int(e["line"]) - 1].rstrip()
                if old.endswith("{") != str(e.get("new", "")).rstrip().endswith("{"):
                    raise ValueError("brace structure changed")
            new_src = apply_edits(src, edits)
        except (ValueError, KeyError, TypeError) as e:
            att.update(ok=False, reason=f"invalid edit: {e}")
            attempts.append(att)
            feedback_msg = f"\n\nYour previous answer was invalid ({e}). Try again."
            continue
        accepted = validate_candidate(new_src, f"llm{k}", att)
        attempts.append(att)
        if accepted:
            break
        feedback_msg = (f"\n\nYour previous edit {json.dumps(edits)} was rejected: {att['reason']}. "
                        f"Propose a different edit.")

    # 3b. template repair (generate-and-validate) on the top suspicious lines if the LLM failed
    if not accepted:
        from reqcode.mutate import Mutant, generate
        cands = [(m, s) for m, s in generate(spec["controller"]["source"], src) if m.line in allowed]
        # missing-condition template: add an input named in the requirement to a suspicious if
        req_inputs = sorted(fretish.parse(req.fulltext).identifiers & set(spec["inputs"]))
        for r in suspicious:
            text = src_lines[r["line"] - 1]
            m_if = re.match(r"^(\s*if\s*\()(.*)(\)\s*\{.*)$", text)
            if not m_if:
                continue
            for var in req_inputs:
                if re.search(rf"\b{var}\b", m_if.group(2)):
                    continue
                new_line = f"{m_if.group(1)}{m_if.group(2)} || in->{var}{m_if.group(3)}"
                lines2 = list(src_lines)
                lines2[r["line"] - 1] = new_line
                cands.append((Mutant("ADD", spec["controller"]["source"], r["line"],
                                     f"add condition '|| in->{var}'", text, new_line),
                              "\n".join(lines2) + "\n"))
        order = {r["line"]: i for i, r in enumerate(suspicious)}
        cands.sort(key=lambda ms: order.get(ms[0].line, 99))
        for m, new_src in cands[:30]:
            att = {"kind": "template", "explanation": f"{m.kind} on line {m.line}",
                   "edits": [{"line": m.line, "new": m.mutated.strip()}]}
            accepted = validate_candidate(new_src, f"tpl_{m.id}", att)
            attempts.append(att)
            if accepted:
                break

    # 4. requirement correction when code fixes keep breaking other requirements (conflict)
    req_fix = None
    conflict_check = None
    conflict = [a for a in attempts if a.get("newly_broken")]
    if not accepted and conflict:
        candidates = sorted({r for a in conflict for r in a["newly_broken"]})
        all_bodies = {r.reqid: (ptltl.invariant_body(f) or f) for r, f in reqs}
        # a real conflict needs another requirement that cannot be satisfied together with this one
        others = [o for o in candidates
                  if is_real_conflict(reg_trace, reg_out, {reqid: all_bodies[reqid], o: all_bodies[o]},
                                      spec["outputs"])]
        conflict_check = {"candidates": candidates, "conflicting": others}
    if not accepted and conflict and conflict_check["conflicting"]:
        other_texts = "\n".join(f"{r.reqid}: {r.fulltext}" for r, _ in reqs if r.reqid in others)
        variables = sorted({v for r, _ in reqs for v in fretish.parse(r.fulltext).identifiers})
        user = (f"Requirement to correct ({reqid}): {req.fulltext}\nConflicting requirements:\n{other_texts}\n"
                f"Variables: {', '.join(variables)}\n\nInput trace where they conflict:\n{trace_table(reg_trace)}")
        for k in range(max_attempts):
            ans = llm(REQ_PROMPT, user, model, [0.0, 0.4, 0.7][min(k, 2)])
            cand = (ans.get("fretish") or "").strip()
            att = {"kind": "requirement", "explanation": ans.get("explanation", ""), "fretish": cand}
            chk = fretish.check(cand, set(variables)) if cand else None
            form = fret.formalize([cand])[0] if chk and chk.ok else None
            if not cand or not chk.ok or not form["ok"]:
                att.update(ok=False, reason=(chk.message() if chk and not chk.ok else
                                             form["error"] if form else "empty answer"))
            else:
                new_f = ptltl.parse(form["pt"])
                outs = tracecheck.run_program_batch(exe, spec["inputs"], [t for _, t in traces])
                still = sum(ptltl.first_violation(new_f, o) is not None for o in outs)
                ok = still == 0
                att.update(ok=ok, pt=form["pt"], still_failing_traces=still,
                           reason="valid: current code satisfies the corrected requirement on all traces"
                           if ok else f"code still violates the corrected requirement on {still} trace(s)")
                if ok:
                    req_fix = {"fretish": cand, "pt": form["pt"], "explanation": att["explanation"]}
            attempts.append(att)
            if req_fix:
                break
            user += f"\n\nPrevious answer rejected: {att['reason']}. Try again."

    proposal = {
        "id": pid, "created": datetime.now().isoformat(timespec="seconds"), "target": spec["name"],
        "reqid": reqid, "fretish": req.fulltext, "rationale": req.rationale,
        "failing_traces": len(failing), "total_traces": len(traces),
        "localization": top, "regression_test": {"inputs": reg_trace, "expected": "requirement holds at every step",
                                                 "fails_on_current_code": True},
        "attempts": attempts,
        "status": "code_fix_proposed" if accepted else ("requirement_fix_proposed" if req_fix else "no_valid_fix"),
        "code_fix": accepted, "requirement_fix": req_fix, "conflict_check": conflict_check, "decision": None,
    }
    if save:
        PROPOSALS.mkdir(parents=True, exist_ok=True)
        (PROPOSALS / f"{pid}.json").write_text(json.dumps(proposal, indent=2), encoding="utf-8")
    return proposal


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("target", type=Path)
    ap.add_argument("reqid")
    ap.add_argument("--source", type=Path, help="controller source to analyse (default: target's)")
    args = ap.parse_args()
    src = args.source.read_text(encoding="utf-8-sig") if args.source else None
    p = propose(args.target, args.reqid, src)
    print(f"status: {p['status']}  ({p.get('failing_traces')} failing traces)")
    for a in p.get("attempts", []):
        print(f"  [{a['kind']}] ok={a['ok']} {a['reason']} | {a.get('explanation', '')[:100]}")
    if p.get("code_fix"):
        print(p["code_fix"]["diff"])
    if p.get("requirement_fix"):
        print("corrected requirement:", p["requirement_fix"]["fretish"])
    print(f"regression test: {len(p['regression_test']['inputs'])} step(s)")


if __name__ == "__main__":
    main()
