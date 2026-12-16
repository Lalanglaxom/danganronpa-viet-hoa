# Danganronpa translation tools workspace

This workspace keeps the game-specific applications separate:

- [DR1_Translation_Toolkit](DR1_Translation_Toolkit/README.md) contains the existing Danganronpa 1 PO translation toolkit.
- [DR_V3_Translation_App](DR_V3_Translation_App/README.md) is a clean, architecture-neutral starting point for the Danganronpa V3 app.

The DR1 toolkit remains an independent Python project with its own `pyproject.toml`, dependencies, source tree, launchers, and tests. The V3 app is intentionally not coupled to DR1 code or data models; choose its architecture after documenting V3's file formats and workflows.

The existing workspace `.venv` and `.vscode` settings remain at this workspace level. The DR1 Windows GUI launcher supports either this workspace `.venv` or a future DR1-local `.venv`.
