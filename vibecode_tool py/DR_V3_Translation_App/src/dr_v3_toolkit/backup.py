from __future__ import annotations

import filecmp
import os
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Mapping, Sequence

from .discovery import is_copy_json, iter_json_files

ProgressFn = Callable[[int, int, Path], None]


def index_json_files_by_name(
    path: str | Path,
    *,
    progress: ProgressFn | None = None,
) -> tuple[dict[str, tuple[Path, ...]], int]:
    """Build a reusable filename index for JSON files under *path*.

    Repack can sync several Working folders into the same DRAT EXTRACTED tree.
    Building this index once avoids walking that large target tree again for
    every selected Working folder.
    """
    root = Path(path)
    if not root.exists() or not root.is_dir():
        raise ValueError(f"folder does not exist or is not a folder: {root}")

    buckets: dict[str, list[Path]] = {}
    count = 0
    for json_path in iter_json_files(root):
        count += 1
        buckets.setdefault(json_path.name, []).append(json_path)
        if progress is not None and (count == 1 or count % 250 == 0):
            progress(count, 0, json_path)
    if progress is not None:
        completed = count or 1
        progress(completed, completed, root)
    return {name: tuple(paths) for name, paths in buckets.items()}, count


def _iter_files(path: Path):
    """Yield regular files recursively, without following directory symlinks."""
    for current, _dirnames, filenames in os.walk(path):
        for filename in filenames:
            file_path = Path(current) / filename
            if file_path.is_file() and not file_path.is_symlink():
                yield file_path


def make_backups(
    path: str | Path,
    overwrite: bool = False,
    *,
    progress: ProgressFn | None = None,
) -> int:
    count = 0
    json_files = list(iter_json_files(path))
    total = len(json_files)
    if progress is not None and json_files:
        progress(0, total, json_files[0])
    for index, json_path in enumerate(json_files, start=1):
        try:
            target = json_path.with_name(f"{json_path.stem} - Copy.json")
            if target.exists() and not overwrite:
                continue
            if target.exists():
                try:
                    if json_path.samefile(target):
                        continue
                except OSError:
                    pass
            shutil.copy2(json_path, target)
            count += 1
        finally:
            if progress is not None:
                progress(index, total, json_path)
    return count


@dataclass(slots=True)
class SyncByFilenameResult:
    copied: int = 0
    skipped_identical: int = 0
    skipped_self: int = 0
    source_files: int = 0
    target_files: int = 0
    duplicate_source_names: int = 0
    copied_files: list[tuple[Path, Path]] = field(default_factory=list)
    skipped_identical_files: list[tuple[Path, Path]] = field(default_factory=list)
    skipped_self_files: list[tuple[Path, Path]] = field(default_factory=list)
    duplicate_source_files: list[Path] = field(default_factory=list)
    source_without_target: list[Path] = field(default_factory=list)
    target_without_source: list[Path] = field(default_factory=list)


def _is_nested_or_same(a: Path, b: Path) -> bool:
    """Return True when either folder is inside the other."""
    try:
        ar = a.resolve(strict=False)
        br = b.resolve(strict=False)
    except OSError:
        ar = a.absolute()
        br = b.absolute()
    return ar == br or ar.is_relative_to(br) or br.is_relative_to(ar)


def _same_file_content(src: Path, target: Path) -> bool:
    try:
        if src.samefile(target):
            return True
    except OSError:
        pass

    try:
        s_stat = src.stat()
        t_stat = target.stat()
    except OSError:
        return False

    if s_stat.st_size != t_stat.st_size:
        return False

    # Timestamps can collide on fast writes or coarse filesystems. Compare the
    # bytes whenever sizes match so changed translations are never skipped.
    try:
        return filecmp.cmp(src, target, shallow=False)
    except OSError:
        return False


