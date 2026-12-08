# VeriShield - Idea

**What it is:** VeriShield first checks that the drone's software matches its requirements. Then a guard sits on the drone during flight and blocks any dangerous command, with no internet needed.

**How it learns:** After every flight, it reads the logs to find what went wrong, points to the exact buggy line of code, and suggests a fix plus a new test. An engineer approves the fix before the next flight.

**Use cases:** Military and civil drones, UAVs, and any autonomous vehicle that must stay safe and work offline, such as in remote areas or when signals are jammed.

**Problem solved:** Today, software bugs are found late and fixed by hand. With VeriShield, mistakes are blocked live, and the drone's software gets safer after every flight.

## Project decisions

- No real drone: we use a simulator.
- Local LLM only (Ollama) - no cloud, works offline.
- Language: Python.
- UI: Streamlit dashboard.
