"""VeriShield engineer dashboard (local, offline).

Run from the project folder:
    .venv\\Scripts\\streamlit run dashboard/app.py
"""

from __future__ import annotations

import html
import json
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from srs2fret import converter, dataset, fret, fretish  # noqa: E402
from srs2fret.dataset import Variable  # noqa: E402

DATA = ROOT / "data"
ACCEPTED = DATA / "accepted_requirements.json"
AUDIT = DATA / "audit.jsonl"
RESULTS = ROOT / "eval" / "results"
TARGETS = ROOT / "targets"

st.set_page_config(page_title="VeriShield", page_icon=":material/shield:", layout="wide")

# ================================================================ style (neutral palette)

INK, MUTED, LINE, PANEL, ACCENT = "#1F2933", "#6B7280", "#E5E7EB", "#F8F9FA", "#3E5A73"
OK_C, WARN_C, BAD_C, TEAL = "#2F7D5B", "#B7791F", "#B04A4A", "#2C7A7B"

st.markdown(f"""
<style>
  .block-container {{ padding-top: 2.2rem; max-width: 1350px; }}
  h1, h2, h3 {{ color: {INK}; letter-spacing: -0.01em; }}
  .vs-header {{ border-bottom: 1px solid {LINE}; padding-bottom: .8rem; margin-bottom: 1.2rem;
                position: relative; }}
  .vs-header::after {{ content: ""; position: absolute; left: 0; bottom: -1px; width: 64px; height: 3px;
                       background: linear-gradient(90deg, {ACCENT}, {TEAL}); border-radius: 2px; }}
  .vs-kpi {{ border-top: 3px solid {ACCENT} !important; }}
  .vs-kpi.ok {{ border-top-color: {OK_C} !important; }}
  .vs-kpi.warn {{ border-top-color: {WARN_C} !important; }}
  .vs-kpi.bad {{ border-top-color: {BAD_C} !important; }}
  .vs-kpi.teal {{ border-top-color: {TEAL} !important; }}
  .vs-header .t {{ font-size: 1.65rem; font-weight: 650; color: {INK}; }}
  .vs-header .s {{ color: {MUTED}; font-size: .92rem; margin-top: .15rem; }}
  .vs-eyebrow {{ text-transform: uppercase; font-size: .72rem; letter-spacing: .08em;
                 color: {MUTED}; font-weight: 600; margin: 1.4rem 0 .5rem; }}
  .vs-card {{ border: 1px solid {LINE}; border-radius: 8px; padding: .9rem 1rem;
              background: #fff; height: 100%; }}
  .vs-kpi .v {{ font-size: 1.7rem; font-weight: 650; color: {INK}; line-height: 1.2; }}
  .vs-kpi .l {{ font-size: .78rem; color: {MUTED}; margin-top: .2rem; }}
  .vs-kpi .n {{ font-size: .74rem; color: {MUTED}; margin-top: .35rem; border-top: 1px dashed {LINE};
                padding-top: .35rem; }}
  .vs-steps {{ display: grid; grid-template-columns: repeat(6, 1fr); gap: .6rem; }}
  .vs-step {{ border: 1px solid {LINE}; border-radius: 8px; padding: .75rem .8rem; background: #fff;
              position: relative; }}
  .vs-step.done {{ border-left: 3px solid {OK_C}; background: linear-gradient(180deg, #F3F9F6, #fff 60%); }}
  .vs-step.part {{ border-left: 3px solid {WARN_C}; background: linear-gradient(180deg, #FDF8EE, #fff 60%); }}
  .vs-step.todo {{ border-left: 3px solid {LINE}; background: {PANEL}; }}
  .vs-step .num {{ font-size: .7rem; color: {MUTED}; font-weight: 600; letter-spacing: .05em; }}
  .vs-step .name {{ font-weight: 600; color: {INK}; margin: .15rem 0 .25rem; font-size: .92rem; }}
  .vs-step .desc {{ font-size: .78rem; color: {MUTED}; min-height: 2.4em; }}
  .vs-pill {{ display: inline-block; font-size: .7rem; padding: .1rem .5rem; border-radius: 999px;
              border: 1px solid {LINE}; color: {MUTED}; background: #fff; margin-top: .45rem; }}
  .vs-pill.ok {{ border-color: {OK_C}; color: {OK_C}; background: #EEF7F2; }}
  .vs-pill.warn {{ border-color: {WARN_C}; color: {WARN_C}; background: #FDF6E7; }}
  .vs-pill.bad {{ border-color: {BAD_C}; color: {BAD_C}; background: #FBEFEF; }}
  .vs-mono {{ font-family: ui-monospace, Consolas, monospace; font-size: .82rem; color: {INK};
              background: {PANEL}; border: 1px solid {LINE}; border-radius: 6px; padding: .5rem .65rem;
              white-space: pre-wrap; word-break: break-word; }}
  .vs-note {{ font-size: .8rem; color: {MUTED}; }}
  .vs-row {{ display: flex; justify-content: space-between; gap: 1rem; padding: .45rem 0;
             border-bottom: 1px solid {LINE}; font-size: .86rem; }}
  .vs-row:last-child {{ border-bottom: 0; }}
  .vs-row .k {{ color: {INK}; font-weight: 500; }}
  .vs-row .d {{ color: {MUTED}; text-align: right; overflow: hidden; text-overflow: ellipsis;
                white-space: nowrap; max-width: 60%; }}
  div[data-testid="stMetric"] {{ border: 1px solid {LINE}; border-radius: 8px; padding: .6rem .8rem; }}
  section[data-testid="stSidebar"] {{ border-right: 1px solid {LINE}; }}
  @media (max-width: 900px) {{ .vs-steps {{ grid-template-columns: repeat(2, 1fr); }} }}
</style>
""", unsafe_allow_html=True)


def header(title: str, subtitle: str = "") -> None:
    st.markdown(f'<div class="vs-header"><div class="t">{html.escape(title)}</div>'
                f'<div class="s">{html.escape(subtitle)}</div></div>', unsafe_allow_html=True)


def eyebrow(text: str) -> None:
    st.markdown(f'<div class="vs-eyebrow">{html.escape(text)}</div>', unsafe_allow_html=True)


