from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class ParseIssue:
    level: str
    message: str
    line: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {"level": self.level, "message": self.message, "line": self.line}


@dataclass(slots=True)
class JsonEntry:
    """One gettext JSON entry used by DR script files.

    The toolkit mainly targets the DR format:
      comments + entry_key + source_text + translated_text
    Header entries have entry_key=None and are stored separately on JsonFile.header.
    """

    index: int
    entry_key: str | None
    source_text: str
    translated_text: str
    comments: list[str] = field(default_factory=list)
    extracted_comments: list[str] = field(default_factory=list)
    line: int = 0
    raw_data: dict[str, Any] = field(default_factory=dict)

    @property
    def uid(self) -> str:
        """Stable batch key. Includes index to avoid duplicate entry_key collisions."""
        ctx = self.entry_key or ""
        return f"{self.index:05d}|{ctx}"

    @property
    def speaker(self) -> str:
        if not self.entry_key:
            return ""
        if "|" in self.entry_key:
            return self.entry_key.split("|", 1)[1].strip()
        return ""

    @property
    def is_translated(self) -> bool:
        return bool(self.translated_text.strip())

    @property
    def japanese_context(self) -> str:
        return "\n".join(self.extracted_comments)


@dataclass(slots=True)
class JsonFile:
    path: Path | None
    header: JsonEntry | None
    entries: list[JsonEntry]
    issues: list[ParseIssue] = field(default_factory=list)

    def by_uid(self) -> dict[str, JsonEntry]:
        return {entry.uid: entry for entry in self.entries}

    def by_entry_key(self) -> dict[str, JsonEntry]:
        result: dict[str, JsonEntry] = {}
        for entry in self.entries:
            if entry.entry_key is not None and entry.entry_key not in result:
                result[entry.entry_key] = entry
        return result

    def duplicate_contexts(self) -> dict[str, list[JsonEntry]]:
        seen: dict[str, list[JsonEntry]] = {}
        for entry in self.entries:
            if entry.entry_key is not None:
                seen.setdefault(entry.entry_key, []).append(entry)
        return {k: v for k, v in seen.items() if len(v) > 1}


@dataclass(slots=True)
class ReplacementRule:
    id: str
    find: str
    replace: str
    enabled: bool = True
    priority: int = 100
    speaker: str | None = None
    scope: str | None = None
    whole_word: bool = False
    case_sensitive: bool = True
    stop_after: bool = False
    notes: str = ""


@dataclass(slots=True)
class ReplacementChange:
    file: Path
    uid: str
    entry_key: str
    rule_id: str
    before: str
    after: str
    count: int


@dataclass(slots=True)
class ValidationIssue:
    level: str
    check: str
    detail: str
    file: Path | None = None
    entry_key: str | None = None
    line: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "level": self.level,
            "check": self.check,
            "detail": self.detail,
            "file": str(self.file) if self.file else "",
            "entry_key": self.entry_key or "",
            "line": self.line,
        }
