from __future__ import annotations

from pathlib import Path

import pytest
from conftest import track, write

import agentslint.discovery as discovery
from agentslint.config import ConfigError
from agentslint.discovery import build_workspace


def test_discovers_tracked_nested_instruction_files(repository: Path) -> None:
    write(repository / "AGENTS.md")
    write(repository / "services/api/AGENTS.md")
    write(repository / "untracked/AGENTS.md")
    track(repository, "AGENTS.md", "services/api/AGENTS.md")

    workspace = build_workspace(target=repository)

    assert workspace.instruction_files == (
        Path("AGENTS.md"),
        Path("services/api/AGENTS.md"),
    )


def test_focused_path_selects_documents_but_keeps_root_index(repository: Path) -> None:
    write(repository / "AGENTS.md")
    write(repository / "shared/schema.json")
    write(repository / "services/api/AGENTS.md", "`../../shared/schema.json`\n")
    track(repository, "AGENTS.md", "shared/schema.json", "services/api/AGENTS.md")

    workspace = build_workspace(target=repository / "services/api")

    assert workspace.instruction_files == (Path("services/api/AGENTS.md"),)
    assert Path("shared/schema.json") in workspace.existing_paths


def test_staged_addition_counts_and_unstaged_deletion_does_not_exist(repository: Path) -> None:
    write(repository / "AGENTS.md")
    write(repository / "new.py")
    write(repository / "deleted.py")
    track(repository, "AGENTS.md", "new.py", "deleted.py")
    (repository / "deleted.py").unlink()

    workspace = build_workspace(target=repository)

    assert Path("new.py") in workspace.existing_paths
    assert Path("deleted.py") in workspace.tracked_paths
    assert Path("deleted.py") not in workspace.existing_paths


def test_untracked_root_can_be_explicitly_indexed(repository: Path) -> None:
    write(repository / "AGENTS.md")
    write(repository / "generated/schema.json")
    write(repository / "agentslint.toml", 'untracked-roots = ["generated"]\n')
    track(repository, "AGENTS.md", "agentslint.toml")

    workspace = build_workspace(target=repository)

    assert Path("generated/schema.json") in workspace.existing_paths


def test_non_git_fallback_walks_directory(tmp_path: Path) -> None:
    root = tmp_path / "archive"
    write(root / "AGENTS.md")
    write(root / "src/app.py")

    workspace = build_workspace(target=root)

    assert not workspace.git_backed
    assert Path("AGENTS.md") in workspace.instruction_files
    assert Path("src/app.py") in workspace.existing_paths


def test_missing_and_invalid_explicit_targets_are_rejected(repository: Path) -> None:
    with pytest.raises(ConfigError, match="check path does not exist"):
        build_workspace(target=repository / "missing")

    write(repository / "AGENTS.md")
    with pytest.raises(ConfigError, match="instruction file is not tracked"):
        build_workspace(target=repository / "AGENTS.md")

    write(repository / "README.md")
    track(repository, "README.md")
    with pytest.raises(ConfigError, match="does not match configured instruction names"):
        build_workspace(target=repository / "README.md")


def test_tracked_instruction_file_can_be_checked_directly(repository: Path) -> None:
    write(repository / "AGENTS.md")
    track(repository, "AGENTS.md")

    workspace = build_workspace(target=repository / "AGENTS.md")

    assert workspace.instruction_files == (Path("AGENTS.md"),)


def test_git_path_failure_falls_back_to_filesystem_walk(repository: Path, monkeypatch) -> None:
    write(repository / "AGENTS.md")
    track(repository, "AGENTS.md")
    real_run = discovery.subprocess.run

    def fail_git_paths(command, **kwargs):
        if command[:2] == ["git", "ls-files"]:
            raise OSError("git index unavailable")
        return real_run(command, **kwargs)

    monkeypatch.setattr(discovery.subprocess, "run", fail_git_paths)

    workspace = build_workspace(target=repository)

    assert not workspace.git_backed
    assert workspace.instruction_files == (Path("AGENTS.md"),)


def test_untracked_root_file_and_escape_handling(repository: Path) -> None:
    write(repository / "AGENTS.md")
    write(repository / "generated.json")
    write(repository / "agentslint.toml", 'untracked-roots = ["generated.json"]\n')
    track(repository, "AGENTS.md", "agentslint.toml")

    workspace = build_workspace(target=repository)

    assert Path("generated.json") in workspace.existing_paths

    write(repository / "agentslint.toml", 'untracked-roots = ["../outside"]\n')
    with pytest.raises(ConfigError, match="untracked root escapes repository"):
        build_workspace(target=repository)


def test_non_git_fallback_applies_default_excludes(tmp_path: Path) -> None:
    root = tmp_path / "archive"
    write(root / "AGENTS.md")
    write(root / "node_modules/package/index.js")

    workspace = build_workspace(target=root)

    assert Path("node_modules/package/index.js") not in workspace.existing_paths
