from __future__ import annotations

import copy
import re
import shutil
import threading
import unicodedata
from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Callable, Iterable

from .discovery import iter_json_files
from .models import JsonFile
from .json_io import save_json
from .text_index import corpus_signature, get_cached_json, load_json_clone, text_index_generation


@dataclass(slots=True)
class TranslafixSourceConflict:
    source_text: str
    first_translation: str
    other_translation: str
    file: Path
    line: int


@dataclass(slots=True)
class TranslafixFileResult:
    file: Path
    matched: int = 0
    changed: int = 0
    unchanged: int = 0
    error: str = ""
    backup_path: Path | None = None

    @property
    def ok(self) -> bool:
        return not self.error


@dataclass(slots=True)
class TranslationSuggestion:
    score: float
    source: str
    translation: str
    speaker: str
    file: Path
    row: int
    uid: str
    key: str


@dataclass(slots=True)
class ReferenceTranslationConflictEntry:
    """One reference entry whose source_text has multiple different translations."""

    key: str
    source: str
    translation: str
    speaker: str
    file: Path
    row: int
    uid: str
    line: int
    entry_key: str
    variants: int = 0


@dataclass(slots=True)
class _SuggestionCandidate:
    key: str
    source: str
    translation: str
    speaker: str
    file: Path
    row: int
    uid: str
    token_count: int


@dataclass(slots=True)
class TranslafixResult:
    source_files: int = 0
    target_files: int = 0
    source_entries: int = 0
    usable_translations: int = 0
    empty_source_entries: int = 0
    duplicate_same: int = 0
    conflicts: list[TranslafixSourceConflict] = field(default_factory=list)
    files: list[TranslafixFileResult] = field(default_factory=list)
    source_paths: list[Path] = field(default_factory=list)
    skipped_source_targets: int = 0

    @property
    def ambiguous_source_texts(self) -> int:
        return len({c.source_text for c in self.conflicts})

    @property
    def total_matched(self) -> int:
        return sum(item.matched for item in self.files)

    @property
    def total_changed(self) -> int:
        return sum(item.changed for item in self.files)

    @property
    def total_unchanged(self) -> int:
        return sum(item.unchanged for item in self.files)

    @property
    def total_errors(self) -> int:
        return sum(1 for item in self.files if item.error)


CLT_MATCH_RE = re.compile(r"<\s*clt(?:\s*=\s*\w+)?\s*>", re.IGNORECASE)


WORD_RE = re.compile(r"\w+", re.UNICODE)

# Aggregate caches sit on top of the shared per-file text index. Unchanged
# corpora reopen instantly; when one file changes, only that file is reparsed.
_AGGREGATE_CACHE_LOCK = threading.RLock()
_AGGREGATE_CACHE_MAX = 8
_SUGGESTION_CORPUS_CACHE: OrderedDict[tuple[object, ...], tuple["TranslationSuggestionIndex", TranslafixResult]] = OrderedDict()
_TRANSLATION_MAP_CACHE: OrderedDict[tuple[object, ...], tuple[dict[str, str], TranslafixResult]] = OrderedDict()
_DUPLICATE_SCAN_CACHE: OrderedDict[tuple[object, ...], tuple[list[ReferenceTranslationConflictEntry], TranslafixResult]] = OrderedDict()


def _bounded_cache_put(cache: OrderedDict, key: tuple[object, ...], value: object) -> None:
    with _AGGREGATE_CACHE_LOCK:
        cache[key] = value
        cache.move_to_end(key)
        while len(cache) > _AGGREGATE_CACHE_MAX:
            cache.popitem(last=False)


def clear_translafixer_caches() -> None:
    """Clear aggregate suggestion/diff caches; shared parsed files stay reusable."""
    with _AGGREGATE_CACHE_LOCK:
        _SUGGESTION_CORPUS_CACHE.clear()
        _TRANSLATION_MAP_CACHE.clear()
        _DUPLICATE_SCAN_CACHE.clear()


def _corpus_cache_key(paths: Iterable[Path], *extra: object) -> tuple[object, ...]:
    path_list = list(paths)
    return (text_index_generation(), corpus_signature(path_list), *extra)


