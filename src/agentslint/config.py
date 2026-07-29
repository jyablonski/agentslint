from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agentslint.models import Severity

DEFAULT_FILES = ("AGENTS.md", "**/AGENTS.md")
DEFAULT_EXCLUDES = (".git/**", ".venv/**", "**/.venv/**", "node_modules/**", "**/node_modules/**")
DEFAULT_MANAGED_TOOLS = frozenset(
    {
        "black",
        "dbt",
        "eslint",
        "jest",
        "playwright",
        "prettier",
        "pytest",
        "ruff",
        "shellcheck",
        "sqlfluff",
        "ty",
    }
)
DEFAULT_TOOL_ALIASES = {
    "dbt": "dbt-core",
    "py.test": "pytest",
}
ADVISORY_RULES = frozenset(
    {"command-unsupported", "scope-ambiguous", "shell-syntax", "unsupported-template"}
)
KNOWN_KEYS = {
    "files",
    "exclude",
    "additional-managed-tools",
    "disabled-managed-tools",
    "tool-aliases",
    "dbt-manifests",
    "untracked-roots",
    "ignore",
    "severity",
}


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Ignore:
    file: Path
    rule: str
    reference: str
    reason: str
    line: int | None = None


@dataclass(frozen=True)
class Config:
    files: tuple[str, ...] = DEFAULT_FILES
    excludes: tuple[str, ...] = DEFAULT_EXCLUDES
    managed_tools: frozenset[str] = DEFAULT_MANAGED_TOOLS
    tool_aliases: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_TOOL_ALIASES))
    dbt_manifests: tuple[Path, ...] = ()
    untracked_roots: tuple[Path, ...] = ()
    ignores: tuple[Ignore, ...] = ()
    severity: dict[str, Severity] = field(default_factory=dict)
    source: Path | None = None


def discover_config(*, root: Path, explicit: Path | None = None) -> Config:
    if explicit is not None:
        path = explicit if explicit.is_absolute() else (Path.cwd() / explicit)
        path = path.resolve()
        if not path.is_file():
            raise ConfigError(f"configuration file does not exist: {explicit}")
        return _load_config(path=path, explicit=True)

    standalone = root / "agentslint.toml"
    pyproject = root / "pyproject.toml"
    has_standalone = standalone.is_file()
    pyproject_data = _read_toml(path=pyproject) if pyproject.is_file() else {}
    has_pyproject = isinstance(_nested(value=pyproject_data, keys=("tool", "agentslint")), dict)
    if has_standalone and has_pyproject:
        raise ConfigError("both agentslint.toml and [tool.agentslint] in pyproject.toml were found")
    if has_standalone:
        return _load_config(path=standalone, explicit=False)
    if has_pyproject:
        return _parse_config(
            raw=_nested(value=pyproject_data, keys=("tool", "agentslint")),
            source=pyproject,
        )
    return Config()


def _load_config(*, path: Path, explicit: bool) -> Config:
    data = _read_toml(path=path)
    embedded = _nested(value=data, keys=("tool", "agentslint"))
    if isinstance(embedded, dict):
        section = embedded
    elif path.name == "pyproject.toml":
        if explicit:
            raise ConfigError(f"{path} has no [tool.agentslint] table")
        return Config()
    else:
        section = data
    if not isinstance(section, dict):
        raise ConfigError(f"agentslint configuration in {path} must be a table")
    return _parse_config(raw=section, source=path)


