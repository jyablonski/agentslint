from __future__ import annotations

import ast
from dataclasses import replace
from pathlib import Path

from agentslint.models import Diagnostic, Reference, ReferenceIntent, ReferenceKind, Severity
from agentslint.resolvers.base import diagnostic
from agentslint.resolvers.paths import resolve_path
from agentslint.workspace import Workspace

OPTIONS_WITH_VALUES = {
    "-c",
    "-k",
    "-m",
    "--basetemp",
    "--capture",
    "--confcutdir",
    "--deselect",
    "--ignore",
    "--ignore-glob",
    "--import-mode",
    "--junitxml",
    "--maxfail",
    "--rootdir",
    "--tb",
}


def resolve_pytest(
    *, reference: Reference, workspace: Workspace, tokens: list[str]
) -> tuple[Diagnostic, ...]:
    targets = _targets(tokens=tokens[1:])
    diagnostics: list[Diagnostic] = []
    for target in targets:
        diagnostics.extend(_resolve_target(reference=reference, workspace=workspace, target=target))
    return tuple(diagnostics)


def _targets(*, tokens: list[str]) -> tuple[str, ...]:
    result: list[str] = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in OPTIONS_WITH_VALUES:
            index += 2
            continue
        if token.startswith("-"):
            index += 1
            continue
        result.append(token)
        index += 1
    return tuple(result)


def _resolve_target(
    *, reference: Reference, workspace: Workspace, target: str
) -> tuple[Diagnostic, ...]:
    parts = target.split("::")
    raw_path = parts[0]
    path_reference = replace(
        reference,
        kind=ReferenceKind.GLOB
        if any(character in raw_path for character in "*?[")
        else ReferenceKind.PATH,
        value=raw_path,
        metadata={"intent": ReferenceIntent.EXISTING.value},
    )
    path_diagnostics = resolve_path(reference=path_reference, workspace=workspace)
    if path_diagnostics:
        return tuple(
            replace(item, rule="pytest-target") if item.severity is Severity.ERROR else item
            for item in path_diagnostics
        )
    if len(parts) == 1 or any(character in raw_path for character in "*?["):
        return ()

    matches = _matching_files(reference=reference, workspace=workspace, raw_path=raw_path)
    if len(matches) != 1:
        return (
            diagnostic(
                reference=reference,
                rule="scope-ambiguous",
                message=f"pytest target file resolves in multiple scopes: {raw_path}",
                severity=Severity.WARNING,
            ),
        )
    file_path = matches[0]
    try:
        tree = ast.parse(workspace.read_text(relative=file_path), filename=file_path.as_posix())
    except SyntaxError as exc:
        return (
            diagnostic(
                reference=reference,
                rule="pytest-target",
                message=f"cannot parse pytest target file {file_path}: {exc.msg}",
                severity=Severity.WARNING,
            ),
        )
    current: ast.AST = tree
    for raw_node in parts[1:]:
        node_name = raw_node.split("[", 1)[0]
        body = getattr(current, "body", ())
        found = next(
            (
                node
                for node in body
                if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
                and node.name == node_name
            ),
            None,
        )
        if found is None:
            return (
                diagnostic(
                    reference=reference,
                    rule="pytest-target",
                    message=f"pytest node does not exist in {file_path}: {node_name}",
                ),
            )
        current = found
    return ()


def _matching_files(
    *, reference: Reference, workspace: Workspace, raw_path: str
) -> tuple[Path, ...]:
    result = []
    for scope in reference.candidate_scopes or (reference.document.parent,):
        candidate = (
            Path(raw_path.removeprefix("./"))
            if scope == Path(".")
            else scope / raw_path.removeprefix("./")
        )
        if candidate in workspace.existing_paths:
            result.append(candidate)
    return tuple(dict.fromkeys(result))