def sync_by_filename_report(
    source_folder: str | Path,
    target_folder: str | Path,
    *,
    progress: ProgressFn | None = None,
    target_index: Mapping[str, Sequence[Path]] | None = None,
    target_file_count: int | None = None,
    collect_target_without_source: bool = True,
    json_only: bool = False,
) -> SyncByFilenameResult:
    source_folder = Path(source_folder)
    target_folder = Path(target_folder)

    if not source_folder.exists() or not target_folder.exists():
        raise ValueError("source and target folders must exist")
    if not source_folder.is_dir() or not target_folder.is_dir():
        raise ValueError("source and target must both be folders")
    if _is_nested_or_same(source_folder, target_folder):
        raise ValueError("source and target folders must be separate, not nested")

    result = SyncByFilenameResult()
    source_files = list(iter_json_files(source_folder)) if json_only else list(_iter_files(source_folder))
    if target_index is None:
        if json_only:
            indexed_targets, indexed_count = index_json_files_by_name(target_folder, progress=progress)
        else:
            target_buckets: dict[str, list[Path]] = {}
            indexed_count = 0
            for target_path in _iter_files(target_folder):
                indexed_count += 1
                target_buckets.setdefault(target_path.name.casefold(), []).append(target_path)
                if progress is not None and (indexed_count == 1 or indexed_count % 250 == 0):
                    progress(indexed_count, 0, target_path)
            if progress is not None:
                completed_count = indexed_count or 1
                progress(completed_count, completed_count, target_folder)
            indexed_targets = {name: tuple(paths) for name, paths in target_buckets.items()}
    else:
        indexed_targets = {
            name.casefold(): tuple(paths)
            for name, paths in target_index.items()
        }
        indexed_count = (
            int(target_file_count)
            if target_file_count is not None
            else sum(len(paths) for paths in indexed_targets.values())
        )

    source_name_counts: dict[str, int] = {}
    for source_path in source_files:
        key = source_path.name.casefold()
        source_name_counts[key] = source_name_counts.get(key, 0) + 1
    matched_target_count = sum(
        len(indexed_targets.get(name, ()))
        for name, count in source_name_counts.items()
        if count == 1
    )
    total_progress = len(source_files) + matched_target_count
    completed = 0
    first_path = source_files[0] if source_files else source_folder
    if progress is not None and total_progress:
        progress(0, total_progress, Path(first_path))

    source_index: dict[str, Path] = {}
    duplicate_names: set[str] = set()
    duplicate_sources: dict[str, list[Path]] = {}
    for p in source_files:
        result.source_files += 1
        key = p.name.casefold()
        try:
            if key in source_index:
                duplicate_names.add(key)
                # Ambiguous source filename: do not use either file.
                first = source_index.pop(key, None)
                bucket = duplicate_sources.setdefault(key, [])
                if first is not None:
                    bucket.append(first)
                bucket.append(p)
                continue
            if key not in duplicate_names:
                source_index[key] = p
        finally:
            completed += 1
            if progress is not None:
                progress(completed, total_progress, p)
    result.duplicate_source_names = len(duplicate_names)
    result.duplicate_source_files = [path for paths in duplicate_sources.values() for path in paths]

    result.target_files = indexed_count
    matched_source_names: set[str] = set()
    for source_name, src in source_index.items():
        targets = indexed_targets.get(source_name, ())
        if targets:
            matched_source_names.add(source_name)
        for target in targets:
            try:
                try:
                    if src.samefile(target):
                        result.skipped_self += 1
                        result.skipped_self_files.append((src, target))
                        continue
                except OSError:
                    pass
                if _same_file_content(src, target):
                    result.skipped_identical += 1
                    result.skipped_identical_files.append((src, target))
                    continue
                shutil.copy2(src, target)
                result.copied += 1
                result.copied_files.append((src, target))
            finally:
                completed += 1
                if progress is not None:
                    progress(completed, total_progress, target)

    if collect_target_without_source:
        for target_name, targets in indexed_targets.items():
            if target_name not in source_index:
                result.target_without_source.extend(targets)
    result.source_without_target = [src for name, src in source_index.items() if name not in matched_source_names]
    return result


def sync_by_filename(
    source_folder: str | Path,
    target_folder: str | Path,
    *,
    progress: ProgressFn | None = None,
) -> int:
    return sync_by_filename_report(source_folder, target_folder, progress=progress).copied


@dataclass(slots=True)
class RestoreCopyResult:
    copy_json: Path
    work_json: Path
    action: str
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error


