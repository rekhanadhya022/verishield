"""Bridge to NASA FRET's own formaliser (fretcore/formalize.js, runs on Node.js)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

FRETCORE = Path(__file__).resolve().parents[1] / "fretcore" / "formalize.js"


class FretUnavailable(RuntimeError):
    pass


def _node() -> str:
    node = shutil.which("node")
    if not node:
        for cand in (r"C:\Program Files\nodejs\node.exe",):
            if Path(cand).exists():
                return cand
        raise FretUnavailable("node.exe not found")
    return node


def available() -> bool:
    try:
        _node()
    except FretUnavailable:
        return False
    return FRETCORE.exists() and (FRETCORE.parent / "node_modules").exists()


def formalize(texts: list[str]) -> list[dict]:
    """Formalise FRETish texts with FRET. One dict per text:
    {"ok": True, "pt": ..., "ft": ..., "ftInf": ..., "variables": [...]} or {"ok": False, "error": ...}
    """
    if not texts:
        return []
    proc = subprocess.run([_node(), str(FRETCORE)], input=json.dumps(texts),
                          capture_output=True, text=True, encoding="utf-8", timeout=300)
    if proc.returncode != 0:
        raise FretUnavailable(proc.stderr.strip()[-2000:])
    return json.loads(proc.stdout)


_WS = re.compile(r"\s+")


def normalise_formula(f: str) -> str:
    return _WS.sub(" ", f or "").strip()
