"""Load requirement data from FRET's shipped case studies.

Each FRET case-study export holds requirements (with FRETish `fulltext` and,
for some projects, a plain-English `rationale`) and the project's variables.
Requirements that have both form the ground truth for SRS -> FRETish.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASE_STUDIES = ROOT / "tools" / "fret" / "caseStudies"


@dataclass
class Variable:
    name: str
    data_type: str = ""
    id_type: str = ""      # Input / Output / Internal / Mode
    description: str = ""


@dataclass
class FretRequirement:
    reqid: str
    project: str
    component: str
    fulltext: str                 # FRETish written by FRET's authors
    rationale: str = ""           # plain-English text (our "SRS" input)
    variables: list[Variable] = field(default_factory=list)

    @property
    def variable_names(self) -> set[str]:
        return {v.name for v in self.variables}


def _load_json(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _variables(data: dict) -> dict[tuple[str, str], list[Variable]]:
    """Variables per (project, component), de-duplicated by name.

    The key (project, "") holds all variables of the project.
    """
    buckets: dict[tuple[str, str], dict[str, Variable]] = {}
    for v in data.get("variables", []) or []:
        name = (v.get("variable_name") or "").strip()
        if not name:
            continue
        raw_type = v.get("dataType") or ""
        if isinstance(raw_type, list):
            raw_type = raw_type[0] if raw_type else ""
        dtype = str(raw_type).strip("{} ")
        var = Variable(name, dtype, v.get("idType", "") or "", v.get("description", "") or "")
        proj = v.get("project", "")
        for key in ((proj, v.get("component_name", "") or ""), (proj, "")):
            bucket = buckets.setdefault(key, {})
            if name not in bucket or (not bucket[name].data_type and dtype):
                bucket[name] = var
    return {k: list(b.values()) for k, b in buckets.items()}


def load_file(path: Path) -> list[FretRequirement]:
    data = _load_json(path)
    reqs = data["requirements"] if isinstance(data, dict) and "requirements" in data else data
    vars_by_project = _variables(data) if isinstance(data, dict) else {}
    out: list[FretRequirement] = []
    for r in reqs:
        text = (r.get("fulltext") or "").strip()
        if not text:
            continue
        project = r.get("project", "")
        sem = r.get("semantics") or {}
        component = sem.get("component_name", "") or ""
        variables = (vars_by_project.get((project, component))
                     or vars_by_project.get((project, ""), []))
        out.append(FretRequirement(
            reqid=r.get("reqid", ""),
            project=project,
            component=component,
            fulltext=text,
            rationale=(r.get("rationale") or "").strip(),
            variables=variables,
        ))
    return out


def all_case_study_files() -> list[Path]:
    return sorted(CASE_STUDIES.rglob("*.json"))


def load_all() -> list[FretRequirement]:
    out: list[FretRequirement] = []
    for p in all_case_study_files():
        out.extend(load_file(p))
    return out


def ground_truth_pairs() -> list[FretRequirement]:
    """Requirements that have both plain-English rationale and FRETish fulltext."""
    return [r for r in load_all() if r.rationale]