def _canonical_clt_tag(match: re.Match[str]) -> str:
    """Return a stable visible CLT tag for duplicate-review grouping."""
    raw = match.group(0)
    code_match = re.search(r"=\s*(\w+)", raw)
    return f"<CLT={code_match.group(1)}>" if code_match else "<CLT>"


def suggestion_match_key(text: str) -> str:
    """Return exact parsed source text used to calculate suggestion percentage.

    Suggestion similarity is intentionally raw after JSON parsing: CLT tags, real
    line breaks, whitespace, punctuation, and case all affect the percentage.
    No visible-text cleanup or whitespace normalization is performed here.
    """
    return text or ""


def preserve_suggestion_clt_tags(source: str, translation: str) -> str:
    """Keep CLT control tags when applying a fuzzy suggestion.

    Suggestion scoring is raw, so CLT tags and line breaks affect the percentage.
    A weaker fuzzy match can still provide plain translated text for a tagged
    target entry. In that case, copy the target source's CLT wrapper onto it instead
    of replacing the entry with untagged text. Existing tags in the suggested
    translation are never removed or rewritten.
    """
    source = _norm(source)
    translation = _norm(translation)
    source_matches = list(CLT_MATCH_RE.finditer(source))
    if not source_matches or CLT_MATCH_RE.search(translation):
        return translation

    # Mask tags to find the visible source-text boundaries while retaining the
    # source's exact tag spelling and surrounding line breaks. Most game lines
    # use a leading <CLT N> and a trailing newline + <CLT>.
    masked = list(source)
    for match in source_matches:
        masked[match.start():match.end()] = " " * (match.end() - match.start())
    visible_positions = [index for index, char in enumerate(masked) if not char.isspace()]

    if visible_positions:
        first_visible = visible_positions[0]
        last_visible = visible_positions[-1]
        prefix = source[:first_visible]
        suffix = source[last_visible + 1:]
        boundary_tag_count = len(CLT_MATCH_RE.findall(prefix)) + len(CLT_MATCH_RE.findall(suffix))
        if boundary_tag_count == len(source_matches):
            return f"{prefix}{translation}{suffix}"

    # Rare fallback for internal CLT switches: retain every control tag rather
    # than silently dropping it. Numbered/special tags lead the text and plain
    # <CLT> terminators follow it, preserving their original spelling/order.
    opening_tags: list[str] = []
    closing_tags: list[str] = []
    for match in source_matches:
        tag = match.group(0)
        if re.fullmatch(r"<\s*clt(?:\s*=\s*cltNORMAL)?\s*>", tag, re.IGNORECASE):
            closing_tags.append(tag)
        else:
            opening_tags.append(tag)
    return f"{''.join(opening_tags)}{translation}{''.join(closing_tags)}"


def _suggestion_tokens(key: str) -> set[str]:
    """Return case-insensitive retrieval tokens without changing final scoring.

    Tokens only choose which candidates reach SequenceMatcher. The percentage is
    still calculated from each candidate's exact raw key.
    """
    tokens = {token.casefold() for token in WORD_RE.findall(key) if len(token) >= 2}
    if tokens:
        return tokens
    # Fallback for very short strings like "OK" or punctuation-heavy game UI text.
    compact = re.sub(r"\s+", "", key).casefold()
    return {compact} if compact else set()


