# VeriShield - Idea

**What it is:** VeriShield first checks that the aircraft's flight software matches its requirements. Then a guard sits on the aircraft during flight and blocks any dangerous command, with no internet needed. It applies to all kinds of aircraft: fixed-wing and rotary-wing, manned and unmanned (UAVs), civil and military. It is not limited to drones.

**How it learns:** After every flight, it reads the logs to find what went wrong, points to the exact buggy line of code, and suggests a fix plus a new test. An engineer approves the fix before the next flight.

**Use cases:** Military and civil aircraft, including UAVs, and any autonomous vehicle that must stay safe and work offline, such as in remote areas or when signals are jammed.

**Problem solved:** Today, software bugs are found late and fixed by hand. With VeriShield, mistakes are blocked live, and the aircraft's software gets safer after every flight.

## Project decisions

- No real aircraft: we test on NASA FRET's example requirements and a target controller written from them.
- Local LLM only (Ollama) - no cloud, works offline.
- Language: Python (orchestration, dashboard); C99 for target code, Copilot monitors and Shield.
- UI: Streamlit dashboard.
