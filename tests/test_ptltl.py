import pytest

from reqcode import ptltl
from srs2fret import dataset, fret


def tr(**cols):
    """Build a trace from columns: tr(a=[1,0,1], b=[0,0,1])."""
    n = len(next(iter(cols.values())))
    return [{k: (bool(v[i]) if isinstance(v[i], int) and k.islower() and v[i] in (0, 1) else v[i])
             for k, v in cols.items()} for i in range(n)]


def b(*vals):
    return [bool(v) for v in vals]


def test_previous_and_weak_previous():
    t = tr(a=[1, 0, 1])
    assert ptltl.evaluate("Y a", t) == b(0, 1, 0)
    assert ptltl.evaluate("Z a", t) == b(1, 1, 0)
    assert ptltl.evaluate("Z FALSE", t) == b(1, 0, 0)       # FRET's "first time point"


def test_historically_and_once():
    t = tr(a=[1, 1, 0, 1])
    assert ptltl.evaluate("H a", t) == b(1, 1, 0, 0)
    assert ptltl.evaluate("O (! a)", t) == b(0, 0, 1, 1)


def test_bounded():
    t = tr(a=[1, 0, 0, 0, 1])
    # O[0,1] a: a now or one step ago
    assert ptltl.evaluate("O[0,1] a", t) == b(1, 1, 0, 0, 1)
    # H[0,2] !a : !a in the last 3 steps (fewer at the start)
    assert ptltl.evaluate("H[0,2] (! a)", t) == b(0, 0, 0, 1, 0)


def test_since_and_triggered():
    t = tr(p=[0, 1, 1, 0, 1], q=[0, 1, 0, 0, 0])
    assert ptltl.evaluate("p S q", t) == b(0, 1, 1, 0, 0)
    assert ptltl.evaluate("p SI q", t) == b(0, 1, 1, 0, 0)
    t2 = tr(p=[1, 1, 0], q=[1, 0, 0])
    assert ptltl.evaluate("p SI q", t2) == b(1, 1, 0)
    # p T q = !(!p S !q)
    assert ptltl.evaluate("p T q", t) == [not v for v in ptltl.evaluate("(! p) S (! q)", t)]


def test_numeric_and_functions():
    t = [{"x": -3.0}, {"x": 2.0}]
    assert ptltl.evaluate("absReal(x) <= 2.5", t) == b(0, 1)
    assert ptltl.evaluate("(x * 2) + 1 > 0", t) == b(0, 1)


def test_fret_within_formula():
    # FRET pt for "sw shall within 2 ticks satisfy x" (pattern from FRET docs, 500 -> 2)
    f = "(H ((H (! x)) -> (O[0,1] (Z FALSE))))"
    assert ptltl.first_violation(f, tr(x=[0, 1, 0, 0])) is None
    assert ptltl.first_violation(f, tr(x=[0, 0, 0, 1])) == 2


def test_liquid_mixer_emergency_requirement():
    # FRET pt for LM-009: when emergency_button the liquid_mixer shall immediately satisfy ! valve_0
    f = "(H ((emergency_button & (Z (! emergency_button))) -> (! valve_0)))"
    good = tr(emergency_button=[0, 1, 1], valve_0=[1, 0, 0])
    bad = tr(emergency_button=[0, 1, 1], valve_0=[1, 1, 0])
    assert ptltl.first_violation(f, good) is None
    assert ptltl.first_violation(f, bad) == 1


def test_unknown_variable_is_an_error():
    with pytest.raises(ptltl.PtltlError):
        ptltl.evaluate("H y", tr(x=[1]))


@pytest.mark.skipif(not fret.available(), reason="Node.js / fretcore not installed")
def test_parses_every_fret_case_study_formula():
    reqs = dataset.load_all()
    out = fret.formalize([r.fulltext for r in reqs])
    pts = [o["pt"] for o in out if o["ok"]]
    assert len(pts) > 190
    for p in pts:
        ptltl.parse(p)