class TranslationSuggestionIndex:
    """Fast local fuzzy index built from Translafixer source .json files.

    A full SequenceMatcher pass over every translated line can lag on big folders.
    This index first narrows candidates by shared word tokens and approximate length,
    then runs SequenceMatcher only over the smaller candidate set.
    """

    def __init__(self, candidates: Iterable[_SuggestionCandidate] = ()):  # noqa: B008
        self.candidates: list[_SuggestionCandidate] = []
        self.by_token: dict[str, list[int]] = defaultdict(list)
        self.by_first_char: dict[str, list[int]] = defaultdict(list)
        self.by_key: dict[str, list[int]] = defaultdict(list)
        self._dedupe: set[tuple[str, str]] = set()
        for candidate in candidates:
            self.add(candidate)

    def add(self, candidate: _SuggestionCandidate) -> None:
        if not candidate.key or not candidate.translation.strip():
            return
        dedupe = (candidate.key, candidate.translation)
        if dedupe in self._dedupe:
            return
        self._dedupe.add(dedupe)
        idx = len(self.candidates)
        self.candidates.append(candidate)
        self.by_key[candidate.key].append(idx)
        tokens = _suggestion_tokens(candidate.key)
        for token in tokens:
            self.by_token[token].append(idx)
        if candidate.key:
            self.by_first_char[candidate.key[:1].casefold()].append(idx)

    def add_json_file(self, json_file: JsonFile, path: str | Path | None = None) -> int:
        """Add translated entries from an already loaded JSON file.

        The GUI uses this to layer the current in-memory JSON over the disk-backed
        suggestion index, so unsaved edits and freshly saved translations can be
        suggested immediately without reparsing the whole Working-folder set.
        Returns the number of new candidates added after de-duplication.
        """

        source_path = Path(path) if path is not None else (json_file.path or Path("<current-JSON>"))
        before = len(self.candidates)
        for row, entry in enumerate(json_file.entries):
            source = _norm(entry.source_text)
            translation = _norm(entry.translated_text)
            if not source.strip() or not translation.strip():
                continue
            key = suggestion_match_key(source)
            if not key:
                continue
            self.add(
                _SuggestionCandidate(
                    key=key,
                    source=entry.source_text,
                    translation=entry.translated_text,
                    speaker=entry.speaker,
                    file=source_path,
                    row=row,
                    uid=entry.uid,
                    token_count=len(_suggestion_tokens(key)),
                )
            )
        return len(self.candidates) - before

    @classmethod
    def from_translafixer_sources(
        cls,
        sources: str | Path | Iterable[str | Path],
        *,
        exclude_files: Iterable[str | Path] = (),
        log: Callable[[str], None] | None = None,
    ) -> tuple["TranslationSuggestionIndex", TranslafixResult]:
        source_paths = list(_iter_source_json_files(sources))
        excluded = {_resolve(Path(path)) for path in exclude_files}
        excluded_key = tuple(sorted(str(path) for path in excluded))
        cache_key = _corpus_cache_key(source_paths, "suggestions", excluded_key)
        with _AGGREGATE_CACHE_LOCK:
            cached = _SUGGESTION_CORPUS_CACHE.get(cache_key)
            if cached is not None:
                _SUGGESTION_CORPUS_CACHE.move_to_end(cache_key)
                return cached[0], copy.deepcopy(cached[1])

        result = TranslafixResult()
        index = cls()
        for json_path in source_paths:
            result.source_files += 1
            result.source_paths.append(json_path)
            if _resolve(json_path) in excluded:
                result.skipped_source_targets += 1
                continue
            try:
                json_file = get_cached_json(json_path)
            except Exception as exc:
                if log is not None:
                    log(f"ERROR reading suggestion source {json_path}: {exc}")
                continue
            for row, entry in enumerate(json_file.entries):
                result.source_entries += 1
                source = _norm(entry.source_text)
                translation = _norm(entry.translated_text)
                if not source.strip():
                    continue
                if not translation.strip():
                    result.empty_source_entries += 1
                    continue
                key = suggestion_match_key(source)
                if not key:
                    continue
                tokens = _suggestion_tokens(key)
                index.add(
                    _SuggestionCandidate(
                        key=key,
                        source=entry.source_text,
                        translation=entry.translated_text,
                        speaker=entry.speaker,
                        file=json_path,
                        row=row,
                        uid=entry.uid,
                        token_count=len(tokens),
                    )
                )
        result.usable_translations = len(index.candidates)
        _bounded_cache_put(_SUGGESTION_CORPUS_CACHE, cache_key, (index, copy.deepcopy(result)))
        return index, result

    def _prefilter_indexes(self, target_key: str, *, max_candidates: int) -> list[int]:
        tokens = _suggestion_tokens(target_key)
        if not tokens:
            return []
        max_candidates = max(1, max_candidates)
        counts: dict[int, int] = defaultdict(int)

        # Exact source_text matches are always worth scoring first. They are usually the
        # best suggestion and this avoids losing them in very large folders full of
        # common words.
        exact_indexes = self.by_key.get(target_key, [])
        exact_set = set(exact_indexes)

        # Large source folders can contain very common words such as "the", "you",
        # or speaker names. Counting the rarest shared tokens first keeps the
        # candidate pool small without the old early-stop behavior that could miss
        # a better match later in the list.
        ordered_tokens = sorted(tokens, key=lambda token: len(self.by_token.get(token, ())))
        useful_tokens = [token for token in ordered_tokens if self.by_token.get(token)]
        if len(useful_tokens) > 8:
            useful_tokens = useful_tokens[:8]

        for token in useful_tokens:
            for idx in self.by_token.get(token, []):
                counts[idx] += 1

        # If there is no shared token, still try tiny UI strings by first char.
        if not counts and len(target_key) <= 16:
            return self.by_first_char.get(target_key[:1].casefold(), [])[:max_candidates]

        target_len = len(target_key)
        min_len = max(1, int(target_len * 0.45))
        max_len = max(min_len, int(target_len * 1.90) + 8)
        target_token_count = len(tokens)
        ranked: list[tuple[float, int]] = []
        for idx, shared in counts.items():
            candidate = self.candidates[idx]
            candidate_len = len(candidate.key)
            if candidate_len < min_len or candidate_len > max_len:
                continue
            overlap = shared / max(1, min(target_token_count, candidate.token_count))
            len_ratio = min(target_len, candidate_len) / max(target_len, candidate_len)
            # Cheap approximate rank. Real score is SequenceMatcher below.
            exact_bonus = 1.0 if idx in exact_set else 0.0
            ranked.append((exact_bonus + overlap * 0.75 + len_ratio * 0.25, idx))
        ranked.sort(reverse=True)

        picked: list[int] = []
        seen: set[int] = set()
        for idx in exact_indexes:
            if idx not in seen:
                picked.append(idx)
                seen.add(idx)
        for _approx, idx in ranked:
            if idx in seen:
                continue
            picked.append(idx)
            seen.add(idx)
            if len(picked) >= max_candidates:
                break
        return picked[:max_candidates]

    def suggest(
        self,
        source: str,
        *,
        min_score: float = 0.70,
        limit: int = 5,
        max_candidates: int = 800,
        excellent_score: float = 0.95,
        excellent_limit: int = 3,
        distinct_limit: int = 5,
    ) -> list[TranslationSuggestion]:
        target_key = suggestion_match_key(source)
        if not target_key:
            return []
        # The UI default is still 70%, but callers may search below 70% for hard
        # cases. We score the whole prefiltered pool instead of stopping after a
        # small number of >70% hits, so late better matches are not missed.
        min_score = max(0.0, min(1.0, min_score))
        excellent_score = max(min_score, min(1.0, excellent_score))
        ranked: list[tuple[float, _SuggestionCandidate]] = []
        seen_translations: set[str] = set()

        for idx in self._prefilter_indexes(target_key, max_candidates=max_candidates):
            candidate = self.candidates[idx]
            # Show the same translated suggestion only once, even if many source lines/files have it.
            translation_key = re.sub(r"\s+", " ", _norm(candidate.translation)).strip().casefold()
            if not translation_key or translation_key in seen_translations:
                continue

            matcher = SequenceMatcher(None, target_key, candidate.key)
            if matcher.quick_ratio() < min_score:
                continue
            score = matcher.ratio()
            if score < min_score:
                continue

            seen_translations.add(translation_key)
            ranked.append((score, candidate))

        ranked.sort(key=lambda item: item[0], reverse=True)
        return [
            TranslationSuggestion(
                score=score,
                source=candidate.source,
                translation=preserve_suggestion_clt_tags(source, candidate.translation),
                speaker=candidate.speaker,
                file=candidate.file,
                row=candidate.row,
                uid=candidate.uid,
                key=candidate.key,
            )
            for score, candidate in ranked[:limit]
        ]




