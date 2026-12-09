import json
from pathlib import Path

import pytest

from feedback import instrument, localize, propose
from reqcode import ptltl, tracecheck
from shield import build as sb
from shield import fallback as fb
from srs2fret import fret

ROOT = Path(__file__).resolve().parents[1]
LM = ROOT / "targets" / "liquid_mixer"


# ---------------------------------------------------------------- fallbacks

@pytest.mark.parametrize("text,expected", [
    ("when e the m shall immediately satisfy ! valve", ["valve := 0"]),
    ("when e the m shall immediately satisfy valve", ["valve := 1"]),
    ("UAV shall always satisfy alt <= 120", ["alt := min(alt, 120)"]),
    ("UAV shall always satisfy 2 <= alt", ["alt := max(alt, 2)"]),
    ("when s m shall immediately satisfy if ! l then valve", ["valve := 1"]),
    ("m shall always satisfy valve & ! pump", ["valve := 1", "pump := 0"]),
])
def test_fallback_derivation(text, expected):
    f = fb.derive("R", text, ["valve", "pump", "alt"])
    assert [a.describe() for a in f.actions] == expected


def test_no_fallback_for_input_only_response():
    f = fb.derive("R", "m shall always satisfy sensor_ok", ["valve"])
    assert f.actions == [] and "no automatic fallback" in f.note


def test_clamp_c_code():
    a = fb.Action("alt", "clamp_max", 120)
    assert a.c_code("out") == "if (out.alt > 120) out.alt = 120;"


# ---------------------------------------------------------------- ptLTL helpers used by the Shield

def test_invariant_body_and_roundtrip():
    e = ptltl.parse("(H ((a & (Z (! a))) -> (! v)))")
    body = ptltl.invariant_body(e)
    assert ptltl.to_smv(body) == "((a & (Z (! a))) -> (! v))"
    assert ptltl.invariant_body(ptltl.parse("((H a) & (H b))")) is not None
    assert ptltl.invariant_body(ptltl.parse("(O a)")) is None


@pytest.mark.skipif(not fret.available(), reason="needs Node.js")
def test_body_first_violation_equals_full_formula():
    """Monitoring the per-step body finds the same first violation as the full H formula."""
    spec = json.loads((LM / "target.json").read_text())
    traces = tracecheck.build_traces(spec["inputs"], 20, 15, 3)
    for r in sb.collect(spec):
        full, body = ptltl.parse(r.pt), ptltl.parse(r.body)
        for _, t in traces:
            tr = [{**s, **{o: (i + len(o)) % 3 == 0 for o in spec["outputs"]}} for i, s in enumerate(t)]
            vb = ptltl.evaluate(body, tr)
            first_body = next((i for i, v in enumerate(vb) if not v), None)
            assert ptltl.first_violation(full, tr) == first_body, r.reqid


def test_shield_c_priority_order():
    spec = json.loads((LM / "target.json").read_text())
    if not fret.available():
        pytest.skip("needs Node.js")
    src = sb.generate_shield_c(spec, sb.collect(spec))
    order = [l.split("/* ")[1].split(" */")[0] for l in src.splitlines() if "if (shield_fired[" in l and "n++" in l]
    assert order[-1] == "LM-009"          # highest priority applied last
    assert "void handlerLM_009(void)" in src
    assert "void handlerLM_009_G(void)" in src   # guard: enforced whenever the trigger is active


def test_since_patch_replaces_copilot_since():
    hs = ("import           Copilot.Library.PTLTL         (since, previous, alwaysBeen)\n"
          "x = 1\n-- | Clock that increases in one-unit steps.\nclock = 0\n")
    out = sb.patch_since(hs)
    assert "(previous, alwaysBeen)" in out
    assert "since p q = r" in out and "r = q || (p && ([False] ++ r))" in out
    assert sb.patch_since(out) == out          # idempotent


def test_handler_names_follow_ogma_convention():
    assert sb.handler_name("LM-001") == "handlerLM_001"
    assert sb.c_name("3-x") == "R_3_x"


# ---------------------------------------------------------------- feedback helpers

