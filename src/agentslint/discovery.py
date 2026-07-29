from __future__ import annotations

import os
import subprocess
from fnmatch import fnmatchcase
from pathlib import Path

from agentslint.config import Config, ConfigError, discover_config
from agentslint.workspace import Workspace


def build_workspace(*, target: Path, explicit_config: Path | None = None) -> Workspace:
    requested = target.expanduser()
    if not requested.exists():
        raise ConfigError(f"check path does not exist: {target}")
    requested = requested.resolve()
    start = requested.parent if requested.is_file() else requested
    git_root = _git_root(start=start)
    root = git_root or start
    config = discover_config(root=root, explicit=explicit_config)
    tracked = _git_paths(root=root) if git_root else None
    git_backed = tracked is not None
    if tracked is None:
        tracked = _walk_paths(root=root, config=config)

    existing = {path for path in tracked if (root / path).exists()}
    existing.update(
        parent for path in tuple(existing) for parent in path.parents if parent != Path(".")
    )
    for configured_root in config.untracked_roots:
        absolute = (root / configured_root).resolve()
        try:
            absolute.relative_to(root)
        except ValueError as exc:
            raise ConfigError(f"untracked root escapes repository: {configured_root}") from exc
        if absolute.exists():
            if absolute.is_file():
                existing.add(absolute.relative_to(root))
            else:
                existing.update(
                    path.relative_to(root)
                    for path in absolute.rglob("*")
                    if path.is_file() or path.is_dir()
                )

    selected = _instruction_files(
        root=root, requested=requested, tracked=tracked, existing=existing, config=config
    )
    return Workspace(
        root=root,
        target=requested,
        config=config,
        tracked_paths=frozenset(tracked),
        existing_paths=frozenset(existing),
        instruction_files=tuple(sorted(selected)),
        git_backed=git_backed,
    )


def _git_root(*, start: Path) -> Path | None:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=start,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return Path(result.stdout.strip()).resolve()


def _git_paths(*, root: Path) -> set[Path] | None:
    try:
        result = subprocess.run(
            ["git", "ls-files", "-z", "--cached"],
            cwd=root,
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return {
        Path(raw.decode("utf-8", errors="surrogateescape"))
        for raw in result.stdout.split(b"\0")
        if raw
    }


def _walk_paths(*, root: Path, config: Config) -> set[Path]:
    result: set[Path] = set()
    for current, directories, files in os.walk(root, topdown=True, followlinks=False):
        current_path = Path(current)
        kept_directories = []
        for name in directories:
            relative = (current_path / name).relative_to(root)
            if _excluded_tree(path=relative, config=config):
                continue
            result.add(relative)
            kept_directories.append(name)
        directories[:] = kept_directories
        for name in files:
            relative = (current_path / name).relative_to(root)
            if not _excluded(path=relative, config=config):
                result.add(relative)
    return result


def _instruction_files(
    *,
    root: Path,
    requested: Path,
    tracked: set[Path],
    existing: set[Path],
    config: Config,
) -> set[Path]:
    if requested.is_file():
        relative = requested.relative_to(root)
        if relative not in tracked:
            raise ConfigError(f"instruction file is not tracked: {relative}")
        if not _is_instruction(path=relative, config=config):
            raise ConfigError(f"file does not match configured instruction names: {relative}")
        return {relative}

    boundary = requested.relative_to(root)
    selected = {
        path
        for path in tracked & existing
        if _is_instruction(path=path, config=config)
        and not _excluded(path=path, config=config)
        and _beneath(path=path, boundary=boundary)
    }
    return selected


def _is_instruction(*, path: Path, config: Config) -> bool:
    value = path.as_posix()
    return any(
        value == pattern or path.name == pattern or fnmatchcase(value, pattern)
        for pattern in config.files
    )


def _excluded(*, path: Path, config: Config) -> bool:
    value = path.as_posix()
    return any(fnmatchcase(value, pattern) for pattern in config.excludes)


def _excluded_tree(*, path: Path, config: Config) -> bool:
    return _excluded(path=path, config=config) or _excluded(
        path=path / "__agentslint_descendant__",
        config=config,
    )


def _beneath(*, path: Path, boundary: Path) -> bool:
    if boundary == Path("."):
        return True
    try:
        path.relative_to(boundary)
    except ValueError:
        return False
    return True