def _norm(text: str) -> str:
    return unicodedata.normalize("NFC", text or "")


def source_text_match_key(text: str) -> str:
    """Return the Translafixer comparison key for original text.

    CLT tags are layout/control markers, not real English text. Matching ignores
    them and collapses whitespace so these two originals match:
    ``<CLT 4>Hello\n<CLT>`` and ``Hello``.
    """
    stripped = CLT_MATCH_RE.sub(" ", _norm(text))
    return re.sub(r"\s+", " ", stripped).strip()


def reference_duplicate_source_text_key(text: str) -> str:
    """Return the exact raw source text used by the duplicate views.

    No whitespace, line-break, Unicode, or CLT normalization is applied. This
    makes source grouping byte-for-text exact after JSON parsing: a line break, a
    space, or any CLT spelling/layout difference creates a different group.
    """
    return text or ""


def _resolve(path: Path) -> Path:
    return path.expanduser().resolve(strict=False)


def iter_source_json_files(sources: str | Path | Iterable[str | Path]) -> Iterable[Path]:
    """Yield unique source .json files from files and/or folders.

    Explicit .json files are accepted even when named ``- Copy.json`` because choosing
    a file is intentional. Folders are expanded recursively with normal scanner
    safety rules and ``Copy.json`` files skipped.
    """
    if isinstance(sources, (str, Path)):
        source_items: Iterable[str | Path] = [sources]
    else:
        source_items = sources

    seen: set[Path] = set()
    for item in source_items:
        p = Path(item).expanduser()
        candidates: Iterable[Path]
        if p.is_dir():
            candidates = iter_json_files(p, include_copy=False)
        elif p.is_file() and p.suffix.lower() == ".json":
            candidates = [p]
        else:
            continue

        for candidate in candidates:
            resolved = _resolve(candidate)
            if resolved in seen:
                continue
            seen.add(resolved)
            yield Path(candidate)


