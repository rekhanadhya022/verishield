import pytest

from srs2fret import converter, dataset, fretish
from srs2fret.dataset import Variable


# ---------------------------------------------------------------- checker

def test_all_fret_case_study_requirements_parse():
    reqs = dataset.load_all()
    assert len(reqs) > 100
    failures = [(r.reqid, fretish.check(r.fulltext).message()) for r in reqs
                if not fretish.check(r.fulltext).ok]
    assert failures == []


def test_ground_truth_uses_only_known_variables():
    for r in dataset.ground_truth_pairs():
        assert fretish.check(r.fulltext, r.variable_names).ok, r.reqid


@pytest.mark.parametrize("text", [
    "UAV shall always satisfy altitude <= 120",
    "in hover mode UAV shall always satisfy speed < 2",
    "when battery < 15 the flight_controller shall within 2 seconds satisfy rtl",
    "upon a, and when b, the sys shall at the next timepoint satisfy c",
    "only after mode cruise sys shall eventually satisfy x",
    "sys shall until (a | b) satisfy if !c then d",
    "sys shall, with probability >= 0.9, eventually satisfy x",
    "while x > 3 sys shall never satisfy y = 2 * (z + 1)",
    "sys shall always satisfy absReal(zt - z) <= 0.01.",
])
def test_valid_fretish(text):
    assert fretish.check(text).ok, fretish.check(text).message()


@pytest.mark.parametrize("text", [
    "UAV satisfy altitude <= 120",                  # no 'shall'
    "UAV shall always",                             # no response
    "UAV shall always satisfy altitude <",          # broken expression
    "UAV shall within 5 satisfy x",                 # duration without unit
    "UAV shall always satisfy a < b < c",           # chained comparison
    "UAV shall always satisfy (x & y",              # missing ')'
    "UAV shall always satisfy x extra",             # trailing text
])
def test_invalid_fretish(text):
    assert not fretish.check(text).ok


def test_unknown_variables_are_reported():
    res = fretish.check("UAV shall always satisfy altitude <= max_alt", {"altitude"})
    assert not res.ok
    assert res.unknown_identifiers == ["max_alt"]


def test_canonical_ignores_spacing_parentheses_and_operand_order():
    a = fretish.parse("when x the sys shall immediately satisfy !valve_1 & (b | a)")
    b = fretish.parse("when x sys shall immediately satisfy ((a | b) & ! valve_1).")
    assert a.canonical() == b.canonical()


@pytest.mark.parametrize("expr", [
    "valve_0 = false",       # FRET: relational operands must be numeric_expr
    "valve_0 != true",
    "(a & b) > 3",
    "x & 3",
    "!5",
    "-(a & b)",
])
def test_type_errors_rejected_like_fret(expr):
    res = fretish.check(f"sys shall always satisfy {expr}")
    assert not res.ok, expr


def test_bool_literal_error_gives_useful_hint():
    res = fretish.check("sys shall always satisfy valve_0 = false")
    assert "!x" in res.message()


def test_double_negation_canonical():
    a = fretish.parse("sys shall always satisfy !!valve_0")
    b = fretish.parse("sys shall always satisfy valve_0")
    assert a.canonical() == b.canonical()


def test_parts():
    r = fretish.parse("in flight mode when alt > 100 UAV shall within 3 secs satisfy warn")
    assert r.parts() == {
        "scope": "in mode flight",
        "condition": "when (alt > 100)",
        "component": "UAV",
        "timing": "within 3 seconds",
        "response": "warn",
    }


# ---------------------------------------------------------------- converter (no LLM)

@pytest.mark.parametrize("raw,expected", [
    ("UAV shall always satisfy x", "UAV shall always satisfy x"),
    ("```\nUAV shall always satisfy x\n```", "UAV shall always satisfy x"),
    ("FRETish: UAV shall always satisfy x", "UAV shall always satisfy x"),
    ('"UAV shall always satisfy x"', "UAV shall always satisfy x"),
    ("\n\n  UAV shall always satisfy x\nThis means ...", "UAV shall always satisfy x"),
])
def test_clean_output(raw, expected):
    assert converter.clean_output(raw) == expected


def test_convert_retries_then_succeeds():
    answers = iter(["UAV shall always satisfy alt <= 120",        # unknown variable
                    "UAV shall always satisfy altitude <= 120"])
    res = converter.convert("Altitude shall stay at or below 120.", "UAV",
                            [Variable("altitude")], chat=lambda *a: next(answers), validator=None)
    assert res.ok
    assert res.fretish == "UAV shall always satisfy altitude <= 120"
    assert len(res.attempts) == 2
    assert "Unknown variable" in res.attempts[0].message


def test_convert_gives_up_after_max_attempts():
    res = converter.convert("x", "UAV", [Variable("a")], max_attempts=3,
                            chat=lambda *a: "not fretish at all", validator=None)
    assert not res.ok
    assert len(res.attempts) == 3


@pytest.mark.parametrize("before,after", [
    ("sys shall always satisfy valve = false", "sys shall always satisfy !valve"),
    ("sys shall always satisfy valve = TRUE", "sys shall always satisfy valve"),
    ("sys shall always satisfy valve != true", "sys shall always satisfy !valve"),
    ("sys shall always satisfy false = valve", "sys shall always satisfy !valve"),
    ("sys shall always satisfy speed = 0", "sys shall always satisfy speed = 0"),   # not boolean
    ("sys shall always satisfy level = false", "sys shall always satisfy level = false"),  # numeric var
])
def test_boolean_repair_only_touches_boolean_variables(before, after):
    variables = [Variable("valve", "boolean"), Variable("speed", "double"), Variable("level", "double")]
    assert converter.repair_boolean_comparisons(before, variables) == after


def test_repair_is_used_and_recorded():
    res = converter.convert("close the valve", "sys", [Variable("valve", "boolean")],
                            chat=lambda *a: "sys shall always satisfy valve = false", validator=None)
    assert res.ok and res.repaired
    assert res.fretish == "sys shall always satisfy !valve"
    assert res.attempts[-1].message.startswith("auto-repair")


def test_retries_raise_temperature():
    temps = []

    def chat(model, messages, temperature):
        temps.append(temperature)
        return "not fretish"

    converter.convert("x", "sys", [Variable("a")], chat=chat, validator=None, max_attempts=3)
    assert temps == [0.0, 0.4, 0.7]


def test_external_validator_rejection_is_fed_back():
    answers = iter(["UAV shall always satisfy abs(a) <= 1",
                    "UAV shall always satisfy absReal(a) <= 1"])
    reject_abs = lambda t: "reserved: abs" if "abs(" in t else ""
    res = converter.convert("x", "UAV", [Variable("a")], chat=lambda *a: next(answers),
                            validator=reject_abs)
    assert res.ok
    assert res.fretish == "UAV shall always satisfy absReal(a) <= 1"
    assert res.attempts[0].message == "reserved: abs"


def test_examples_come_from_other_projects():
    pairs = dataset.ground_truth_pairs()
    target = pairs[0]
    ex = converter.select_examples(target, pairs)
    assert ex
    assert all(e.project != target.project and e.reqid != target.reqid for e in ex)