def working_path_from_copy(copy_json: str | Path) -> Path | None:
    """Return the working .json path for a Copy.json backup path.

    Examples:
    - e03_001_000 - Copy.json -> e03_001_000.JSON
    - e03_001_000-Copy.json  -> e03_001_000.JSON

    Copy.json itself is never modified.
    """
    copy = Path(copy_json)
    if copy.suffix.lower() != ".json" or not is_copy_json(copy):
        return None
    stem = re.sub(r"\s*-\s*copy(?:\s*\(\d+\))?$", "", copy.stem, flags=re.IGNORECASE)
    if not stem or stem == copy.stem:
        return None
    return copy.with_name(stem + copy.suffix)


def iter_copy_json_files(path: str | Path):
    p = Path(path)
    if p.is_file():
        if p.suffix.lower() == ".json" and is_copy_json(p):
            yield p
        return
    if not p.exists():
        return
    for f in iter_json_files(p, include_copy=True):
        if is_copy_json(f):
            yield f


def restore_working_json_from_copies(
    paths: list[str | Path] | tuple[str | Path, ...] | str | Path,
    dry_run: bool = False,
    *,
    progress: ProgressFn | None = None,
) -> list[RestoreCopyResult]:
    """Overwrite working .json files with clean content copied from matching Copy.json files.

    This is recursive for folder inputs. It is intentionally one-way and safe for
    backups: Copy.json files are read only and are never edited, renamed, deleted,
    or overwritten.
    """
    if isinstance(paths, (str, Path)):
        path_list = [paths]
    else:
        path_list = list(paths)

    copy_files: list[Path] = []
    for root in path_list:
        copy_files.extend(iter_copy_json_files(root))

    results: list[RestoreCopyResult] = []
    seen_targets: set[Path] = set()
    total = len(copy_files)
    if progress is not None and copy_files:
        progress(0, total, copy_files[0])

    for index, copy_json in enumerate(copy_files, start=1):
        try:
            work_json = working_path_from_copy(copy_json)
            if work_json is None:
                results.append(RestoreCopyResult(copy_json, copy_json, "skipped", "cannot derive working path"))
                continue

            resolved_target = work_json.resolve()
            if resolved_target in seen_targets:
                results.append(RestoreCopyResult(copy_json, work_json, "skipped", "duplicate target"))
                continue
            seen_targets.add(resolved_target)

            action = "replace" if work_json.exists() else "create"
            if dry_run:
                results.append(RestoreCopyResult(copy_json, work_json, action))
                continue

            try:
                work_json.parent.mkdir(parents=True, exist_ok=True)
                tmp = work_json.with_name(work_json.name + ".restore_tmp")
                shutil.copy2(copy_json, tmp)
                os.replace(tmp, work_json)
                results.append(RestoreCopyResult(copy_json, work_json, action))
            except Exception as exc:
                try:
                    tmp = work_json.with_name(work_json.name + ".restore_tmp")
                    if tmp.exists():
                        tmp.unlink()
                except Exception:
                    pass
                results.append(RestoreCopyResult(copy_json, work_json, action, str(exc)))
        finally:
            if progress is not None:
                progress(index, total, copy_json)

    return results


@dataclass(slots=True)
class SyncOptionResult:
    option_key: str
    source_root: Path
    target_root: Path
    matched: int = 0
    copied: int = 0
    skipped_identical: int = 0
    skipped_self: int = 0
    errors: list[tuple[Path, str]] = field(default_factory=list)
    copied_files: list[tuple[Path, Path]] = field(default_factory=list)
    skipped_identical_files: list[tuple[Path, Path]] = field(default_factory=list)
    skipped_self_files: list[tuple[Path, Path]] = field(default_factory=list)


@dataclass(slots=True)
class MoveCompileResult:
    source_root: Path
    target_root: Path
    scanned: int = 0
    moved: int = 0
    overwritten: int = 0
    skipped_identical: int = 0
    skipped_wad_repack: int = 0
    errors: list[tuple[Path, str]] = field(default_factory=list)
    moved_files: list[tuple[Path, Path]] = field(default_factory=list)
    skipped_identical_files: list[tuple[Path, Path]] = field(default_factory=list)

    @property
    def copied(self) -> int:
        return self.moved

    @property
    def copied_files(self) -> list[tuple[Path, Path]]:
        return self.moved_files