def collect_source_json_files(sources: str | Path | Iterable[str | Path]) -> list[Path]:
    """Return source .json files from selected files/folders as a concrete list."""
    return list(iter_source_json_files(sources))


def _iter_source_json_files(sources: str | Path | Iterable[str | Path]) -> Iterable[Path]:
    # Backward-compatible internal alias.
    yield from iter_source_json_files(sources)


def build_translation_map(
    source_files: str | Path | Iterable[str | Path],
    *,
    include_empty: bool = False,
) -> tuple[dict[str, str], TranslafixResult]:
    """Build source_text -> translated_text from selected correct translation files.

    Matching intentionally uses the original text (source_text), not file name or context.
    Empty source translated_text values are always ignored so Translafixer cannot blank out
    target translations. ``include_empty`` is accepted only for compatibility and
    is intentionally ignored. If the same source_text has different non-empty
    translations in the source files, that source_text is marked ambiguous and removed
    from the usable map so the fixer does not write a wrong translation into
    another context.
    """
    source_paths = list(_iter_source_json_files(source_files))
    cache_key = _corpus_cache_key(source_paths, "translation-map")
    with _AGGREGATE_CACHE_LOCK:
        cached = _TRANSLATION_MAP_CACHE.get(cache_key)
        if cached is not None:
            _TRANSLATION_MAP_CACHE.move_to_end(cache_key)
            return dict(cached[0]), copy.deepcopy(cached[1])

    result = TranslafixResult()
    translations: dict[str, str] = {}
    ambiguous: set[str] = set()

    for json_path in source_paths:
        result.source_files += 1
        result.source_paths.append(json_path)
        json_file = get_cached_json(json_path)
        for entry in json_file.entries:
            result.source_entries += 1
            source_text = source_text_match_key(entry.source_text)
            translated_text = _norm(entry.translated_text)
            if not source_text:
                continue
            if not translated_text.strip():
                result.empty_source_entries += 1
                continue
            if source_text in ambiguous:
                continue
            existing = translations.get(source_text)
            if existing is None:
                translations[source_text] = translated_text
                continue
            if existing == translated_text:
                result.duplicate_same += 1
                continue
            ambiguous.add(source_text)
            translations.pop(source_text, None)
            result.conflicts.append(
                TranslafixSourceConflict(
                    source_text=source_text,
                    first_translation=existing,
                    other_translation=translated_text,
                    file=json_path,
                    line=entry.line,
                )
            )

    result.usable_translations = len(translations)
    _bounded_cache_put(
        _TRANSLATION_MAP_CACHE,
        cache_key,
        (dict(translations), copy.deepcopy(result)),
    )
    return translations, result


