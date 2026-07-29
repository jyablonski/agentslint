from __future__ import annotations

import json
import tomllib
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

import yaml

from agentslint.config import Config, ConfigError

MAX_INPUT_BYTES = 2 * 1024 * 1024


@dataclass
class Workspace:
    root: Path
    target: Path
    config: Config
    tracked_paths: frozenset[Path]
    existing_paths: frozenset[Path]
    instruction_files: tuple[Path, ...]
    git_backed: bool
    _text_cache: dict[Path, str] = field(default_factory=dict)
    _json_cache: dict[Path, Any] = field(default_factory=dict)
    _toml_cache: dict[Path, Any] = field(default_factory=dict)
    _yaml_cache: dict[Path, Any] = field(default_factory=dict)

    @property
    def top_level_names(self) -> frozenset[str]:
        return frozenset(path.parts[0] for path in self.existing_paths if path.parts)

    def absolute(self, *, relative: Path) -> Path:
        candidate = (self.root / relative).resolve()
        try:
            candidate.relative_to(self.root)
        except ValueError as exc:
            raise ConfigError(f"path escapes repository: {relative}") from exc
        return candidate

    def relative(self, *, path: Path) -> Path:
        try:
            return path.resolve().relative_to(self.root)
        except ValueError as exc:
            raise ConfigError(f"path is outside repository: {path}") from exc

    def read_text(self, *, relative: Path) -> str:
        if relative in self._text_cache:
            return self._text_cache[relative]
        path = self.absolute(relative=relative)
        try:
            size = path.stat().st_size
            if size > MAX_INPUT_BYTES:
                raise ConfigError(f"input exceeds {MAX_INPUT_BYTES} bytes: {relative}")
            value = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            raise ConfigError(f"cannot read {relative}: {exc}") from exc
        self._text_cache[relative] = value
        return value

    def read_json(self, *, relative: Path) -> Any:
        if relative not in self._json_cache:
            try:
                self._json_cache[relative] = json.loads(self.read_text(relative=relative))
            except json.JSONDecodeError as exc:
                raise ConfigError(f"invalid JSON in {relative}: {exc}") from exc
        return self._json_cache[relative]

    def read_toml(self, *, relative: Path) -> Any:
        if relative not in self._toml_cache:
            try:
                self._toml_cache[relative] = tomllib.loads(self.read_text(relative=relative))
            except tomllib.TOMLDecodeError as exc:
                raise ConfigError(f"invalid TOML in {relative}: {exc}") from exc
        return self._toml_cache[relative]

    def read_yaml(self, *, relative: Path) -> Any:
        if relative not in self._yaml_cache:
            try:
                self._yaml_cache[relative] = yaml.safe_load(self.read_text(relative=relative))
            except yaml.YAMLError as exc:
                raise ConfigError(f"invalid YAML in {relative}: {exc}") from exc
        return self._yaml_cache[relative]

    def matching_paths(self, *, pattern: str) -> tuple[Path, ...]:
        return tuple(
            sorted(path for path in self.existing_paths if fnmatchcase(path.as_posix(), pattern))
        )

    def manifests_named(self, *, name: str) -> tuple[Path, ...]:
        return tuple(sorted(path for path in self.existing_paths if path.name == name))
