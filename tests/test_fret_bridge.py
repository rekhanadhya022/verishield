import pytest

from srs2fret import dataset, fret

pytestmark = pytest.mark.skipif(not fret.available(), reason="Node.js / fretcore not installed")


def test_matches_fret_documentation_example():
    # Example from tools/fret/fret-electron/docs/_media/cli/cli.md
    [r] = fret.formalize(["sw shall within 500 ticks satisfy x"])
    assert r["ok"]
    assert fret.normalise_formula(r["ft"]) == "((F[0,500] x) | (F[0,499] LAST))"


def test_rejects_invalid_text():
    [r] = fret.formalize(["this is not fretish"])
    assert not r["ok"]
    assert r["error"]


def test_equivalent_wordings_give_same_formula():
    a, b = fret.formalize([
        "when emergency_button the liquid_mixer shall immediately satisfy ! valve_1",
        "when emergency_button liquid_mixer shall immediately satisfy !valve_1",
    ])
    assert a["ok"] and b["ok"]
    assert fret.normalise_formula(a["pt"]) == fret.normalise_formula(b["pt"])


def test_case_study_formulas_match_fret_exports():
    """Our wrapper must give the same pt formula that FRET stored in its own exports."""
    import json
    path = dataset.CASE_STUDIES / "LiquidMixer" / "LM_reqts_and_vars.json"
    reqs = json.loads(path.read_text(encoding="utf-8"))["requirements"]
    stored = [(r["fulltext"], r["semantics"].get("ptExpanded")) for r in reqs
              if r.get("semantics", {}).get("ptExpanded")]
    assert stored
    out = fret.formalize([t for t, _ in stored])
    for (text, pt), res in zip(stored, out):
        assert res["ok"], text
        assert fret.normalise_formula(res["pt"]) == fret.normalise_formula(pt), text
