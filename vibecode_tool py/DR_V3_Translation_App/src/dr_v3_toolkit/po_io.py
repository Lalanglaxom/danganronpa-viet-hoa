from __future__ import annotations

import json
import re
import shutil
import unicodedata
from pathlib import Path

from .models import POEntry, POFile, ParseIssue

_FIELD_RE = re.compile(r'^(msgctxt|msgid|msgstr)\s+(".*")\s*$')
_QUOTED_RE = re.compile(r'^"(.*)"\s*$')


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def po_unescape_quoted(quoted: str) -> str:
    """Decode one PO quoted string line, preserving unknown escapes.

    Only common gettext escapes are interpreted. Unknown escapes are kept as the
    escaped character with its backslash so a weird control code is not lost.
    """
    m = _QUOTED_RE.match(quoted.strip())
    if not m:
        raise ValueError(f"not a PO quoted string: {quoted!r}")
    s = m.group(1)
    out: list[str] = []
    i = 0
    while i < len(s):
        ch = s[i]
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        if i + 1 >= len(s):
            out.append("\\")
            i += 1
            continue
        nxt = s[i + 1]
        if nxt == "n":
            out.append("\n")
        elif nxt == "r":
            out.append("\r")
        elif nxt == "t":
            out.append("\t")
        elif nxt == '"':
            out.append('"')
        elif nxt == "\\":
            out.append("\\")
        else:
            out.append("\\" + nxt)
        i += 2
    return "".join(out)


def po_escape_text(text: str) -> str:
    return (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\t", "\\t")
        .replace("\r", "\\r")
    )


def encode_po_string(text: str) -> str:
    """Encode Python text as PO quoted string value after keyword."""
    if text == "":
        return '""'
    if "\n" not in text:
        return f'"{po_escape_text(text)}"'

    parts = ['""']
    chunks = text.split("\n")
    for i, chunk in enumerate(chunks):
        if i == len(chunks) - 1 and chunk == "":
            continue
        suffix = "\\n" if i < len(chunks) - 1 else ""
        parts.append(f'"{po_escape_text(chunk)}{suffix}"')
    return "\n".join(parts)


def format_field(keyword: str, text: str) -> str:
    encoded = encode_po_string(text)
    if "\n" not in encoded:
        return f"{keyword} {encoded}"
    first, *rest = encoded.split("\n")
    return "\n".join([f"{keyword} {first}", *rest])


def _parse_field(lines: list[str], i: int, keyword: str, issues: list[ParseIssue]) -> tuple[str, int]:
    if i >= len(lines):
        issues.append(ParseIssue("ERROR", f"expected {keyword}, found end of file", i + 1))
        return "", i

    line = lines[i]
    m = re.match(rf'^{re.escape(keyword)}\s+(".*")\s*$', line)
    if not m:
        issues.append(ParseIssue("ERROR", f"expected {keyword}, got {line!r}", i + 1))
        return "", i + 1

    values: list[str] = []
    try:
        values.append(po_unescape_quoted(m.group(1)))
    except Exception as exc:
        issues.append(ParseIssue("ERROR", f"bad quoted string for {keyword}: {exc}", i + 1))

    i += 1
    while i < len(lines):
        cont = lines[i]
        if cont.startswith('"'):
            try:
                values.append(po_unescape_quoted(cont))
            except Exception as exc:
                issues.append(ParseIssue("ERROR", f"bad continuation string: {exc}", i + 1))
            i += 1
            continue
        break

    return "".join(values), i


def _copy_path(path: Path) -> Path:
    return path.with_name(f"{path.stem} - Copy.json")


def _is_copy(path: Path) -> bool:
    name = path.name.lower()
    return "- copy" in name or "-copy" in name


def _source_texts(path: Path | None) -> list[str]:
    """English text from the matching Copy.json, by position. "Id" is ignored."""
    if path is None or _is_copy(path) or not _copy_path(path).is_file():
        return []
    try:
        records = json.loads(_copy_path(path).read_text(encoding="utf-8-sig"))
        return [str(r.get("Text") or "") for r in records]
    except (OSError, ValueError, AttributeError):
        return []


def parse_po_text(text: str, path: str | Path | None = None, normalize_unicode: bool = True) -> POFile:
    p = Path(path) if path else None
    try:
        records = json.loads(text.lstrip("\ufeff"))
        if not isinstance(records, list) or not all(isinstance(r, dict) for r in records):
            raise ValueError("expected an array of objects")
    except ValueError as exc:
        return POFile(path=p, header=None, entries=[], issues=[ParseIssue("ERROR", f"invalid V3 JSON: {exc}", 1)])

    def clean(value) -> str:
        value = "" if value is None else str(value)
        return unicodedata.normalize("NFC", value) if normalize_unicode else value

    sources = _source_texts(p)
    if len(sources) != len(records):
        sources = []
    entries: list[POEntry] = []
    for index, record in enumerate(records):
        current = clean(record.get("Text"))
        source = clean(sources[index]) if sources else current
        entries.append(POEntry(
            index=index,
            msgctxt=f"{index:04d} | {clean(record.get('Speaker'))}",
            msgid=source,
            msgstr="" if current == source else current,
            line=index + 1,
            raw_data=dict(record),
        ))
    return POFile(path=p, header=None, entries=entries, issues=[])


def load_po(path: str | Path, normalize_unicode: bool = True) -> POFile:
    p = Path(path)
    return parse_po_text(p.read_text(encoding="utf-8-sig"), p, normalize_unicode=normalize_unicode)


def dump_po(po_file: POFile) -> str:
    records = []
    for entry in po_file.entries:
        record = dict(entry.raw_data)
        record["Text"] = entry.msgstr or entry.msgid
        records.append(record)
    return json.dumps(records, ensure_ascii=False, indent=2) + "\n"


def save_po(po_file: POFile, path: str | Path | None = None) -> None:
    target = Path(path) if path else po_file.path
    if target is None:
        raise ValueError("save_po needs a path")
    if any(issue.level == "ERROR" for issue in po_file.issues) and not po_file.entries:
        raise ValueError(f"refusing to overwrite a file that failed to parse: {target}")
    # Keep the English source: make the Copy before the first overwrite.
    if target.is_file() and not _is_copy(target) and not _copy_path(target).exists():
        shutil.copy2(target, _copy_path(target))
    target.write_text(dump_po(po_file), encoding="utf-8")
    try:
        from .text_index import invalidate_text_index

        invalidate_text_index(target)
    except Exception:
        pass


def clone_untranslated_from_source(entry: POEntry) -> POEntry:
    return POEntry(
        index=entry.index,
        msgctxt=entry.msgctxt,
        msgid=entry.msgid,
        msgstr="",
        comments=list(entry.comments),
        extracted_comments=list(entry.extracted_comments),
        line=entry.line,
        raw_data=dict(entry.raw_data),
    )


def patch_msgstr_by_uid(po_file: POFile, translations: dict[str, str]) -> int:
    changed = 0
    by_uid = po_file.by_uid()
    for uid, translation in translations.items():
        entry = by_uid.get(uid)
        if entry is None:
            continue
        if entry.msgstr != translation:
            entry.msgstr = unicodedata.normalize("NFC", translation)
            changed += 1
    return changed


def patch_msgstr_by_msgctxt(po_file: POFile, translations: dict[str, str]) -> int:
    changed = 0
    by_ctx = po_file.by_msgctxt()
    for msgctxt, translation in translations.items():
        entry = by_ctx.get(msgctxt)
        if entry is None:
            continue
        if entry.msgstr != translation:
            entry.msgstr = unicodedata.normalize("NFC", translation)
            changed += 1
    return changed
