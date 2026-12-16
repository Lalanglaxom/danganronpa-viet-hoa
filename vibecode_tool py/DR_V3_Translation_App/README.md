# Danganronpa V3 Translation App

This is the isolated project root for a future translation app designed around Danganronpa V3's own architecture.

## Separation boundary

- Do not import `dr_po_toolkit` or reuse DR1-specific parsing, formats, rules, or assumptions without confirming they apply to V3.
- Keep V3 dependencies, configuration, source code, tests, and packaging local to this project.
- Share only genuinely game-agnostic utilities, and make any such sharing an explicit design decision.

## Before choosing a stack

Document the V3 inputs and outputs, archive/resource formats, text identifiers and context, encoding constraints, markup/placeholders, translation workflow, validation needs, and packaging/deployment target. Use those findings to select the data model, adapters, UI, and persistence strategy in [the architecture notes](docs/architecture.md).

## Current status

Scaffold only; no framework or runtime architecture has been selected. `src/`, `tests/`, and `assets/` are reserved for V3-specific implementation as decisions are made.
