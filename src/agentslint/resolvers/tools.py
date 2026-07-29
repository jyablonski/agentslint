from __future__ import annotations

import re
import shlex
from pathlib import Path
from typing import Any

from agentslint.models import Diagnostic, Reference, ReferenceIntent, Severity
from agentslint.resolvers.base import diagnostic
from agentslint.resolvers.go import go_declarations
from agentslint.resolvers.project import normalize_distribution
from agentslint.resolvers.python import python_declarations
from agentslint.workspace import Workspace


def resolve_tool(*, reference: Reference, workspace: Workspace) -> tuple[Diagnostic, ...]:
    if reference.metadata.get("intent") == ReferenceIntent.PROHIBITED.value:
        return ()
    declared = _applicable_declarations(reference=reference, workspace=workspace)
    expected = normalize_distribution(
        value=workspace.config.tool_aliases.get(reference.value, reference.value)
    )
    if _tool_in_declarations(expected=expected, raw=reference.value, declared=declared):
        return ()
    repository_declared = _declarations(workspace=workspace, boundary=Path("."))
    if _tool_in_declarations(expected=expected, raw=reference.value, declared=repository_declared):
        return (
            diagnostic(
                reference=reference,
                rule="scope-ambiguous",
                message=f"managed tool is declared elsewhere in the repository but not in the "
                f"instruction file's project scope: {reference.value}",
                severity=Severity.WARNING,
            ),
        )
    return (
        diagnostic(
            reference=reference,
            rule="tool-declared",
            message=(
                "managed tool is not declared in the applicable project inventory: "
                f"{reference.value}"
            ),
        ),
    )


def _applicable_declarations(*, reference: Reference, workspace: Workspace) -> set[str]:
    return _declarations(workspace=workspace, boundary=reference.document.parent)


def _declarations(*, workspace: Workspace, boundary: Path) -> set[str]:
    manifests = [
        path
        for path in workspace.existing_paths
        if _is_declaration_manifest(path=path)
        and (
            _beneath(path=path.parent, boundary=boundary)
            or _beneath(path=boundary, boundary=path.parent)
        )
    ]
    result: set[str] = set()
    for manifest in manifests:
        if manifest.name == "pyproject.toml":
            distributions, scripts = python_declarations(
                data=workspace.read_toml(relative=manifest)
            )
            result.update(distributions)
            result.update(normalize_distribution(value=script) for script in scripts)
            result.update(_poetry_declarations(data=workspace.read_toml(relative=manifest)))
        elif manifest.name == "package.json":
            result.update(_node_declarations(data=workspace.read_json(relative=manifest)))
        elif manifest.name == "go.mod":
            result.update(
                normalize_distribution(value=value)
                for value in go_declarations(content=workspace.read_text(relative=manifest))
            )
        elif manifest.name == ".pre-commit-config.yaml":
            result.update(_precommit_declarations(data=workspace.read_yaml(relative=manifest)))
        else:
            result.update(
                _requirements_declarations(content=workspace.read_text(relative=manifest))
            )
    return result


def _tool_in_declarations(*, expected: str, raw: str, declared: set[str]) -> bool:
    return (
        expected in declared
        or normalize_distribution(value=raw) in declared
        or (expected == "dbt-core" and any(value.startswith("dbt-") for value in declared))
        or (
            expected == "playwright" and any(value.startswith("@playwright/") for value in declared)
        )
    )


def _node_declarations(*, data: Any) -> set[str]:
    if not isinstance(data, dict):
        return set()
    result: set[str] = set()
    for key in ("dependencies", "devDependencies", "peerDependencies", "scripts"):
        values = data.get(key, {})
        if isinstance(values, dict):
            result.update(normalize_distribution(value=str(name)) for name in values)
            if key == "scripts":
                for command in values.values():
                    if isinstance(command, str):
                        try:
                            tokens = shlex.split(command)
                        except ValueError:
                            continue
                        if tokens:
                            result.add(normalize_distribution(value=Path(tokens[0]).name))
    return result


def _precommit_declarations(*, data: Any) -> set[str]:
    result: set[str] = set()
    if not isinstance(data, dict):
        return result
    repositories = data.get("repos", [])
    if not isinstance(repositories, list):
        return result
    for repository in repositories:
        if not isinstance(repository, dict):
            continue
        repo = repository.get("repo")
        if isinstance(repo, str):
            result.add(normalize_distribution(value=repo.rstrip("/").rsplit("/", 1)[-1]))
        hooks = repository.get("hooks", [])
        if not isinstance(hooks, list):
            continue
        for hook in hooks:
            if not isinstance(hook, dict):
                continue
            for key in ("id", "entry"):
                value = hook.get(key)
                if isinstance(value, str) and value:
                    token = re.split(r"\s+", value, maxsplit=1)[0]
                    result.add(normalize_distribution(value=Path(token).name))
    return result


def _is_declaration_manifest(*, path: Path) -> bool:
    return path.name in {
        "pyproject.toml",
        "package.json",
        "go.mod",
        ".pre-commit-config.yaml",
    } or (path.name.startswith("requirements") and path.suffix in {".in", ".txt"})


def _poetry_declarations(*, data: Any) -> set[str]:
    if not isinstance(data, dict):
        return set()
    tool = data.get("tool", {})
    if not isinstance(tool, dict):
        return set()
    poetry = tool.get("poetry", {})
    if not isinstance(poetry, dict):
        return set()
    result: set[str] = set()
    for key in ("dependencies", "dev-dependencies", "scripts"):
        values = poetry.get(key, {})
        if isinstance(values, dict):
            result.update(
                normalize_distribution(value=str(name))
                for name in values
                if str(name).lower() != "python"
            )
    groups = poetry.get("group", {})
    if isinstance(groups, dict):
        for group in groups.values():
            if not isinstance(group, dict):
                continue
            dependencies = group.get("dependencies", {})
            if isinstance(dependencies, dict):
                result.update(normalize_distribution(value=str(name)) for name in dependencies)
    return result


def _requirements_declarations(*, content: str) -> set[str]:
    result: set[str] = set()
    for line in content.splitlines():
        candidate = line.split("#", 1)[0].strip()
        if not candidate or candidate.startswith(("-", "http:", "https:", "git+")):
            continue
        match = re.match(r"([A-Za-z0-9_.-]+)", candidate)
        if match:
            result.add(normalize_distribution(value=match.group(1)))
    return result


def _beneath(*, path: Path, boundary: Path) -> bool:
    if boundary == Path("."):
        return True
    try:
        path.relative_to(boundary)
    except ValueError:
        return False
    return True
