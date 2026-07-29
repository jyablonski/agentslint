from __future__ import annotations

import re
import shlex
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

from agentslint.models import Diagnostic, Reference, ReferenceIntent, ReferenceKind, Severity
from agentslint.resolvers.base import diagnostic
from agentslint.resolvers.paths import resolve_path
from agentslint.resolvers.project import manifest_scopes, normalize_distribution
from agentslint.workspace import Workspace

PYTHON_OPTIONS_WITH_VALUES = {"-W", "-X", "--check-hash-based-pycs"}
UV_OPTIONS_WITH_VALUES = {
    "--directory",
    "--project",
    "--python",
    "--with",
    "--group",
    "--only-group",
    "--package",
}


def resolve_python(
    *, reference: Reference, workspace: Workspace, tokens: list[str]
) -> tuple[Diagnostic, ...]:
    index = 1
    while index < len(tokens):
        token = tokens[index]
        if token == "-m":
            if index + 1 >= len(tokens):
                return (
                    diagnostic(
                        reference=reference,
                        rule="command-unsupported",
                        message="python -m does not name a module",
                        severity=Severity.WARNING,
                    ),
                )
            module = tokens[index + 1]
            if module in {"pytest", "py.test"}:
                from agentslint.resolvers.pytest import resolve_pytest

                return resolve_pytest(
                    reference=reference,
                    workspace=workspace,
                    tokens=[module, *tokens[index + 2 :]],
                )
            return _resolve_module(reference=reference, workspace=workspace, module=module)
        if token in PYTHON_OPTIONS_WITH_VALUES:
            index += 2
            continue
        if token.startswith("-"):
            index += 1
            continue
        path_reference = replace(
            reference,
            kind=ReferenceKind.PATH,
            value=token,
            metadata={"intent": ReferenceIntent.EXISTING.value},
        )
        diagnostics = resolve_path(reference=path_reference, workspace=workspace)
        if diagnostics:
            return tuple(
                replace(item, rule="python-target") if item.severity is Severity.ERROR else item
                for item in diagnostics
            )
        if Path(token).suffix != ".py":
            return (
                diagnostic(
                    reference=reference,
                    rule="python-target",
                    message=f"Python script does not have a .py suffix: {token}",
                ),
            )
        return ()
    return ()


def resolve_uv(
    *, reference: Reference, workspace: Workspace, tokens: list[str]
) -> tuple[Diagnostic, ...]:
    try:
        run_index = tokens.index("run", 1)
    except ValueError:
        return ()
    scopes = list(reference.candidate_scopes)
    before_run = tokens[1:run_index]
    before_index = 0
    while before_index < len(before_run):
        token = before_run[before_index]
        if token in {"--directory", "--project"} and before_index + 1 < len(before_run):
            scopes = [
                _join(scope=scope, value=before_run[before_index + 1])
                for scope in (scopes or [Path(".")])
            ]
            before_index += 2
            continue
        before_index += 2 if token in UV_OPTIONS_WITH_VALUES else 1
    nested: list[str] = []
    index = run_index + 1
    while index < len(tokens):
        token = tokens[index]
        if token in {"--directory", "--project"} and index + 1 < len(tokens):
            scopes = [
                _join(scope=scope, value=tokens[index + 1]) for scope in (scopes or [Path(".")])
            ]
            index += 2
            continue
        if token in UV_OPTIONS_WITH_VALUES and index + 1 < len(tokens):
            index += 2
            continue
        if token.startswith("--") and "=" in token:
            index += 1
            continue
        if token.startswith("-"):
            index += 1
            continue
        nested = tokens[index:]
        break
    if not nested:
        return (
            diagnostic(
                reference=reference,
                rule="command-unsupported",
                message="uv run does not name a command",
                severity=Severity.WARNING,
            ),
        )

    from agentslint.resolvers.shell import resolve_shell

    nested_reference = replace(
        reference,
        value=shlex.join(nested),
        candidate_scopes=tuple(scopes),
    )
    diagnostics = resolve_shell(reference=nested_reference, workspace=workspace)
    if diagnostics or _known_nested_command(executable=nested[0]):
        return diagnostics
    return _resolve_uv_executable(
        reference=nested_reference, workspace=workspace, executable=nested[0]
    )


