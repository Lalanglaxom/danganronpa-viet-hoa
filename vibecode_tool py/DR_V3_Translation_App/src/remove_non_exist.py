"""Remove subfolders from folder 2 that are absent from folder 1.

By default this script only previews the removals. Pass ``--apply`` to delete.
Subfolders are compared by folder name anywhere in the reference tree; files
are never deleted.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

FOLDER_1 = Path(r"D:\Danganronpa1Viet\danganronpa-viet-hoa\TGA")
FOLDER_2 = Path(
	r"D:\Danganronpa1Viet\DRAT_v1-5-2\DR1 (PC) [MANUAL MODE]\EXTRACTED\TEXTURE PAK (TO PNG)"
)


def item_kind(path: Path) -> str:
	"""Return the filesystem item type without following symbolic links."""
	if path.is_symlink():
		return "symlink"
	if path.is_dir():
		return "directory"
	if path.is_file():
		return "file"
	return "other"


def validate_folders(folder1: Path, folder2: Path) -> tuple[Path, Path]:
	"""Validate and resolve the reference and cleanup folders."""
	try:
		reference = folder1.expanduser().resolve(strict=True)
		target = folder2.expanduser().resolve(strict=True)
	except OSError as exc:
		raise ValueError(f"Could not resolve a folder: {exc}") from exc

	if not reference.is_dir() or not target.is_dir():
		raise ValueError("Both paths must be existing directories.")
	if reference == target or reference in target.parents or target in reference.parents:
		raise ValueError("Folder 1 and folder 2 must not be the same or nested in each other.")
	return reference, target


def prune_target(reference: Path, target: Path, apply: bool = False) -> list[Path]:
	"""Find target subfolders absent from the reference, optionally deleting them.

	Only direct child directories of ``target`` are considered. A direct child
	is retained when any real directory in the reference tree has the same name,
	regardless of its relative path. The target root itself is always preserved.
	"""
	removed: list[Path] = []

	reference_names: set[str] = set()
	to_scan = [reference]
	while to_scan:
		reference_dir = to_scan.pop()
		try:
			reference_entries = list(reference_dir.iterdir())
		except OSError as exc:
			raise OSError(f"Cannot read folder: {exc.filename or reference_dir}: {exc.strerror}") from exc
		for entry in reference_entries:
			if item_kind(entry) == "directory":
				reference_names.add(entry.name.casefold())
				to_scan.append(entry)

	try:
		target_entries = sorted(
			(entry for entry in target.iterdir() if item_kind(entry) == "directory"),
			key=lambda entry: entry.name.casefold(),
		)
	except OSError as exc:
		raise OSError(f"Cannot read folder: {exc.filename or target}: {exc.strerror}") from exc

	for target_entry in target_entries:
		if target_entry.name.casefold() not in reference_names:
			removed.append(target_entry)
			if apply:
				shutil.rmtree(target_entry)
	return removed


def main() -> int:
	parser = argparse.ArgumentParser(
		description="Remove only subfolders in folder 2 that have no matching folder in folder 1."
	)
	parser.add_argument("folder1", nargs="?", type=Path, default=FOLDER_1, help="Reference folder")
	parser.add_argument("folder2", nargs="?", type=Path, default=FOLDER_2, help="Folder to clean")
	parser.add_argument(
		"--apply",
		action="store_true",
		help="Actually delete unmatched subfolders (without this flag, only preview)",
	)
	args = parser.parse_args()

	try:
		reference, target = validate_folders(args.folder1, args.folder2)
		removed = prune_target(reference, target, apply=args.apply)
	except (ValueError, OSError) as exc:
		print(f"Error: {exc}", file=sys.stderr)
		return 2

	if not removed:
		print("No unmatched files or folders found.")
		return 0

	action = "Deleted" if args.apply else "Would delete"
	print(f"{action} {len(removed)} direct child folder{'s' if len(removed) != 1 else ''}:")
	for path in removed:
		print(f"  {path.relative_to(target)}")
	if not args.apply:
		print("Preview only. Add --apply to perform these deletions.")
	return 0


if __name__ == "__main__":
	raise SystemExit(main())