def kpi(col, value: str, label: str, note: str = "", tone: str = "") -> None:
    n = f'<div class="n">{html.escape(note)}</div>' if note else ""
    col.markdown(f'<div class="vs-card vs-kpi {tone}"><div class="v">{html.escape(value)}</div>'
                 f'<div class="l">{html.escape(label)}</div>{n}</div>', unsafe_allow_html=True)


def mono(text: str) -> None:
    st.markdown(f'<div class="vs-mono">{html.escape(text)}</div>', unsafe_allow_html=True)


def pill(text: str, kind: str = "") -> str:
    return f'<span class="vs-pill {kind}">{html.escape(text)}</span>'


# ================================================================ data helpers

def audit(action: str, **details) -> None:
    DATA.mkdir(exist_ok=True)
    entry = {"time": datetime.now().isoformat(timespec="seconds"), "action": action, **details}
    with open(AUDIT, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def read_audit() -> list[dict]:
    if not AUDIT.exists():
        return []
    return [json.loads(l) for l in AUDIT.read_text(encoding="utf-8").splitlines() if l.strip()]


def load_accepted() -> list[dict]:
    return json.loads(ACCEPTED.read_text(encoding="utf-8")) if ACCEPTED.exists() else []


def save_accepted(items: list[dict]) -> None:
    DATA.mkdir(exist_ok=True)
    ACCEPTED.write_text(json.dumps(items, indent=2), encoding="utf-8")


def latest(prefix: str) -> Path | None:
    files = sorted(RESULTS.glob(f"{prefix}*.json"), key=lambda p: p.stat().st_mtime)
    return files[-1] if files else None


@st.cache_data(ttl=30)
def tool_status() -> dict[str, tuple[bool, str]]:
    status: dict[str, tuple[bool, str]] = {}
    try:
        import ollama
        models = [m.model for m in ollama.list().models]
        ok = any(m.startswith(converter.DEFAULT_MODEL) for m in models)
        status["Local LLM"] = (ok, f"Ollama · {converter.DEFAULT_MODEL}" + ("" if ok else " (not pulled)"))
    except Exception as e:
        status["Local LLM"] = (False, f"Ollama not reachable ({e.__class__.__name__})")
    status["NASA FRET formaliser"] = (fret.available(), "fretcore on Node.js" if fret.available()
                                      else "run: cd fretcore; npm install")
    try:
        from reqcode import tracecheck
        status["C compiler"] = (True, tracecheck.find_cc()[0])
    except Exception as e:
        status["C compiler"] = (False, str(e))
    ghc = shutil.which("ghc") or (r"C:\ghcup\bin\ghc.exe" if Path(r"C:\ghcup\bin\ghc.exe").exists() else "")
    status["GHC / Cabal"] = (bool(ghc), ghc or "not installed")
    cop = Path(r"C:\cabal\bin\ogma.exe")
    ogma = shutil.which("ogma") or (str(cop) if cop.exists() else "")
    status["Copilot + Ogma"] = (bool(ogma), ogma or "not built yet")
    return status


def split_requirements(text: str) -> list[str]:
    out = []
    for line in text.splitlines():
        line = line.strip(" -•\t")
        if line:
            out.extend(p.strip() for p in re.split(r"(?<=[.;])\s+(?=[A-Z])", line) if p.strip())
    return out


def pdf_text(data: bytes) -> str:
    import fitz  # PyMuPDF
    with fitz.open(stream=data, filetype="pdf") as doc:
        text = "\n".join(page.get_text() for page in doc)
    sentences = re.split(r"(?<=[.])\s+", re.sub(r"\s+", " ", text))
    return "\n".join(s for s in sentences if re.search(r"\b(shall|must)\b", s, re.I))


def variables_from_df(df: pd.DataFrame) -> list[Variable]:
    out = []
    for _, row in df.iterrows():
        name = str(row.get("name") or "").strip()
        if name and name.lower() != "nan":
            out.append(Variable(name, str(row.get("type") or ""), str(row.get("role") or ""),
                                str(row.get("description") or "")))
    return out


def pct(x) -> str:
    return "–" if x is None else f"{x:.0%}"


# ================================================================ pages

STAGES = [
    ("01", "SRS → FRETish", "Local LLM drafts formal requirements", "done"),
    ("02", "FRET", "Formalises to temporal logic", "done"),
    ("03", "Req–code check", "Traces of C code vs FRET formulas", "done"),
    ("04", "Copilot", "Hard real-time C monitors", "done"),
    ("05", "Ogma + Shield", "Block unsafe value, apply fallback", "done"),
    ("06", "Feedback", "Trace → fix + test → approval", "done"),
]
STAGE_LABEL = {"done": ("working", "ok"), "part": ("tools installed", "warn"), "todo": ("not built", "")}


def tone_for(rate, good: float = 0.9, ok: float = 0.6) -> str:
    if rate is None:
        return ""
    return "ok" if rate >= good else ("warn" if rate >= ok else "bad")


def page_overview() -> None:
    header("VeriShield", "Offline requirements-to-runtime assurance for all kinds of aircraft software "
                         "(fixed-wing, rotary-wing, manned and UAV) · NASA FRET · Copilot · Ogma · local LLM")

    ev = latest("srs2fret_")
    ev_s = json.loads(ev.read_text(encoding="utf-8"))["summary"] if ev else None
    rc = latest("reqcode_")
    rc_d = json.loads(rc.read_text(encoding="utf-8")) if rc else None
    tools = tool_status()

    c = st.columns(4)
    n_ok = sum(ok for ok, _ in tools.values())
    kpi(c[0], f"{n_ok}/{len(tools)}", "Tools ready", "this workstation",
        "ok" if n_ok == len(tools) else "warn")
    kpi(c[1], str(len(load_accepted())), "Accepted formal requirements", "engineer-approved", "teal")
    kpi(c[2], pct(ev_s.get("fret_valid_rate")) if ev_s else "–", "LLM output accepted by FRET",
        f"n = {ev_s['n']} · {ev.name[9:24]}" if ev_s else "no run yet",
        tone_for(ev_s.get("fret_valid_rate") if ev_s else None, 0.8, 0.6))
    if rc_d:
        n_req = len({m["reqid"] for m in rc_d["mismatches"]})
        kpi(c[3], f"{n_req}/{rc_d['requirements']}", "Requirements with code mismatch",
            f"{rc_d['target']} · {rc_d['steps']:,} steps checked", "bad" if n_req else "ok")
    else:
        kpi(c[3], "–", "Requirements with code mismatch", "no check yet")

    eyebrow("Pipeline")
    cells = []
    for num, name, desc, state in STAGES:
        label, kind = STAGE_LABEL[state]
        cells.append(f'<div class="vs-step {state}"><div class="num">STAGE {num}</div>'
                     f'<div class="name">{html.escape(name)}</div><div class="desc">{html.escape(desc)}</div>'
                     f'{pill(label, kind)}</div>')
    st.markdown(f'<div class="vs-steps">{"".join(cells)}</div>', unsafe_allow_html=True)

    left, right = st.columns([1.1, 1])
    with left:
        eyebrow("Workstation")
        rows = "".join(
            f'<div class="vs-row"><span class="k">{html.escape(k)} '
            f'{pill("ready", "ok") if ok else pill("missing", "bad")}</span>'
            f'<span class="d" title="{html.escape(d)}">{html.escape(d)}</span></div>'
            for k, (ok, d) in tools.items())
        st.markdown(f'<div class="vs-card">{rows}</div>', unsafe_allow_html=True)
        if st.button("Refresh", icon=":material/refresh:"):
            tool_status.clear()
            st.rerun()
    with right:
        eyebrow("Recent activity")
        acts = read_audit()[-8:][::-1]
        if acts:
            rows = "".join(
                f'<div class="vs-row"><span class="k">{html.escape(a["action"])}</span>'
                f'<span class="d">{html.escape(a["time"].replace("T", " "))}</span></div>' for a in acts)
            st.markdown(f'<div class="vs-card">{rows}</div>', unsafe_allow_html=True)
        else:
            st.markdown('<div class="vs-card vs-note">No activity yet.</div>', unsafe_allow_html=True)


def page_requirements() -> None:
    header("Requirements", "Plain SRS → FRETish with the local LLM. NASA FRET checks every line; "
                           "an engineer accepts each one.")

    tab_in, tab_review, tab_acc = st.tabs(["Input", "Review", "Accepted"])

    with tab_in:
        left, right = st.columns([1.2, 1])
        with left:
            eyebrow("Source")
            src = st.segmented_control("Source", ["Paste", "Upload SRS", "FRET example"],
                                       default="Paste", label_visibility="collapsed")
            if src == "FRET example":
                pairs = dataset.ground_truth_pairs()
                proj = st.selectbox("Project", sorted({p.project for p in pairs}))
                reqs = [p for p in pairs if p.project == proj]
                comp = st.selectbox("Component", sorted({p.component for p in reqs}))
                reqs = [p for p in reqs if p.component == comp]
                if st.button("Load example", icon=":material/download:"):
                    st.session_state.srs_text = "\n".join(r.rationale for r in reqs)
                    st.session_state.component = comp
                    st.session_state.vars_df = pd.DataFrame(
                        [{"name": v.name, "type": v.data_type, "role": v.id_type,
                          "description": v.description} for v in reqs[0].variables])
                    st.session_state.reference = {r.rationale: (r.reqid, r.fulltext) for r in reqs}
            elif src == "Upload SRS":
                up = st.file_uploader("SRS document (PDF or TXT)", type=["pdf", "txt"])
                if up is not None and st.button("Extract 'shall' statements", icon=":material/article:"):
                    data = up.read()
                    st.session_state.srs_text = (pdf_text(data) if up.name.lower().endswith(".pdf")
                                                 else data.decode("utf-8", errors="replace"))
                    st.session_state.reference = {}
            st.session_state.component = st.text_input("Component", st.session_state.get("component", "aircraft"))
            st.session_state.srs_text = st.text_area(
                "Requirements — one per line", st.session_state.get("srs_text", ""), height=210,
                placeholder="The altitude of the aircraft shall never exceed 120 metres.")
        with right:
            eyebrow("Variables")
            st.caption("The LLM may only use these names. Descriptions help it choose correctly.")
            default_vars = pd.DataFrame([{"name": "altitude", "type": "double", "role": "Input",
                                          "description": "altitude above ground, m"}])
            st.session_state.vars_df = st.data_editor(
                st.session_state.get("vars_df", default_vars), num_rows="dynamic", width="stretch",
                key="vars_editor", height=300,
                column_config={"role": st.column_config.SelectboxColumn(
                    options=["Input", "Output", "Internal", "Mode"])})

        lines = split_requirements(st.session_state.get("srs_text", ""))
        st.divider()
        c1, c2 = st.columns([1, 3])
        run = c1.button(f"Convert {len(lines)} requirement(s)", type="primary",
                        icon=":material/play_arrow:", disabled=not lines, width="stretch")
        c2.markdown(f'<div class="vs-note" style="padding-top:.55rem">Model {converter.DEFAULT_MODEL} · '
                    f'max 3 attempts · invalid output is returned to the model with the error.</div>',
                    unsafe_allow_html=True)
        if run:
            variables = variables_from_df(st.session_state.vars_df)
            pool = dataset.ground_truth_pairs()
            results = []
            prog = st.progress(0.0, "Converting…")
            for i, text in enumerate(lines, 1):
                pseudo = dataset.FretRequirement("", "__user__", st.session_state.component, "", text, variables)
                try:
                    res = converter.convert(text, st.session_state.component, variables,
                                            converter.select_examples(pseudo, pool))
                    results.append({"srs": text, "fretish": res.fretish, "ok": res.ok,
                                    "attempts": [a.__dict__ for a in res.attempts]})
                except Exception as e:
                    results.append({"srs": text, "fretish": "", "ok": False,
                                    "attempts": [{"fretish": "", "message": f"LLM error: {e}"}]})
                prog.progress(i / len(lines), f"Converted {i} of {len(lines)}")
            st.session_state.conversions = results
            audit("convert", count=len(results), valid=sum(r["ok"] for r in results))
            st.success(f"{sum(r['ok'] for r in results)} of {len(results)} accepted by FRET. "
                       "Open the Review tab.")

    with tab_review:
        results = st.session_state.get("conversions", [])
        if not results:
            st.markdown('<div class="vs-note">Nothing to review. Convert requirements in the Input tab.</div>',
                        unsafe_allow_html=True)
        reference = st.session_state.get("reference", {})
        known = {v.name for v in variables_from_df(st.session_state.get("vars_df", pd.DataFrame()))}
        accepted = load_accepted()
        for i, r in enumerate(results):
            with st.container(border=True):
                top_l, top_r = st.columns([4, 1])
                top_l.markdown(f"**{i + 1:02d}** &nbsp; {html.escape(r['srs'])}", unsafe_allow_html=True)
                top_r.markdown(pill("FRET accepts", "ok") if r["ok"] else pill("needs edit", "bad"),
                               unsafe_allow_html=True)
                edited = st.text_input("FRETish", r["fretish"], key=f"fretish_{i}")
                check = fretish.check(edited, known) if edited else None
                formal = fret.formalize([edited])[0] if edited and fret.available() else None
                left, right = st.columns([3, 1.3])
                with left:
                    if check and not check.ok:
                        st.error(check.message(), icon=":material/error:")
                    elif formal and not formal["ok"]:
                        st.error("NASA FRET: " + formal["error"], icon=":material/error:")
                    elif formal:
                        mono(f"past-time   {formal['pt']}\nfuture-time {formal['ftInf']}")
                    if r["srs"] in reference:
                        rid, ref = reference[r["srs"]]
                        st.caption(f"FRET reference {rid}: {ref}")
                with right:
                    reqid = st.text_input("ID", f"REQ-{i + 1:03d}", key=f"id_{i}")
                    ok = bool(edited) and (check is None or check.ok) and (formal is None or formal["ok"])
                    b1, b2 = st.columns(2)
                    if b1.button("Accept", key=f"acc_{i}", disabled=not ok, type="primary", width="stretch"):
                        accepted = [a for a in accepted if a["id"] != reqid]
                        accepted.append({"id": reqid, "srs": r["srs"], "fretish": edited,
                                         "component": st.session_state.get("component", ""),
                                         "pt": formal["pt"] if formal else "",
                                         "edited_by_engineer": edited != r["fretish"],
                                         "accepted_at": datetime.now().isoformat(timespec="seconds")})
                        save_accepted(accepted)
                        audit("accept", id=reqid, fretish=edited, llm_output=r["fretish"],
                              edited=edited != r["fretish"])
                        st.toast(f"{reqid} accepted")
                    if b2.button("Reject", key=f"rej_{i}", width="stretch"):
                        audit("reject", srs=r["srs"], llm_output=r["fretish"])
                        st.toast("Rejected and logged")
                    with st.popover(f"LLM attempts · {len(r['attempts'])}", width="stretch"):
                        for n, a in enumerate(r["attempts"], 1):
                            st.markdown(f"**{n}.** `{a.get('fretish', '')}`")
                            st.caption(a.get("message", ""))

    with tab_acc:
        acc = load_accepted()
        if not acc:
            st.markdown('<div class="vs-note">No accepted requirements yet.</div>', unsafe_allow_html=True)
        else:
            df = pd.DataFrame(acc)
            st.dataframe(df[["id", "component", "fretish", "pt", "edited_by_engineer", "accepted_at"]],
                         hide_index=True, width="stretch")
            st.download_button("Export JSON", json.dumps(acc, indent=2), "accepted_requirements.json",
                               icon=":material/file_download:")


def _trace_grid(m) -> pd.io.formats.style.Styler:
    steps = [m.window_start + i for i in range(len(m.window))]
    df = pd.DataFrame(m.window, index=[f"t{s}" for s in steps]).T.astype(int)
    fail_col = f"t{m.step}"

    def shade(v):
        return f"background-color: {'#3E5A73' if v else '#F3F4F6'}; color: {'#FFFFFF' if v else '#9AA5B1'};"

    sty = df.style.map(shade)
    sty = sty.set_properties(subset=[fail_col], **{"border-left": "2px solid #1F2933",
                                                    "border-right": "2px solid #1F2933"})
    return sty


def page_codecheck() -> None:
    header("Requirement–code check", "Run the target C code on many input traces; evaluate NASA FRET's "
                                     "formula for every requirement at every step.")
    targets = sorted(p.parent.name for p in TARGETS.glob("*/target.json"))
    if not targets:
        st.info("No targets in targets/.")
        return

    with st.container(border=True):
        c = st.columns([1.6, 1, 1, 1, 1.2])
        tgt = c[0].selectbox("Target", targets)
        n = c[1].number_input("Random traces", 10, 2000, 200, step=50)
        length = c[2].number_input("Steps / trace", 5, 500, 40, step=5)
        seed = c[3].number_input("Seed", 0, 10_000, 1)
        c[4].markdown("<div style='height:1.75rem'></div>", unsafe_allow_html=True)
        run = c[4].button("Run check", type="primary", icon=":material/play_arrow:", width="stretch")
        spec = json.loads((TARGETS / tgt / "target.json").read_text(encoding="utf-8"))
        st.caption(f"{spec.get('description', '')} · inputs: {', '.join(spec['inputs'])}")

    if run:
        from reqcode import tracecheck
        try:
            with st.spinner("Compiling · running traces · checking formulas"):
                rep = tracecheck.check_target(TARGETS / tgt, int(n), int(length), int(seed))
        except Exception as e:
            st.error(str(e))
            return
        st.session_state.codecheck = rep
        audit("codecheck", target=tgt, traces=rep.traces, mismatches=len(rep.mismatches))

    rep = st.session_state.get("codecheck")
    if not rep or rep.target != spec["name"]:
        return
    by = rep.by_requirement()
    c = st.columns(4)
    kpi(c[0], str(rep.requirements), "Requirements checked", tone="teal")
    kpi(c[1], f"{rep.traces:,}", "Traces", "random + simultaneous-edge")
    kpi(c[2], f"{rep.steps:,}", "Steps evaluated")
    kpi(c[3], str(len(by)), "Requirements with mismatch", tone="bad" if by else "ok")

    eyebrow("Result per requirement")
    all_ids = sorted({r.reqid for r in dataset.load_all() if r.project == spec["fret_project"]})
    summary = pd.DataFrame([{"requirement": rid, "status": "mismatch" if rid in by else "consistent",
                             "failing traces": len(by.get(rid, []))} for rid in all_ids])
    st.dataframe(summary, hide_index=True, width="stretch",
                 column_config={"failing traces": st.column_config.ProgressColumn(
                     min_value=0, max_value=max(1, rep.traces), format="%d")})

    for reqid, ms in sorted(by.items()):
        m = min(ms, key=lambda m: (not m.trace_id.startswith("edge"), m.step))
        with st.expander(f"{reqid} · {len(ms)} failing trace(s) · first at trace {m.trace_id}, step {m.step}"):
            mono(m.fretish)
            st.caption("Signals over the steps before the failure (dark = true). The framed column is the "
                       "failing step.")
            if m.window:
                st.dataframe(_trace_grid(m), width="stretch")
            true_now = [k for k, v in m.state.items() if v]
            st.markdown(f'<div class="vs-note">True at the failing step: {html.escape(", ".join(true_now))}'
                        f'</div>', unsafe_allow_html=True)


def page_evaluation() -> None:
    header("Evaluation", "Measured results only. Each run is stored in eval/results/.")
    files = sorted(RESULTS.glob("srs2fret_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not files:
        st.info("No results yet. Run: python -m srs2fret.evaluate")
        return
    f = st.selectbox("SRS → FRETish run", files, format_func=lambda p: p.name)
    data = json.loads(f.read_text(encoding="utf-8"))
    s = data["summary"]

    c = st.columns(4)
    kpi(c[0], pct(s.get("fret_valid_rate")), "Accepted by NASA FRET", f"n = {s['n']}",
        tone_for(s.get("fret_valid_rate"), 0.8, 0.6))
    kpi(c[1], pct(s.get("formula_match_rate")), "Same FRET formula as reference",
        "lower bound on correct meaning", tone_for(s.get("formula_match_rate"), 0.6, 0.2))
    kpi(c[2], pct(s.get("exact_rate")), "Exact text match", tone="teal")
    kpi(c[3], f"{s.get('mean_seconds', 0):.1f} s", "Mean time per requirement",
        f"{s.get('mean_attempts', 0):.2f} attempts on average")

    left, right = st.columns([1, 1.2])
    with left:
        eyebrow("Match rate per FRETish part")
        parts = ["scope", "condition", "component", "timing", "response"]
        st.bar_chart(pd.DataFrame({"rate": [s[f"{p}_match_rate"] for p in parts]}, index=parts),
                     color="#5B7083", height=260, horizontal=True)
    with right:
        eyebrow("Per project")
        pp = pd.DataFrame(s["per_project"]).T.reset_index(names="project")
        st.dataframe(pp, hide_index=True, width="stretch", column_config={
            c: st.column_config.ProgressColumn(c.replace("_", " "), min_value=0, max_value=1, format="percent")
            for c in pp.columns if c.endswith("_rate")})

    eyebrow("Rows")
    rows = pd.DataFrame(data["rows"])
    if st.toggle("Only rows without formula match") and "formula_match" in rows:
        rows = rows[rows["formula_match"] != True]  # noqa: E712
    cols = [c for c in ["reqid", "project", "srs", "expected", "predicted", "fret_valid",
                        "formula_match", "repaired", "attempts"] if c in rows]
    st.dataframe(rows[cols], hide_index=True, width="stretch", height=420)

    mut = latest("mutation_")
    if mut:
        m = json.loads(mut.read_text(encoding="utf-8"))
        st.divider()
        header("Fault seeding", f"{m['target']} · {m['mutants']} mutants · {m['traces']} traces · {mut.name}")
        c = st.columns(5)
        kpi(c[0], pct(m["detection_rate"]), "Detection rate", "killed / behaviour-changing",
            tone_for(m["detection_rate"], 0.9, 0.6))
        kpi(c[1], str(m["killed"]), "Killed", "new requirement violation", "ok")
        kpi(c[2], str(m["survived"]), "Survived", "behaviour changed, no requirement broken",
            "warn" if m["survived"] else "ok")
        kpi(c[3], str(m["equivalent"]), "Equivalent", "same outputs on every trace")
        kpi(c[4], str(m["invalid"]), "Invalid", "did not compile")
        mr = pd.DataFrame(m["rows"])
        mr["new_violations"] = mr["new_violations"].apply(lambda v: ", ".join(v))
        status = st.segmented_control("Status", ["killed", "survived", "equivalent", "invalid"],
                                      selection_mode="multi", default=["survived"])
        st.dataframe(mr[mr["status"].isin(status or [])][
                         ["id", "status", "line", "kind", "mutated", "new_violations"]],
                     hide_index=True, width="stretch")


PROPOSALS = DATA / "proposals"


def _load_proposals() -> list[dict]:
    if not PROPOSALS.exists():
        return []
    out = []
    for p in sorted(PROPOSALS.glob("*.json"), reverse=True):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            d["_path"] = str(p)
            out.append(d)
        except json.JSONDecodeError:
            continue
    return out


def _decide(prop: dict, decision: str, note: str) -> None:
    prop = {k: v for k, v in prop.items() if k != "_path"}
    path = PROPOSALS / f"{prop['id']}.json"
    prop["decision"] = {"decision": decision, "note": note,
                        "time": datetime.now().isoformat(timespec="seconds")}
    if decision == "approved" and prop.get("code_fix"):
        spec = json.loads((TARGETS / prop["target"] / "target.json").read_text(encoding="utf-8"))
        target_src = TARGETS / prop["target"] / spec["controller"]["source"]
        backup = DATA / "backups" / f"{prop['id']}_{target_src.name}"
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_text(target_src.read_text(encoding="utf-8"), encoding="utf-8")
        target_src.write_text(prop["code_fix"]["source"], encoding="utf-8")
        prop["decision"]["backup"] = str(backup)
    if decision == "approved" and prop.get("requirement_fix"):
        acc = [a for a in load_accepted() if a["id"] != prop["reqid"]]
        acc.append({"id": prop["reqid"], "srs": prop.get("rationale", ""),
                    "fretish": prop["requirement_fix"]["fretish"], "component": prop["target"],
                    "pt": prop["requirement_fix"]["pt"], "edited_by_engineer": False,
                    "accepted_at": prop["decision"]["time"], "source": "feedback requirement fix"})
        save_accepted(acc)
    path.write_text(json.dumps(prop, indent=2), encoding="utf-8")
    audit(f"proposal_{decision}", id=prop["id"], reqid=prop["reqid"], status=prop["status"], note=note)


def page_feedback() -> None:
    header("Feedback", "Violation → requirement and ranked code lines → proposed fix + regression test "
                       "→ engineer decision. Nothing changes without approval.")
    targets = sorted(p.parent.name for p in TARGETS.glob("*/target.json"))

    with st.container(border=True):
        eyebrow("Analyse a violation")
        c = st.columns([1.3, 1, 2, 1.1])
        tgt = c[0].selectbox("Target", targets, key="fb_target")
        spec = json.loads((TARGETS / tgt / "target.json").read_text(encoding="utf-8"))
        rep = st.session_state.get("codecheck")
        found = sorted(rep.by_requirement()) if rep and rep.target == spec["name"] else []
        all_ids = sorted({r.reqid for r in dataset.load_all() if r.project == spec["fret_project"]})
        reqid = c[1].selectbox("Requirement", found or all_ids,
                               help="Requirements with mismatches from the last Code check are listed first")
        up = c[2].file_uploader("Controller source to analyse (optional, e.g. a faulty version)",
                                type=["c"], key="fb_src")
        c[3].markdown("<div style='height:1.75rem'></div>", unsafe_allow_html=True)
        go = c[3].button("Analyse", type="primary", icon=":material/troubleshoot:", width="stretch")
        if go:
            from feedback import propose
            src = up.read().decode("utf-8-sig") if up else None
            with st.spinner("Minimising failing trace · localising · asking the local LLM · validating"):
                try:
                    p = propose.propose(TARGETS / tgt, reqid, src)
                except Exception as e:
                    st.error(str(e))
                    p = None
            if p:
                audit("proposal_created", id=p["id"], reqid=reqid, status=p["status"])
                if p["status"] == "no_violation":
                    st.info(f"{reqid} holds on all traces for this code. Nothing to fix.")
                else:
                    st.toast(f"Proposal {p['status'].replace('_', ' ')}")

    props = _load_proposals()
    if not props:
        st.markdown('<div class="vs-note">No proposals yet.</div>', unsafe_allow_html=True)
        return
    eyebrow("Proposals")
    labels = {p["id"]: f"{p['reqid']} · {p['status'].replace('_', ' ')} · "
                       f"{(p.get('decision') or {}).get('decision', 'pending')} · {p['created'].replace('T', ' ')}"
              for p in props if p.get("status") != "no_violation"}
    if not labels:
        return
    pid = st.selectbox("Proposal", list(labels), format_func=labels.get, label_visibility="collapsed")
    p = next(x for x in props if x["id"] == pid)

    c = st.columns(4)
    kpi(c[0], p["reqid"], "Violated requirement", p["fretish"][:60])
    kpi(c[1], f"{p['failing_traces']}/{p['total_traces']}", "Failing traces")
    kpi(c[2], str(len(p["regression_test"]["inputs"])), "Regression test steps", "minimised failing trace")
    method = (p.get("code_fix") or {}).get("method") or ("requirement" if p.get("requirement_fix") else "–")
    kpi(c[3], p["status"].replace("_", " "), "Result", f"by: {method}",
        "ok" if p["status"] == "code_fix_proposed" else ("warn" if p["status"] == "requirement_fix_proposed" else "bad"))

    left, right = st.columns([1, 1.25])
    with left:
        eyebrow("Where (ranked code lines)")
        loc = pd.DataFrame(p["localization"])[["line", "code", "score", "in_slice"]]
        st.dataframe(loc, hide_index=True, width="stretch",
                     column_config={"score": st.column_config.ProgressColumn(min_value=0, max_value=2,
                                                                             format="%.2f")})
        eyebrow("Regression test")
        st.dataframe(pd.DataFrame(p["regression_test"]["inputs"]).astype(int).T
                     .rename(columns=lambda i: f"t{i}"), width="stretch")
        st.caption("Fails on the current code. Must pass after the fix (checked by the tool).")
    with right:
        if p.get("code_fix"):
            eyebrow("Proposed code change")
            st.code(p["code_fix"]["diff"], language="diff")
        if p.get("requirement_fix"):
            eyebrow("Proposed requirement correction")
            st.caption("Code fixes for this requirement break other requirements → requirement conflict.")
            mono(f"current  : {p['fretish']}\nproposed : {p['requirement_fix']['fretish']}")
            st.caption(p["requirement_fix"].get("explanation", ""))
        if not p.get("code_fix") and not p.get("requirement_fix"):
            st.warning("No candidate passed validation. The engineer must fix this manually.")
        with st.expander(f"All attempts ({len(p['attempts'])})"):
            st.dataframe(pd.DataFrame([{"kind": a["kind"], "valid": a["ok"], "reason": a.get("reason", ""),
                                        "explanation": a.get("explanation", "")} for a in p["attempts"]]),
                         hide_index=True, width="stretch")

    eyebrow("Engineer decision")
    d = p.get("decision")
    if d:
        st.markdown(pill(d["decision"], "ok" if d["decision"] == "approved" else "bad")
                    + f' <span class="vs-note">{html.escape(d["time"])} · {html.escape(d.get("note", ""))}</span>',
                    unsafe_allow_html=True)
        return
    note = st.text_input("Note / reason", key=f"note_{pid}")
    b1, b2, _ = st.columns([1, 1, 3])
    can_approve = bool(p.get("code_fix") or p.get("requirement_fix"))
    if b1.button("Approve", type="primary", disabled=not can_approve, width="stretch",
                 help="Code fix: patches the target source (backup kept). Requirement fix: stored as accepted."):
        _decide(p, "approved", note)
        st.rerun()
    if b2.button("Reject", width="stretch"):
        _decide(p, "rejected", note)
        st.rerun()


def page_shield() -> None:
    header("Monitors & Shield", "FRET formulas → Ogma → Copilot C monitors. When a monitor fires, the Shield "
                                "blocks the unsafe output and applies the fallback.")
    targets = sorted(p.parent.name for p in TARGETS.glob("*/target.json"))
    tgt = st.selectbox("Target", targets, key="sh_target")
    spec = json.loads((TARGETS / tgt / "target.json").read_text(encoding="utf-8"))
    ogma_ok = Path(r"C:\cabal\bin\ogma.exe").exists()

    eyebrow("Fallback table (review before use)")
    from shield import build as sb
    try:
        reqs = sb.collect(spec)
        table = pd.DataFrame([{"requirement": r.reqid, "Copilot handler": sb.handler_name(r.reqid),
                               "fallback": "; ".join(a.describe() for a in r.fallback.actions) or "log only",
                               "priority": "high" if r.reqid in spec.get("shield_priority", []) else "normal",
                               "monitor formula (per step)": r.body} for r in reqs])
        st.dataframe(table, hide_index=True, width="stretch")
        st.caption("Fallbacks are derived from the FRETish response. High-priority fallbacks are applied last "
                   "and win when two fallbacks set the same output.")
    except Exception as e:
        st.error(str(e))

    c1, c2 = st.columns([1, 4])
    if c1.button("Build monitors + Shield", type="primary", icon=":material/build:", disabled=not ogma_ok,
                 width="stretch"):
        try:
            with st.spinner("Ogma → Copilot → C99 monitors → compile"):
                res = sb.build(TARGETS / tgt)
            st.session_state.shield_build = {"monitors": str(res["monitors"]), "exe": str(res["shielded"])}
            audit("shield_build", target=tgt)
        except Exception as e:
            st.error(str(e))
    if not ogma_ok:
        c2.markdown('<div class="vs-note" style="padding-top:.55rem">Ogma is not built yet '
                    '(tools/build_ogma.ps1).</div>', unsafe_allow_html=True)
    b = st.session_state.get("shield_build")
    if b:
        mon = Path(b["monitors"])
        with st.expander("Generated Copilot monitor (monitor.c, first lines)"):
            st.code("\n".join((mon / "monitor.c").read_text(encoding="utf-8").splitlines()[:60]), language="c")

    res_file = latest(f"shield_{spec['name']}_")
    if not res_file:
        st.markdown('<div class="vs-note">No Shield evaluation yet. Run: python -m shield.evaluate '
                    f'targets/{tgt}</div>', unsafe_allow_html=True)
        return
    r = json.loads(res_file.read_text(encoding="utf-8"))
    eyebrow(f"Evaluation · {res_file.name}")
    c = st.columns(4)
    kpi(c[0], pct(r["block_rate"]), "Violations blocked", f"{r['blocked']} of {r['raw_violations']}",
        tone_for(r["block_rate"], 0.95, 0.8))
    kpi(c[1], f"{r['monitor_agreement']:.2%}" if r["monitor_agreement"] is not None else "–",
        "Copilot vs independent checker", f"{r['monitor_steps_compared']:,} step checks")
    lat = r["latency_ns"] or {}
    kpi(c[2], f"{lat.get('mean', 0) / 1000:.2f} µs", "Mean monitor + Shield time / step",
        f"p99 {lat.get('p99', 0) / 1000:.2f} µs · max {lat.get('max', 0) / 1000:.1f} µs")
    kpi(c[3], str(r["versions"]), "Program versions", f"original + seeded faults · {r['traces']} traces each")
    rows = pd.DataFrame(r["rows"])
    rows["residual_requirements"] = rows["residual_requirements"].apply(lambda v: ", ".join(v))
    st.dataframe(rows, hide_index=True, width="stretch", height=380,
                 column_config={"blocked": st.column_config.ProgressColumn(
                     min_value=0, max_value=int(max(1, rows["raw_violations"].max())), format="%d")})


CHAT_SYSTEM = """You are the VeriShield assistant. You answer questions from engineers about the VeriShield
project, its requirements and its measured results. Answer in short, clear sentences.
Use ONLY the facts in the PROJECT CONTEXT below. If the answer is not in the context, say that you do not know.
Never invent numbers. When you give a number, say which result it comes from.

VeriShield is an offline requirements-to-runtime assurance loop for the flight software of all kinds of aircraft:
fixed-wing and rotary-wing, manned and unmanned (UAVs), civil and military. It is not limited to drones. It joins NASA FRET,
Copilot and Ogma with a local LLM (Qwen2.5-Coder-7B via Ollama), and runs natively on Windows.
Stages: (1) SRS -> FRETish with the local LLM, validated by NASA FRET; (2) NASA FRET formalises requirements into
past-time temporal logic; (3) requirement-code check: runs the C code on 221 input traces and evaluates each
formula at every step; (4) NASA Ogma generates Copilot C99 monitors; (5) Shield: when a monitor fires, the unsafe
output is blocked and a fallback value is applied in the same step, emergency requirements have priority;
(6) feedback loop: ranks the faulty code line, minimises a regression test, proposes a fix (LLM or template
repair) validated against all requirements, or a requirement correction only for a true conflict.
Nothing is applied without engineer approval.
Findings: LM-001 conflicts with LM-009 when start and emergency are pressed together; Ogma maps FRET's since (S)
to Copilot's since, which has a different meaning, and VeriShield patches it; 17 undetected faults show that the
requirements say only "when X do Y" and never "do Y only when X"."""


@st.cache_data(ttl=60)
def chat_context() -> str:
    parts = []
    def load(prefix):
        f = latest(prefix)
        return (json.loads(f.read_text(encoding="utf-8")), f.name) if f else (None, None)

    d, n = load("srs2fret_")
    if d:
        s = d["summary"]
        parts.append(f"SRS->FRETish ({n}): n={s['n']}, accepted by FRET {pct(s.get('fret_valid_rate'))}, "
                     f"same formula {pct(s.get('formula_match_rate'))}, exact text {pct(s.get('exact_rate'))}, "
                     f"mean {s.get('mean_seconds', 0):.1f}s per requirement. Per project: "
                     + "; ".join(f"{p}: n={v['n']}, valid {pct(v['valid_rate'])}, formula "
                                 f"{pct(v.get('formula_match_rate'))}" for p, v in s["per_project"].items()))
    d, n = load("reqcode_")
    if d:
        bad = sorted({m["reqid"] for m in d["mismatches"]})
        parts.append(f"Requirement-code check ({n}): target {d['target']}, {d['requirements']} requirements, "
                     f"{d['traces']} traces, {d['steps']} steps, requirements with mismatch: {bad or 'none'}.")
    d, n = load("mutation_")
    if d:
        parts.append(f"Fault seeding ({n}): {d['mutants']} mutants, killed {d['killed']}, survived {d['survived']}, "
                     f"equivalent {d['equivalent']}, invalid {d['invalid']}, detection rate {pct(d['detection_rate'])}.")
    d, n = load("shield_")
    if d:
        lat = d.get("latency_ns") or {}
        parts.append(f"Shield ({n}): {d['versions']} program versions x {d['traces']} traces, block rate "
                     f"{pct(d['block_rate'])} ({d['blocked']}/{d['raw_violations']}), all unblocked violations are "
                     f"the LM-001 conflict; monitor agreement {d['monitor_agreement']:.2%}; latency mean "
                     f"{lat.get('mean', 0):.0f} ns, p99 {lat.get('p99', 0)} ns.")
    d, n = load("localize_")
    if d and "exact_line_excluding_deletions" in d:
        a, b = d["exact_line"], d["exact_line_excluding_deletions"]
        parts.append(f"Fault localisation ({n}): all faults top-1 {pct(a['top1'])}, top-3 {pct(a['top3'])}; "
                     f"excluding deleted statements top-1 {pct(b['top1'])}, top-3 {pct(b['top3'])}.")
    d, n = load("fix_")
    if d:
        parts.append(f"Fix proposals ({n}): n={d['n']} killed mutants, valid code fix {pct(d['valid_code_fix_rate'])} "
                     f"(LLM {d['by_llm']}, template {d['by_template']}), requirement fix {d['requirement_fix']}, "
                     f"no valid fix {d['no_valid_fix']}, regression test {d['mean_regression_steps']:.1f} steps on average.")
    reqs = [r for r in dataset.load_all() if r.project == "Liquid_mixer"]
    parts.append("Liquid Mixer requirements (FRETish): "
                 + " | ".join(f"{r.reqid}: {r.fulltext}" for r in sorted(reqs, key=lambda r: r.reqid)))
    acc = load_accepted()
    if acc:
        parts.append("Engineer-accepted requirements: " + " | ".join(f"{a['id']}: {a['fretish']}" for a in acc[-15:]))
    return "\n".join(parts)


def page_chat() -> None:
    header("Assistant", "Ask questions about VeriShield, its requirements and its results. Runs on the local "
                        "LLM; no data leaves this PC.")
    if "chat" not in st.session_state:
        st.session_state.chat = []

    c1, c2 = st.columns([4, 1])
    c1.caption(f"Model {converter.DEFAULT_MODEL} · answers use only the project context and the latest results. "
               "The assistant can be wrong: check important answers against the Evaluation page.")
    if c2.button("Clear chat", icon=":material/delete:", width="stretch"):
        st.session_state.chat = []
        st.rerun()

    if not st.session_state.chat:
        eyebrow("Try asking")
        examples = ["What problem does VeriShield solve?",
                    "Why does LM-001 fail?",
                    "What is the Shield block rate and why is it not 100%?",
                    "What was wrong with the since operator?"]
        cols = st.columns(len(examples))
        for col, q in zip(cols, examples):
            if col.button(q, width="stretch"):
                st.session_state.pending_q = q
                st.rerun()

    for m in st.session_state.chat:
        with st.chat_message(m["role"]):
            st.markdown(m["content"])

    question = st.chat_input("Ask about requirements, results, the Shield, the feedback loop ...")
    question = question or st.session_state.pop("pending_q", None)
    if not question:
        return
    st.session_state.chat.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.markdown(question)

    messages = [{"role": "system", "content": CHAT_SYSTEM + "\n\nPROJECT CONTEXT:\n" + chat_context()}]
    messages += st.session_state.chat[-10:]
    with st.chat_message("assistant"):
        try:
            import ollama

            def stream():
                for chunk in ollama.chat(model=converter.DEFAULT_MODEL, messages=messages, stream=True,
                                         options={"temperature": 0.2, "num_ctx": 8192}):
                    yield chunk["message"]["content"]

            answer = st.write_stream(stream())
        except Exception as e:
            answer = f"The local LLM is not reachable. Start the Ollama app and try again. ({e.__class__.__name__})"
            st.error(answer)
    st.session_state.chat.append({"role": "assistant", "content": answer})
    audit("chat", question=question[:200])


def page_planned(title: str, subtitle: str, items: list[str]) -> None:
    header(title, subtitle)
    st.markdown('<div class="vs-card">' + "".join(
        f'<div class="vs-row"><span class="k">{html.escape(i)}</span>{pill("planned")}</div>' for i in items)
        + "</div>", unsafe_allow_html=True)


def page_audit() -> None:
    header("Audit log", "Every conversion, decision and check, with time.")
    rows = read_audit()
    if not rows:
        st.markdown('<div class="vs-note">No entries yet.</div>', unsafe_allow_html=True)
        return
    df = pd.DataFrame(rows[::-1])
    actions = sorted(df["action"].unique())
    pick = st.multiselect("Actions", actions, default=actions)
    st.dataframe(df[df["action"].isin(pick)], hide_index=True, width="stretch", height=520)


# ================================================================ navigation

with st.sidebar:
    st.markdown(f'<div style="font-weight:650;font-size:1.05rem;color:{INK}">VeriShield</div>'
                f'<div class="vs-note">Offline · air-gapped · all aircraft types</div>', unsafe_allow_html=True)

pages = {
    "Workflow": [
        st.Page(page_overview, title="Overview", icon=":material/dashboard:", default=True),
        st.Page(page_requirements, title="Requirements", icon=":material/description:", url_path="requirements"),
        st.Page(page_codecheck, title="Code check", icon=":material/rule:", url_path="codecheck"),
        st.Page(page_shield, title="Monitors & Shield", icon=":material/security:", url_path="shield"),
        st.Page(page_feedback, title="Feedback", icon=":material/sync:", url_path="feedback"),
        st.Page(page_chat, title="Assistant", icon=":material/chat:", url_path="assistant"),
    ],
    "Records": [
        st.Page(page_evaluation, title="Evaluation", icon=":material/analytics:", url_path="evaluation"),
        st.Page(page_audit, title="Audit log", icon=":material/receipt_long:", url_path="audit"),
    ],
}
st.navigation(pages).run()
