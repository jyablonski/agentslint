from __future__ import annotations

from pathlib import Path

from conftest import track, write

from agentslint.discovery import build_workspace
from agentslint.engine import check_workspace
from agentslint.resolvers.tools import (
    _node_declarations,
    _poetry_declarations,
    _precommit_declarations,
    _requirements_declarations,
)


def test_python_dependency_declares_managed_tool(repository: Path) -> None:
    write(repository / "AGENTS.md", "Use pytest for tests.\n")
    write(
        repository / "pyproject.toml",
        '[project]\nname="fixture"\nversion="0.0.0"\ndependencies=["pytest>=8"]\n',
    )
    track(repository, "AGENTS.md", "pyproject.toml")

    assert check_workspace(workspace=build_workspace(target=repository)) == ()


def test_missing_managed_tool_declaration_fails(repository: Path) -> None:
    write(repository / "AGENTS.md", "Use Ruff for linting.\n")
    track(repository, "AGENTS.md")

    diagnostics = check_workspace(workspace=build_workspace(target=repository))

    assert [item.rule for item in diagnostics] == ["tool-declared"]


def test_command_to_distribution_alias_is_honored(repository: Path) -> None:
    write(repository / "AGENTS.md", "Use dbt for transformations.\n")
    write(
        repository / "pyproject.toml",
        '[project]\nname="fixture"\nversion="0.0.0"\ndependencies=["dbt-core"]\n',
    )
    track(repository, "AGENTS.md", "pyproject.toml")

    assert check_workspace(workspace=build_workspace(target=repository)) == ()


def test_precommit_hook_declares_tool(repository: Path) -> None:
    write(repository / "AGENTS.md", "Use shellcheck for scripts.\n")
    write(
        repository / ".pre-commit-config.yaml",
        """repos:
  - repo: https://github.com/koalaman/shellcheck-precommit
    rev: v1
    hooks:
      - id: shellcheck
""",
    )
    track(repository, "AGENTS.md", ".pre-commit-config.yaml")

    assert check_workspace(workspace=build_workspace(target=repository)) == ()


def test_additional_and_disabled_managed_tools_are_applied(repository: Path) -> None:
    write(repository / "AGENTS.md", "Use kubeconform and black.\n")
    write(
        repository / "agentslint.toml",
        """additional-managed-tools = ["kubeconform"]
disabled-managed-tools = ["black"]
""",
    )
    write(
        repository / ".pre-commit-config.yaml",
        """repos:
  - repo: local
    hooks:
      - id: kubeconform
        entry: kubeconform
""",
    )
    track(repository, "AGENTS.md", "agentslint.toml", ".pre-commit-config.yaml")

    assert check_workspace(workspace=build_workspace(target=repository)) == ()


def test_poetry_requirements_and_prohibited_tools_are_handled(repository: Path) -> None:
    write(
        repository / "AGENTS.md",
        """Use pytest for tests.
Run with Ruff for linting.
Never run black in this repository.
""",
    )
    write(
        repository / "pyproject.toml",
        """[tool.poetry]
name = "fixture"
version = "0.0.0"

[tool.poetry.group.dev.dependencies]
pytest = "^8.0"
""",
    )
    write(repository / "requirements-dev.txt", "ruff==0.16.0\n")
    track(repository, "AGENTS.md", "pyproject.toml", "requirements-dev.txt")

    assert check_workspace(workspace=build_workspace(target=repository)) == ()


def test_tool_alias_families_and_go_tool_declarations(repository: Path) -> None:
    write(repository / "AGENTS.md", "Use dbt, playwright, and golangci-lint.\n")
    write(
        repository / "agentslint.toml",
        'additional-managed-tools = ["golangci-lint"]\n',
    )
    write(
        repository / "package.json",
        '{"devDependencies":{"dbt-postgres":"latest","@playwright/test":"latest"}}',
    )
    write(
        repository / "go.mod",
        "module example.com/project\n\ntool example.com/tools/golangci-lint\n",
    )
    track(repository, "AGENTS.md", "agentslint.toml", "package.json", "go.mod")

    assert check_workspace(workspace=build_workspace(target=repository)) == ()


def test_tool_declared_only_in_sibling_project_warns(repository: Path) -> None:
    write(repository / "services/a/AGENTS.md", "Use Ruff for linting.\n")
    write(
        repository / "services/b/pyproject.toml",
        '[project]\nname="b"\nversion="0"\ndependencies=["ruff"]\n',
    )
    track(repository, "services/a/AGENTS.md", "services/b/pyproject.toml")

    diagnostics = check_workspace(workspace=build_workspace(target=repository))

    assert diagnostics[0].rule == "scope-ambiguous"
    assert "declared elsewhere" in diagnostics[0].message


def test_tool_manifest_parsers_handle_hostile_shapes() -> None:
    assert _node_declarations(data=[]) == set()
    assert _node_declarations(data={"scripts": {"broken": "'"}}) == {"broken"}

    assert _precommit_declarations(data=[]) == set()
    assert _precommit_declarations(data={"repos": "invalid"}) == set()
    assert _precommit_declarations(
        data={
            "repos": [
                None,
                {"repo": "https://example.com/tool", "hooks": "invalid"},
                {"hooks": [None, {"id": "ruff", "entry": 7}]},
            ]
        }
    ) == {"ruff", "tool"}

    assert _poetry_declarations(data=[]) == set()
    assert _poetry_declarations(data={"tool": []}) == set()
    assert _poetry_declarations(data={"tool": {"poetry": []}}) == set()
    assert _poetry_declarations(data={"tool": {"poetry": {"group": {"invalid": []}}}}) == set()

    assert (
        _requirements_declarations(
            content="-r base.txt\nhttps://example.com/tool.whl\ngit+https://example.com/tool\n"
        )
        == set()
    )
