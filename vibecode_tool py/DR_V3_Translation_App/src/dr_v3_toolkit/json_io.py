from __future__ import annotations

import json
import re
import shutil
import unicodedata
from pathlib import Path

from .models import JsonEntry, JsonFile, ParseIssue

_FIELD_RE = re.compile(r'^(entry_key|source_text|translated_text)\s+(".*")\s*$')
_QUOTED_RE = re.compile(r'^"(.*)"\s*$')


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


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


def parse_json_text(text: str, path: str | Path | None = None, normalize_unicode: bool = True) -> JsonFile:
    p = Path(path) if path else None
    try:
        records = json.loads(text.lstrip("\ufeff"))
        if not isinstance(records, list) or not all(isinstance(r, dict) for r in records):
            raise ValueError("expected an array of objects")
    except ValueError as exc:
        return JsonFile(path=p, header=None, entries=[], issues=[ParseIssue("ERROR", f"invalid V3 JSON: {exc}", 1)])

    def clean(value) -> str:
        value = "" if value is None else str(value)
        return unicodedata.normalize("NFC", value) if normalize_unicode else value

    ids = [r.get("Id") for r in records]
    use_ids = all(isinstance(v, int) and not isinstance(v, bool) for v in ids) and len(set(ids)) == len(ids)

    sources = _source_texts(p)
    if len(sources) != len(records):
        sources = []
    entries: list[JsonEntry] = []
    for index, record in enumerate(records):
        current = clean(record.get("Text"))
        source = clean(sources[index]) if sources else current
        entries.append(JsonEntry(
            index=index,
            entry_key=f"{ids[index] if use_ids else index:04d} | {clean(record.get('Speaker'))}",
            source_text=source,
            translated_text="" if current == source else current,
            line=index + 1,
            raw_data=dict(record),
        ))
    return JsonFile(path=p, header=None, entries=entries, issues=[])


def load_json(path: str | Path, normalize_unicode: bool = True) -> JsonFile:
    p = Path(path)
    return parse_json_text(p.read_text(encoding="utf-8-sig"), p, normalize_unicode=normalize_unicode)


def dump_json(json_file: JsonFile) -> str:
    records = []
    for entry in json_file.entries:
        record = dict(entry.raw_data)
        # Safety net: never lose Id / Speaker, even for entries rebuilt without raw_data.
        key_id, _, key_speaker = (entry.entry_key or "").partition("|")
        if "Speaker" not in record and key_speaker.strip():
            record = {"Speaker": key_speaker.strip(), **record}
        if "Id" not in record and key_id.strip().isdigit():
            record = {"Id": int(key_id), **record}
        record["Text"] = entry.translated_text or entry.source_text
        records.append(record)
    return json.dumps(records, ensure_ascii=False, indent=2) + "\n"


def save_json(json_file: JsonFile, path: str | Path | None = None) -> None:
    target = Path(path) if path else json_file.path
    if target is None:
        raise ValueError("save_json needs a path")
    if any(issue.level == "ERROR" for issue in json_file.issues) and not json_file.entries:
        raise ValueError(f"refusing to overwrite a file that failed to parse: {target}")
    # Keep the English source: make the Copy before the first overwrite.
    if target.is_file() and not _is_copy(target) and not _copy_path(target).exists():
        shutil.copy2(target, _copy_path(target))
    target.write_text(dump_json(json_file), encoding="utf-8")
    try:
        from .text_index import invalidate_text_index

        invalidate_text_index(target)
    except Exception:
        pass


def clone_untranslated_from_source(entry: JsonEntry) -> JsonEntry:
    return JsonEntry(
        index=entry.index,
        entry_key=entry.entry_key,
        source_text=entry.source_text,
        translated_text="",
        comments=list(entry.comments),
        extracted_comments=list(entry.extracted_comments),
        line=entry.line,
        raw_data=dict(entry.raw_data),
    )


def patch_translated_text_by_uid(json_file: JsonFile, translations: dict[str, str]) -> int:
    changed = 0
    by_uid = json_file.by_uid()
    for uid, translation in translations.items():
        entry = by_uid.get(uid)
        if entry is None:
            continue
        if entry.translated_text != translation:
            entry.translated_text = unicodedata.normalize("NFC", translation)
            changed += 1
    return changed


def patch_translated_text_by_entry_key(json_file: JsonFile, translations: dict[str, str]) -> int:
    changed = 0
    by_ctx = json_file.by_entry_key()
    for entry_key, translation in translations.items():
        entry = by_ctx.get(entry_key)
        if entry is None:
            continue
        if entry.translated_text != translation:
            entry.translated_text = unicodedata.normalize("NFC", translation)
            changed += 1
    return changed
