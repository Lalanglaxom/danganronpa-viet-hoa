"""Remove subfolders from folder 2 that are absent from folder 1.

By default this script only previews the removals. Pass ``--apply`` to delete.
Subfolders are compared by relative path; files are never deleted.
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

	Matching requires a real directory at the same relative path in the
	reference. If every child subfolder of a matched directory is removed, that
	directory is removed too. The target root itself is always preserved.
	"""
	removed: list[Path] = []

	def visit(reference_dir: Path, target_dir: Path, is_target_root: bool = False) -> bool:
		try:
			reference_entries = {entry.name: entry for entry in reference_dir.iterdir()}
			target_entries = sorted(
				(entry for entry in target_dir.iterdir() if item_kind(entry) == "directory"),
				key=lambda entry: entry.name.casefold(),
			)
		except OSError as exc:
			raise OSError(f"Cannot read folder: {exc.filename or target_dir}: {exc.strerror}") from exc

		removed_children = 0
		for target_entry in target_entries:
			reference_entry = reference_entries.get(target_entry.name)
			if reference_entry is None or item_kind(reference_entry) != "directory":
				removed.append(target_entry)
				if apply:
					shutil.rmtree(target_entry)
				removed_children += 1
			else:
				if visit(reference_entry, target_entry):
					removed_children += 1

		# Collapse a fully-pruned matched directory into one removal entry.
		if not is_target_root and target_entries and removed_children == len(target_entries):
			removed.append(target_dir)
			if apply:
				shutil.rmtree(target_dir)
			return True
		return False

	top_level_subfolders = [entry for entry in target.iterdir() if item_kind(entry) == "directory"]
	visit(reference, target, is_target_root=True)

	# Do not list descendants separately when their parent is already removed.
	removed = [
		path
		for path in removed
		if not any(other != path and other in path.parents for other in removed)
	]

	# Report the root folder as the group name when all of its subfolders go,
	# while intentionally preserving the user-supplied target root itself.
	if top_level_subfolders and all(
		any(path == child or path in child.parents for path in removed)
		for child in top_level_subfolders
	):
		return [target]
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
	if removed == [target]:
		print(f"{action} all subfolders under {target} (parent folder retained).")
		if not args.apply:
			print("Preview only. Add --apply to perform these deletions.")
		return 0
	print(f"{action} {len(removed)} subfolder{'s' if len(removed) != 1 else ''}:")
	for path in removed:
		print(f"  {path.relative_to(target)}")
	if not args.apply:
		print("Preview only. Add --apply to perform these deletions.")
	return 0


if __name__ == "__main__":
	raise SystemExit(main())