def _find_reference_duplicate_source_entries(
    reference_files: str | Path | Iterable[str | Path],
    *,
    include_empty: bool = True,
    only_conflicts: bool = True,
) -> tuple[list[ReferenceTranslationConflictEntry], TranslafixResult]:
    """Return repeated reference-source entries.

    When ``only_conflicts`` is true, only duplicate source groups with different
    translations are returned. When false, every duplicate source group is
    returned, even when all translations are identical. Empty translated_text rows are
    included by default so missing translations can be fixed from nearby
    duplicates, but groups where every translation is empty are skipped.
    """
    source_paths = list(_iter_source_json_files(reference_files))
    cache_key = _corpus_cache_key(source_paths, "duplicates", include_empty, only_conflicts)
    with _AGGREGATE_CACHE_LOCK:
        cached = _DUPLICATE_SCAN_CACHE.get(cache_key)
        if cached is not None:
            _DUPLICATE_SCAN_CACHE.move_to_end(cache_key)
            return copy.deepcopy(cached[0]), copy.deepcopy(cached[1])

    result = TranslafixResult()
    grouped: dict[str, list[ReferenceTranslationConflictEntry]] = defaultdict(list)

    for json_path in source_paths:
        result.source_files += 1
        result.source_paths.append(json_path)
        json_file = get_cached_json(json_path)
        for row, entry in enumerate(json_file.entries):
            result.source_entries += 1
            key = reference_duplicate_source_text_key(entry.source_text)
            if not key:
                continue
            translation = entry.translated_text or ""
            if not translation.strip():
                result.empty_source_entries += 1
                if not include_empty:
                    continue
            grouped[key].append(
                ReferenceTranslationConflictEntry(
                    key=key,
                    source=entry.source_text,
                    translation=entry.translated_text,
                    speaker=entry.speaker,
                    file=json_path,
                    row=row,
                    uid=entry.uid,
                    line=entry.line,
                    entry_key=entry.entry_key or "",
                )
            )

    duplicate_entries: list[ReferenceTranslationConflictEntry] = []
    for key, entries in sorted(grouped.items(), key=lambda item: item[0].casefold()):
        if len(entries) <= 1:
            continue
        # Diff mode is deliberately raw: line breaks, spaces, Unicode form, and
        # CLT tags all participate in the comparison exactly as parsed.
        distinct_with_empty = {entry.translation for entry in entries}
        distinct_non_empty = {value for value in distinct_with_empty if value.strip()}
        if not distinct_non_empty:
            continue
        distinct = distinct_with_empty if include_empty else distinct_non_empty
        variants = len(distinct)
        has_conflict = variants > 1
        if not has_conflict:
            result.duplicate_same += len(entries) - 1
            if only_conflicts:
                continue
        entries = sorted(entries, key=lambda entry: (str(entry.file).casefold(), entry.row))
        for entry in entries:
            entry.variants = max(1, variants)
        duplicate_entries.extend(entries)
        if has_conflict:
            for entry in entries:
                result.conflicts.append(
                    TranslafixSourceConflict(
                        source_text=entry.key,
                        first_translation="",
                        other_translation=entry.translation,
                        file=entry.file,
                        line=entry.line,
                    )
                )

    result.usable_translations = len(duplicate_entries)
    _bounded_cache_put(
        _DUPLICATE_SCAN_CACHE,
        cache_key,
        (copy.deepcopy(duplicate_entries), copy.deepcopy(result)),
    )
    return duplicate_entries, result