def _read_toml(*, path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as handle:
            value = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"cannot read configuration {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ConfigError(f"configuration {path} must contain a TOML table")
    return value


def _nested(*, value: dict[str, Any], keys: tuple[str, ...]) -> Any:
    current: Any = value
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _parse_config(*, raw: dict[str, Any], source: Path) -> Config:
    unknown = sorted(set(raw) - KNOWN_KEYS)
    if unknown:
        raise ConfigError(f"unknown configuration key(s): {', '.join(unknown)}")

    files = _string_tuple(value=raw.get("files", DEFAULT_FILES), key="files")
    excludes = _string_tuple(value=raw.get("exclude", DEFAULT_EXCLUDES), key="exclude")
    additional = set(
        _string_tuple(value=raw.get("additional-managed-tools", ()), key="additional-managed-tools")
    )
    disabled = set(
        _string_tuple(value=raw.get("disabled-managed-tools", ()), key="disabled-managed-tools")
    )
    overlap = additional & disabled
    if overlap:
        raise ConfigError(
            "managed tools cannot be both added and disabled: " + ", ".join(sorted(overlap))
        )
    managed = (set(DEFAULT_MANAGED_TOOLS) | additional) - disabled

    aliases = dict(DEFAULT_TOOL_ALIASES)
    aliases.update(_string_mapping(value=raw.get("tool-aliases", {}), key="tool-aliases"))

    manifests = tuple(
        Path(item)
        for item in _string_tuple(value=raw.get("dbt-manifests", ()), key="dbt-manifests")
    )
    untracked = tuple(
        Path(item)
        for item in _string_tuple(value=raw.get("untracked-roots", ()), key="untracked-roots")
    )
    ignores = _parse_ignores(value=raw.get("ignore", ()))
    severity = _parse_severity(value=raw.get("severity", {}))
    if not files:
        raise ConfigError("files must contain at least one instruction filename or pattern")

    return Config(
        files=files,
        excludes=excludes,
        managed_tools=frozenset(managed),
        tool_aliases=aliases,
        dbt_manifests=manifests,
        untracked_roots=untracked,
        ignores=ignores,
        severity=severity,
        source=source,
    )


def _string_tuple(*, value: Any, key: str) -> tuple[str, ...]:
    if not isinstance(value, list | tuple) or not all(
        isinstance(item, str) and item for item in value
    ):
        raise ConfigError(f"{key} must be an array of non-empty strings")
    return tuple(value)


def _string_mapping(*, value: Any, key: str) -> dict[str, str]:
    if not isinstance(value, dict) or not all(
        isinstance(name, str) and name and isinstance(target, str) and target
        for name, target in value.items()
    ):
        raise ConfigError(f"{key} must be a table of non-empty string values")
    return dict(value)


def _parse_ignores(*, value: Any) -> tuple[Ignore, ...]:
    if not isinstance(value, list | tuple):
        raise ConfigError("ignore must be an array of tables")
    result: list[Ignore] = []
    required = {"file", "rule", "reference", "reason"}
    allowed = required | {"line"}
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise ConfigError(f"ignore[{index}] must be a table")
        if not all(isinstance(key, str) for key in item):
            raise ConfigError(f"ignore[{index}] keys must be strings")
        item_keys = {str(key) for key in item}
        missing = required - item_keys
        unknown = item_keys - allowed
        if missing or unknown:
            details = []
            if missing:
                details.append("missing " + ", ".join(sorted(missing)))
            if unknown:
                details.append("unknown " + ", ".join(sorted(unknown)))
            raise ConfigError(f"ignore[{index}] is invalid: {'; '.join(details)}")
        if not all(isinstance(item[key], str) and item[key] for key in required):
            raise ConfigError(f"ignore[{index}] fields must be non-empty strings")
        line = item.get("line")
        if line is not None and (not isinstance(line, int) or isinstance(line, bool) or line < 1):
            raise ConfigError(f"ignore[{index}].line must be a positive integer")
        result.append(
            Ignore(
                file=Path(item["file"]),
                rule=item["rule"],
                reference=item["reference"],
                reason=item["reason"],
                line=line,
            )
        )
    return tuple(result)


def _parse_severity(*, value: Any) -> dict[str, Severity]:
    if not isinstance(value, dict):
        raise ConfigError("severity must be a table")
    result: dict[str, Severity] = {}
    for rule, raw_severity in value.items():
        if not isinstance(rule, str) or not isinstance(raw_severity, str):
            raise ConfigError("severity must map rule names to strings")
        if rule not in ADVISORY_RULES:
            raise ConfigError(f"severity cannot be overridden for non-advisory rule: {rule}")
        try:
            result[rule] = Severity(raw_severity)
        except ValueError as exc:
            raise ConfigError(f"invalid severity for {rule}: {raw_severity}") from exc
    return result
