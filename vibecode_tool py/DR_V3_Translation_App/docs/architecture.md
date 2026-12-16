# V3 architecture decision notes

This document is deliberately a decision checklist, not a preselected design. V3 uses a different game architecture, so first inspect representative original and translated game data before choosing implementation details.

## Questions to resolve

### Game data and formats
- Which platforms and game versions are in scope?
- Which archives, resource containers, script formats, and text encodings are involved?
- How are dialogue, UI strings, choices, character names, and metadata identified?
- Which markup, control codes, placeholders, line limits, or binary constraints must be preserved?

### Translation workflow
- What is the editable source of truth: extracted files, a database, or an interchange format?
- How are translations imported, exported, compared, backed up, and merged?
- What validation is required before rebuilding or deploying game data?

### Application architecture
- What are the platform, UI, offline, and distribution requirements?
- Should extraction/repacking be a separate adapter or process from editing?
- What data model and persistence layer fit the real V3 formats and workflow?
- Which boundaries make format-specific code independently testable?

## Proposed decision sequence

1. Collect a small representative corpus and document its structure and edge cases.
2. Define format adapters and a normalized translation record only where the formats justify one.
3. Write acceptance tests for round-trip preservation and validation before implementing write paths.
4. Select UI, storage, and packaging technologies from the confirmed requirements.
5. Record decisions and rejected alternatives here before adding runtime dependencies.

## Decisions

- **Current status:** No language, framework, storage engine, or UI architecture selected.
- **Isolation:** This project does not depend on the DR1 toolkit by default.