def _norm_part(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")


def _matches_dr_option(path: Path, root: Path, option_key: str) -> bool:
    try:
        rel = path.relative_to(root)
    except ValueError:
        rel = path
    parts = [_norm_part(part) for part in rel.parts]
    name = _norm_part(path.name)
    stem = _norm_part(path.stem)
    suffix = path.suffix.lower()
    key = _norm_part(option_key)

    if re.fullmatch(r"c\d{2}", key):
        return (
            any(part == key for part in parts[:-1])
            or stem == key
            or stem.startswith(f"{key}_")
            or name.startswith(f"{key}_")
        )

    if key == "script_pak":
        return any(part == "script_pak" for part in parts) or suffix == ".pak" or name in {"script_pak", "script_pak_pak"}
    if key == "mtb":
        return any(part == "mtb" for part in parts) or suffix == ".mtb"
    if key == "system":
        return any(part == "system" for part in parts) or stem == "system" or stem.startswith("system_")
    if key == "tga":
        return any(part == "tga" for part in parts) or suffix == ".tga"
    return any(part == key for part in parts) or stem.startswith(f"{key}_")


def sync_option_from_working_folder(
    working_folder: str | Path,
    sync_folder: str | Path,
    option_key: str,
    *,
    filter_by_option: bool = True,
    progress: ProgressFn | None = None,
) -> SyncOptionResult:
    """Copy working .json files into a shared destination folder.

    When ``filter_by_option`` is true, only files whose path/name matches the option
    are copied. Existing destination files are matched by filename. A source file
    with no existing filename match is created at the same relative path beneath
    the destination folder.
    """
    source_root = Path(working_folder).expanduser()
    target_root = Path(sync_folder).expanduser()
    
    if not source_root.exists() or not source_root.is_dir():
        raise ValueError(f"working folder does not exist or is not a folder: {source_root}")
    
    target_root.mkdir(parents=True, exist_ok=True)
    
    if _is_nested_or_same(source_root, target_root):
        raise ValueError("working folder and sync folder must be separate, not nested")

    result = SyncOptionResult(option_key=option_key, source_root=source_root, target_root=target_root)
    
    # 1. Map all existing .json files in the sync folder by their filename
    target_json_map = {}
    for p in target_root.rglob("*.json"):
        if p.is_file():
            target_json_map[p.name] = p

    # 2. Iterate over source .json files
    source_files = [
        src
        for src in sorted(source_root.rglob("*.json"), key=lambda item: str(item).lower())
        if src.is_file()
        and not is_copy_json(src)
        and (not filter_by_option or _matches_dr_option(src, source_root, option_key))
    ]
    total = len(source_files)
    if progress is not None and source_files:
        progress(0, total, source_files[0])

    for index, src in enumerate(source_files, start=1):
        try:
            result.matched += 1

            # 3. Reuse an existing filename match. Otherwise preserve the
            # source path relative to its configured Working folder.
            dest = target_json_map.get(src.name)
            if dest is None:
                try:
                    relative = src.relative_to(source_root)
                except ValueError:
                    relative = Path(src.name)
                dest = target_root / relative

            try:
                if dest.exists():
                    try:
                        if src.samefile(dest):
                            result.skipped_self += 1
                            result.skipped_self_files.append((src, dest))
                            continue
                    except OSError:
                        pass
                    if _same_file_content(src, dest):
                        result.skipped_identical += 1
                        result.skipped_identical_files.append((src, dest))
                        continue

                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest)
                result.copied += 1
                result.copied_files.append((src, dest))
            except Exception as exc:
                result.errors.append((src, str(exc)))
        finally:
            if progress is not None:
                progress(index, total, src)

    return result


def _is_under_or_same(path: Path, root: Path) -> bool:
    try:
        p = path.resolve(strict=False)
        r = root.resolve(strict=False)
    except OSError:
        p = path.absolute()
        r = root.absolute()
    return p == r or p.is_relative_to(r)
