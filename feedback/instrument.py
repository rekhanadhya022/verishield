"""Line-coverage instrumentation for simple C targets.

Inserts VS_HIT(<line>) before every statement inside function bodies, so a run can
report which source lines executed in each trace. Used for spectrum-based fault
localisation (Ochiai). The original line numbers are kept in the probes.
"""

from __future__ import annotations

import re

PROBE_HEADER = """/* VeriShield coverage probes */
#include <stdio.h>
#define VS_MAX_LINES 4096
static unsigned char vs_hits[VS_MAX_LINES];
#define VS_HIT(n) (vs_hits[(n)] = 1)
void vs_cov_dump(void) {
    printf("#cov");
    for (int i = 0; i < VS_MAX_LINES; i++) if (vs_hits[i]) { printf(" %d", i); vs_hits[i] = 0; }
    printf("\\n");
}
"""

_STATEMENT_START = re.compile(r"^(\s*)(?!//|/\*|\*|#|\}|\{|else\b|case\b|default\b|return\b\s*;)(\S.*)$")


def instrument(src: str) -> str:
    """Return instrumented source. Only lines inside braces (function bodies) get probes."""
    out = [PROBE_HEADER]
    depth = 0
    in_comment = False
    for ln, line in enumerate(src.splitlines(), 1):
        stripped = line.strip()
        code = line
        if not in_comment and depth > 0 and stripped and not stripped.startswith(("/*", "//", "*")):
            m = _STATEMENT_START.match(line)
            # only statements that end a line with ';' or open a block with '{'
            if m and (stripped.endswith(";") or stripped.endswith("{")
                      or re.search(r";\s*/\*.*\*/\s*$", stripped)) \
                    and not re.match(r"(static|typedef|struct)\b", stripped):
                code = f"{m.group(1)}VS_HIT({ln}); {m.group(2)}"
        # track comment and brace depth (ignores braces in strings; fine for target style)
        no_comments = re.sub(r"/\*.*?\*/|//.*$", "", line)
        if "/*" in no_comments:
            in_comment = True
        if in_comment and "*/" in line:
            in_comment = False
        depth += no_comments.count("{") - no_comments.count("}")
        out.append(code)
    return "\n".join(out) + "\n"
