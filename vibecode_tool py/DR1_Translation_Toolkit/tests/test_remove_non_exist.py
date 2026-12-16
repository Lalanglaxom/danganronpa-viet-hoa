from pathlib import Path

from remove_non_exist import prune_target


def test_prune_matches_folder_name_anywhere_in_reference(tmp_path: Path):
	reference = tmp_path / "reference"
	target = tmp_path / "target"
	(reference / "bin").mkdir(parents=True)
	(target / "bin_anagram_l").mkdir(parents=True)
	(target / "unmatched").mkdir()

	(reference / "bin" / "bin_anagram_l").mkdir()

	removed = prune_target(reference, target)

	assert removed == [target / "unmatched"]
	assert (target / "bin_anagram_l").is_dir()


def test_prune_never_checks_or_deletes_nested_target_folders(tmp_path: Path):
	reference = tmp_path / "reference"
	target = tmp_path / "target"
	(reference / "other_location" / "matched").mkdir(parents=True)
	matched = target / "matched"
	nested = matched / "unmatched_child" / "deeper"
	nested.mkdir(parents=True)

	removed = prune_target(reference, target, apply=True)

	assert removed == []
	assert matched.is_dir()
	assert nested.is_dir()