def python_declarations(*, data: Any) -> tuple[set[str], set[str]]:
    distributions: set[str] = set()
    scripts: set[str] = set()
    if not isinstance(data, dict):
        return distributions, scripts
    project = data.get("project", {})
    if isinstance(project, dict):
        for dependency in project.get("dependencies", []) or []:
            if isinstance(dependency, str):
                distributions.add(_dependency_name(value=dependency))
        optional = project.get("optional-dependencies", {})
        if isinstance(optional, dict):
            for values in optional.values():
                if isinstance(values, list):
                    for dependency in values:
                        if isinstance(dependency, str):
                            distributions.add(_dependency_name(value=dependency))
        raw_scripts = project.get("scripts", {})
        if isinstance(raw_scripts, dict):
            scripts.update(str(name) for name in raw_scripts)
    groups = data.get("dependency-groups", {})
    if isinstance(groups, dict):
        for values in groups.values():
            if isinstance(values, list):
                for dependency in values:
                    if isinstance(dependency, str):
                        distributions.add(_dependency_name(value=dependency))
    return distributions, scripts


def _resolve_module(
    *, reference: Reference, workspace: Workspace, module: str
) -> tuple[Diagnostic, ...]:
    top_level = module.split(".", 1)[0]
    if top_level in sys.stdlib_module_names:
        return ()
    relative_module = Path(*module.split("."))
    local_matches = []
    for scope in reference.candidate_scopes or (reference.document.parent,):
        for prefix in (scope, scope / "src"):
            for suffix in (Path(f"{relative_module}.py"), relative_module / "__init__.py"):
                candidate = prefix / suffix
                if candidate in workspace.existing_paths:
                    local_matches.append(candidate)
    if local_matches:
        return ()

    scopes = manifest_scopes(
        reference=reference, workspace=workspace, manifest_name="pyproject.toml"
    )
    if len(scopes) > 1:
        return (
            diagnostic(
                reference=reference,
                rule="scope-ambiguous",
                message="python module has multiple applicable projects: "
                + ", ".join((scope / "pyproject.toml").as_posix() for scope in scopes),
                severity=Severity.WARNING,
            ),
        )
    if scopes:
        distributions, _ = python_declarations(
            data=workspace.read_toml(relative=scopes[0] / "pyproject.toml")
        )
        expected = normalize_distribution(
            value=workspace.config.tool_aliases.get(top_level, top_level)
        )
        if expected in distributions:
            return ()
    return (
        diagnostic(
            reference=reference,
            rule="python-target",
            message=f"Python module cannot be resolved locally or from dependencies: {module}",
        ),
    )


def _resolve_uv_executable(
    *, reference: Reference, workspace: Workspace, executable: str
) -> tuple[Diagnostic, ...]:
    scopes = manifest_scopes(
        reference=reference, workspace=workspace, manifest_name="pyproject.toml"
    )
    if len(scopes) > 1:
        return (
            diagnostic(
                reference=reference,
                rule="scope-ambiguous",
                message="uv command has multiple applicable Python projects: "
                + ", ".join((scope / "pyproject.toml").as_posix() for scope in scopes),
                severity=Severity.WARNING,
            ),
        )
    if not scopes:
        return (
            diagnostic(
                reference=reference,
                rule="python-target",
                message="no applicable pyproject.toml exists",
            ),
        )
    distributions, scripts = python_declarations(
        data=workspace.read_toml(relative=scopes[0] / "pyproject.toml")
    )
    expected = normalize_distribution(
        value=workspace.config.tool_aliases.get(executable, executable)
    )
    if executable in scripts or expected in distributions:
        return ()
    return (
        diagnostic(
            reference=reference,
            rule="python-target",
            message=f"uv executable is not declared by the applicable project: {executable}",
        ),
    )


def _dependency_name(*, value: str) -> str:
    match = re.match(r"\s*([A-Za-z0-9_.-]+)", value)
    return normalize_distribution(value=match.group(1)) if match else value


def _known_nested_command(*, executable: str) -> bool:
    return (
        executable
        in {
            "make",
            "npm",
            "python",
            "python3",
            "pytest",
            "py.test",
            "uv",
            "go",
            "dbt",
        }
        or "/" in executable
    )


def _join(*, scope: Path, value: str) -> Path:
    clean = value.removeprefix("./")
    return Path(clean) if scope == Path(".") else scope / clean
