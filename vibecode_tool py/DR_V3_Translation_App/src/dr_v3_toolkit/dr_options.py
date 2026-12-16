from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class DrFileOption:
    key: str
    name: str
    description: str

    @property
    def label(self) -> str:
        return f"{self.name} ({self.description})" if self.description else self.name


DR_FILE_OPTIONS: tuple[DrFileOption, ...] = (
    DrFileOption("c00", "C00", "Chapter 0"),
    DrFileOption("c01", "C01", "Chapter 1"),
    DrFileOption("c02", "C02", "Chapter 2"),
    DrFileOption("c03", "C03", "Chapter 3"),
    DrFileOption("c04", "C04", "Chapter 4"),
    DrFileOption("c05", "C05", "Chapter 5"),
    DrFileOption("c06", "C06", "Chapter 6"),
)

DR_FILE_OPTION_KEYS: tuple[str, ...] = tuple(option.key for option in DR_FILE_OPTIONS)
DR_FILE_OPTION_BY_KEY: dict[str, DrFileOption] = {option.key: option for option in DR_FILE_OPTIONS}


def option_name(key: str) -> str:
    option = DR_FILE_OPTION_BY_KEY.get(key)
    return option.name if option is not None else key


def option_label(key: str) -> str:
    option = DR_FILE_OPTION_BY_KEY.get(key)
    return option.label if option is not None else key


def default_selected_options() -> list[str]:
    return list(DR_FILE_OPTION_KEYS)