def test_instrument_adds_probes_inside_functions_only():
    src = "static int g;\nvoid f(void)\n{\n    int a = 1;\n    if (a) {\n        g = a;\n    }\n}\n"
    out = instrument.instrument(src)
    assert "VS_HIT(4); int a = 1;" in out
    assert "VS_HIT(5); if (a) {" in out
    assert "VS_HIT(6); g = a;" in out
    assert "VS_HIT(1)" not in out


def test_static_slice_follows_outputs():
    src = (LM / "lm.c").read_text()
    sl = localize.static_slice(src, {"valve_2"})
    lines = src.splitlines()
    assert any("out->valve_2" in lines[i - 1] for i in sl)
    assert any("drain = false" in lines[i - 1] for i in sl)
    assert not any("valve_0_on = true" in lines[i - 1] for i in sl)


def test_apply_edits_keeps_indent():
    src = "a\n    b;\nc\n"
    assert propose.apply_edits(src, [{"line": 2, "new": "x;"}]) == "a\n    x;\nc\n"
    with pytest.raises(ValueError):
        propose.apply_edits(src, [{"line": 9, "new": "x"}])


def _have_tools():
    try:
        tracecheck.find_cc()
    except RuntimeError:
        return False
    return fret.available()


@pytest.mark.skipif(not _have_tools(), reason="needs C compiler and Node.js")
def test_feedback_loop_fixes_seeded_fault_without_llm():
    """With an LLM that gives no usable answer, template repair must still find the valid fix,
    the localiser must rank the faulty line first, and the regression test must be short."""
    src = (LM / "lm.c").read_text()
    faulty = src.replace("if (in->timer_120sec_expire || in->emergency_button) {",
                         "if (in->timer_120sec_expire) {")
    p = propose.propose(LM, "LM-011", faulty, save=False, llm=lambda *a: {})
    assert p["status"] == "code_fix_proposed"
    assert p["code_fix"]["method"] == "template"
    assert p["code_fix"]["source"].strip() == src.strip()
    bad_line = next(i for i, l in enumerate(faulty.splitlines(), 1) if "if (in->timer_120sec_expire) {" in l)
    assert p["localization"][0]["line"] == bad_line
    assert len(p["regression_test"]["inputs"]) <= 3


def test_real_conflict_detection():
    a = ptltl.parse("((s & (Z (! s))) -> v)")          # start rises -> valve open
    b = ptltl.parse("((e & (Z (! e))) -> (! v))")      # emergency rises -> valve closed
    trace = [{"s": False, "e": False, "v": False}, {"s": True, "e": True, "v": False}]
    assert propose.is_real_conflict(trace, trace, {"A": a, "B": b}, ["v"])
    only_start = [{"s": False, "e": False, "v": False}, {"s": True, "e": False, "v": False}]
    assert not propose.is_real_conflict(only_start, only_start, {"A": a, "B": b}, ["v"])


@pytest.mark.skipif(not _have_tools(), reason="needs C compiler and Node.js")
def test_code_bug_never_weakens_requirement():
    """A code fault (negation removed) must not lead to a requirement correction, even if the
    LLM offers one: the requirements themselves are consistent on the failing trace."""
    src = (LM / "lm.c").read_text()
    faulty = src.replace("if (level_1_rise || emergency_rise) {", "if (level_1_rise || !emergency_rise) {")
    assert faulty != src
    offered = {"fretish": "when liquid_level_1 liquid_mixer shall immediately satisfy true"}
    p = propose.propose(LM, "LM-002", faulty, save=False,
                        llm=lambda system, *a: offered if "conflict" in system else {})
    assert p["status"] != "requirement_fix_proposed"


@pytest.mark.skipif(not _have_tools(), reason="needs C compiler and Node.js")
def test_conflict_leads_to_requirement_fix():
    answer = {"explanation": "add emergency exception",
              "fretish": "when start_button liquid_mixer shall immediately satisfy "
                         "if (! liquid_level_1 & ! emergency_button) then valve_0"}

    def llm(system, user, model, temperature):
        return answer if "conflict" in system else {}

    p = propose.propose(LM, "LM-001", save=False, llm=llm)
    assert p["status"] == "requirement_fix_proposed"
    assert p["requirement_fix"]["fretish"] == answer["fretish"]
