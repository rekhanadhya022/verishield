from pathlib import Path

import pytest

from reqcode import tracecheck
from srs2fret import fret

ROOT = Path(__file__).resolve().parents[1]
LM = ROOT / "targets" / "liquid_mixer"


def test_edge_traces_cover_every_pair():
    ins = ["a", "b", "c"]
    traces = tracecheck.edge_traces(ins)
    assert len(traces) == 3 + 3          # 3 pairs + 3 singles
    assert any(t[1]["a"] and t[1]["b"] and not t[1]["c"] for t in traces)


def test_random_traces_are_reproducible():
    a = tracecheck.random_traces(["x", "y"], 3, 10, seed=7)
    b = tracecheck.random_traces(["x", "y"], 3, 10, seed=7)
    assert a == b and len(a) == 3 and len(a[0]) == 10


def _have_cc() -> bool:
    try:
        tracecheck.find_cc()
        return True
    except RuntimeError:
        return False


needs_tools = pytest.mark.skipif(not (_have_cc() and fret.available()),
                                 reason="needs a C compiler and Node.js")


@needs_tools
def test_liquid_mixer_only_known_conflict():
    """Clean target: the only mismatch is LM-001, which conflicts with LM-009 when start and
    emergency are pressed together (FRET's realizability check reports LM001/LM009 too)."""
    rep = tracecheck.check_target(LM, n_random=50, length=30)
    assert set(rep.by_requirement()) == {"LM-001"}
    for m in rep.mismatches:
        assert m.state["start_button"] and m.state["emergency_button"]


@needs_tools
def test_seeded_fault_is_detected(tmp_path):
    """Seed a fault (valve 2 stays open on emergency) and check that LM-011 is reported."""
    src = (LM / "lm.c").read_text(encoding="utf-8")
    faulty = src.replace("if (in->timer_120sec_expire || in->emergency_button) {",
                         "if (in->timer_120sec_expire) {")
    assert faulty != src
    work = tmp_path / "lm_fault"
    work.mkdir()
    for f in ("lm.h", "harness.c", "target.json"):
        (work / f).write_text((LM / f).read_text(encoding="utf-8"), encoding="utf-8")
    (work / "lm.c").write_text(faulty, encoding="utf-8")
    rep = tracecheck.check_target(work, n_random=50, length=30)
    assert "LM-011" in rep.by_requirement()
