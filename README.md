# VeriShield

An offline requirements-to-runtime assurance loop. It joins NASA FRET, Copilot
and Ogma with a local LLM. It runs on Windows with no internet after setup.

Plan: [docs/idea.md](docs/idea.md).

## Pipeline

1. **SRS → FRETish** (new, `srs2fret/`) — local LLM converts plain requirements to FRETish.
2. **FRET** — formalises requirements; engineer reviews.
3. **Requirement–code check** (new, `reqcode/`) — compares formal conditions with the C code.
4. **Copilot** — generates hard real-time C monitors.
5. **Ogma + Shield** (new, `shield/`) — monitor handlers block unsafe values and apply a safe fallback.
6. **Feedback** (new, `feedback/`) — trace violation to requirement and code; LLM proposes fix + regression test; engineer approves.

## Status

| Module | Status |
|---|---|
| `srs2fret/` FRETish checker | Done — accepts all 198 FRET case-study requirements |
| `srs2fret/` LLM converter + evaluation | Done — see `eval/results/` |
| `fretcore/` NASA FRET formaliser on Windows | Done — native Node.js, no WSL/GUI; reproduces FRET's stored formulas |
| `reqcode/` requirement–code check (trace testing vs FRET pt formulas) | Done — `targets/liquid_mixer` |
| `dashboard/` engineer UI | Done for stages 1–3; Shield and Feedback pages are placeholders |
| Copilot / Ogma builds | GHC 9.10.3 + Cabal 3.12 installed; build next |
| `shield/`, `feedback/` | Not started |

## Folders

| Folder | Content |
|---|---|
| `docs/` | Idea, proposal, report |
| `tools/` | FRET, Copilot, Ogma checkouts (not in git; see `tools/VERSIONS.md`) |
| `srs2fret/` | FRETish checker, LLM converter, evaluation |
| `reqcode/` | Requirement–code consistency check |
| `shield/` | Shield handlers and fallback table (C) |
| `feedback/` | Trace, fix and test proposals |
| `dashboard/` | Streamlit engineer UI |
| `eval/results/` | Measured evaluation results (JSON) |
| `tests/` | pytest tests |

## Setup

```powershell
cd "C:\Users\Rekhashree N\VeriShield"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
ollama pull qwen2.5-coder:7b
cd fretcore; npm install; cd ..        # NASA FRET formaliser (needs Node.js)
```

## Commands

```powershell
python -m pytest tests -q                 # unit tests
python -m srs2fret.evaluate               # SRS -> FRETish on FRET's 61 ground-truth requirements
python -m srs2fret.evaluate --limit 5     # quick run
python -m reqcode.tracecheck targets/liquid_mixer   # requirement-code check
streamlit run dashboard/app.py            # engineer dashboard -> http://localhost:8501
```
