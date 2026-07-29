from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agentslint.models import Diagnostic, Reference, Severity
from agentslint.resolvers.base import diagnostic
from agentslint.resolvers.project import manifest_scopes
from agentslint.workspace import Workspace

SELECTOR_OPTIONS = {"--select", "-s", "--exclude"}
DBT_COMMANDS = {"build", "compile", "list", "ls", "run", "seed", "snapshot", "test"}


@dataclass(frozen=True)
class DbtIndex:
    models: frozenset[str]
    tags: frozenset[str]
    sources: frozenset[str]


def resolve_dbt(
    *, reference: Reference, workspace: Workspace, tokens: list[str]
) -> tuple[Diagnostic, ...]:
    if not any(token in DBT_COMMANDS for token in tokens[1:]):
        return ()
    scopes = manifest_scopes(
        reference=reference, workspace=workspace, manifest_name="dbt_project.yml"
    )
    if not scopes:
        scopes = manifest_scopes(
            reference=reference, workspace=workspace, manifest_name="dbt_project.yaml"
        )
    if len(scopes) > 1:
        return (
            diagnostic(
                reference=reference,
                rule="scope-ambiguous",
                message="dbt command has multiple applicable projects: "
                + ", ".join(scope.as_posix() for scope in scopes),
                severity=Severity.WARNING,
            ),
        )
    if not scopes:
        return (
            diagnostic(
                reference=reference,
                rule="dbt-selector",
                message="no applicable dbt_project.yml exists",
            ),
        )
    selectors = _selectors(tokens=tokens)
    if not selectors:
        return ()
    index = _manifest_index(workspace=workspace) or _source_index(
        workspace=workspace, scope=scopes[0]
    )
    diagnostics: list[Diagnostic] = []
    for selector in selectors:
        if any(character in selector for character in "{}<>"):
            diagnostics.append(
                diagnostic(
                    reference=reference,
                    rule="command-unsupported",
                    message=f"templated dbt selector cannot be resolved statically: {selector}",
                    severity=Severity.WARNING,
                )
            )
            continue
        if _compound(selector=selector):
            diagnostics.append(
                diagnostic(
                    reference=reference,
                    rule="command-unsupported",
                    message=f"compound dbt selector requires manifest mode: {selector}",
                    severity=Severity.WARNING,
                )
            )
            continue
        if not _selector_exists(index=index, selector=selector):
            diagnostics.append(
                diagnostic(
                    reference=reference,
                    rule="dbt-selector",
                    message=f"dbt selector does not resolve: {selector}",
                )
            )
    return tuple(diagnostics)


def _selectors(*, tokens: list[str]) -> tuple[str, ...]:
    result: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in SELECTOR_OPTIONS and index + 1 < len(tokens):
            result.extend(tokens[index + 1].split())
            index += 2
            continue
        if any(token.startswith(option + "=") for option in SELECTOR_OPTIONS):
            result.extend(token.split("=", 1)[1].split())
        index += 1
    return tuple(result)


def _source_index(*, workspace: Workspace, scope: Path) -> DbtIndex:
    project_path = (
        scope / "dbt_project.yml"
        if scope / "dbt_project.yml" in workspace.existing_paths
        else scope / "dbt_project.yaml"
    )
    project = workspace.read_yaml(relative=project_path)
    model_paths = ["models"]
    if isinstance(project, dict) and isinstance(project.get("model-paths"), list):
        model_paths = [value for value in project["model-paths"] if isinstance(value, str)]
    models: set[str] = set()
    tags: set[str] = set()
    sources: set[str] = set()
    for model_path in model_paths:
        root = scope / model_path
        for path in workspace.existing_paths:
            if not _beneath(path=path, root=root):
                continue
            if path.suffix == ".sql":
                models.add(path.stem)
                tags.update(_sql_tags(content=workspace.read_text(relative=path)))
            elif path.suffix in {".yml", ".yaml"}:
                _index_yaml(
                    data=workspace.read_yaml(relative=path),
                    models=models,
                    tags=tags,
                    sources=sources,
                )
    _collect_project_tags(value=project, tags=tags)
    return DbtIndex(frozenset(models), frozenset(tags), frozenset(sources))


def _manifest_index(*, workspace: Workspace) -> DbtIndex | None:
    configured = workspace.config.dbt_manifests
    if not configured:
        return None
    models: set[str] = set()
    tags: set[str] = set()
    sources: set[str] = set()
    for path in configured:
        if path not in workspace.existing_paths:
            continue
        data = workspace.read_json(relative=path)
        for section in ("nodes", "sources"):
            values = data.get(section, {}) if isinstance(data, dict) else {}
            if not isinstance(values, dict):
                continue
            for node in values.values():
                if not isinstance(node, dict):
                    continue
                name = node.get("name")
                if isinstance(name, str):
                    if section == "nodes":
                        models.add(name)
                    else:
                        source_name = node.get("source_name")
                        if isinstance(source_name, str):
                            sources.update({source_name, f"{source_name}.{name}"})
                raw_tags = node.get("tags", [])
                if isinstance(raw_tags, list):
                    tags.update(str(tag) for tag in raw_tags)
    return DbtIndex(frozenset(models), frozenset(tags), frozenset(sources))


def _index_yaml(*, data: Any, models: set[str], tags: set[str], sources: set[str]) -> None:
    if not isinstance(data, dict):
        return
    raw_models = data.get("models", [])
    if isinstance(raw_models, list):
        for model in raw_models:
            if not isinstance(model, dict):
                continue
            name = model.get("name")
            if isinstance(name, str):
                models.add(name)
            raw_tags = model.get("tags")
            if isinstance(raw_tags, list):
                tags.update(str(tag) for tag in raw_tags)
            config = model.get("config")
            if isinstance(config, dict) and isinstance(config.get("tags"), list):
                tags.update(str(tag) for tag in config["tags"])
    raw_sources = data.get("sources", [])
    if isinstance(raw_sources, list):
        for source in raw_sources:
            if not isinstance(source, dict) or not isinstance(source.get("name"), str):
                continue
            source_name = source["name"]
            sources.add(source_name)
            tables = source.get("tables", [])
            if isinstance(tables, list):
                for table in tables:
                    if isinstance(table, dict) and isinstance(table.get("name"), str):
                        sources.add(f"{source_name}.{table['name']}")


def _sql_tags(*, content: str) -> set[str]:
    result: set[str] = set()
    for match in re.finditer(r"tags\s*=\s*\[([^\]]+)\]", content):
        result.update(value for value in re.findall(r"['\"]([^'\"]+)['\"]", match.group(1)))
    return result


def _collect_project_tags(*, value: Any, tags: set[str]) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if key == "+tags":
                if isinstance(child, str):
                    tags.add(child)
                elif isinstance(child, list):
                    tags.update(str(tag) for tag in child)
            else:
                _collect_project_tags(value=child, tags=tags)


def _compound(*, selector: str) -> bool:
    return "," in selector or selector.startswith(("+", "@")) or selector.endswith("+")


def _selector_exists(*, index: DbtIndex, selector: str) -> bool:
    if selector.startswith("tag:"):
        return selector[4:] in index.tags
    if selector.startswith("source:"):
        return selector[7:] in index.sources
    return selector in index.models


def _beneath(*, path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True