def find_reference_translation_conflicts(
    reference_files: str | Path | Iterable[str | Path],
    *,
    include_empty: bool = True,
) -> tuple[list[ReferenceTranslationConflictEntry], TranslafixResult]:
    """Return reference entries where the same source_text has different translations.

    Grouping and translation comparison are raw. Line breaks, whitespace,
    Unicode form, and CLT tags are all significant. Empty translated_text values are
    included by default unless every entry in the duplicate group is empty.
    """
    return _find_reference_duplicate_source_entries(
        reference_files,
        include_empty=include_empty,
        only_conflicts=True,
    )


def find_reference_duplicate_sources(
    reference_files: str | Path | Iterable[str | Path],
    *,
    include_empty: bool = True,
) -> tuple[list[ReferenceTranslationConflictEntry], TranslafixResult]:
    """Return repeated reference sources, excluding all-empty groups."""
    return _find_reference_duplicate_source_entries(
        reference_files,
        include_empty=include_empty,
        only_conflicts=False,
    )


def apply_translafix(
    source_files: str | Path | Iterable[str | Path],
    target_folder: str | Path,
    *,
    dry_run: bool = True,
    create_backup: bool = True,
    include_empty: bool = False,
    log: Callable[[str], None] | None = None,
    stop_requested: Callable[[], bool] | None = None,
    progress: Callable[[int, int, Path], None] | None = None,
) -> TranslafixResult:
    """Rewrite target translated_text values when target source_text exists in source files.

    Selected source files supply known-good translations. Empty source translated_text values
    are always skipped, even if ``include_empty`` is passed by old callers, so the
    fixer never copies blank translations over real target text. The target folder
    is scanned recursively and every non-Copy .json file is updated by matching
    original source_text. If a selected source file also lives inside the target folder,
    it is skipped so the fixer never rewrites its own source material.
    """
    translations, result = build_translation_map(source_files)
    if log is not None:
        log(f"Source files: {result.source_files} | usable source_text translations: {result.usable_translations}")
        if result.conflicts:
            log(f"Ambiguous source source_text skipped: {result.ambiguous_source_texts}")

    source_resolved = {_resolve(path) for path in result.source_paths}
    target_paths = []
    for json_path in iter_json_files(target_folder):
        if _resolve(json_path) in source_resolved:
            result.skipped_source_targets += 1
            continue
        target_paths.append(json_path)
    result.target_files = len(target_paths)

    if log is not None and result.skipped_source_targets:
        log(f"Skipped selected source files inside target folder: {result.skipped_source_targets}")

    total_targets = len(target_paths)
    if progress is not None and target_paths:
        progress(0, total_targets, target_paths[0])

    for file_index, json_path in enumerate(target_paths, start=1):
        if stop_requested is not None and stop_requested():
            break

        file_result = TranslafixFileResult(file=json_path)
        result.files.append(file_result)
        try:
            json_file = load_json_clone(json_path)
            changed = False
            for entry in json_file.entries:
                if stop_requested is not None and stop_requested():
                    break
                source_text = source_text_match_key(entry.source_text)
                if source_text not in translations:
                    continue
                file_result.matched += 1
                replacement = translations[source_text]
                if _norm(entry.translated_text) == replacement:
                    file_result.unchanged += 1
                    continue
                entry.translated_text = replacement
                file_result.changed += 1
                changed = True

            if changed and not dry_run:
                if create_backup:
                    backup_path = json_path.with_name(json_path.name + ".translafixer.bak")
                    if not backup_path.exists():
                        shutil.copy2(json_path, backup_path)
                    file_result.backup_path = backup_path
                save_json(json_file, json_path)

            if log is not None and (file_result.changed or file_result.matched):
                action = "would change" if dry_run else "changed"
                log(f"{json_path}: matched={file_result.matched} | {action}={file_result.changed} | unchanged={file_result.unchanged}")
        except Exception as exc:
            file_result.error = str(exc)
            if log is not None:
                log(f"ERROR {json_path}: {exc}")
        finally:
            if progress is not None:
                progress(file_index, total_targets, json_path)

    return result
