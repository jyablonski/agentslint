from __future__ import annotations

import os
import re
import shlex
from dataclasses import replace
from pathlib import Path

from agentslint.models import Diagnostic, Reference, ReferenceIntent, ReferenceKind, Severity
from agentslint.resolvers.base import diagnostic
from agentslint.resolvers.dbt import resolve_dbt
from agentslint.resolvers.go import resolve_go
from agentslint.resolvers.make import resolve_make
from agentslint.resolvers.npm import resolve_npm, resolve_pnpm
from agentslint.resolvers.paths import resolve_path
from agentslint.resolvers.pytest import resolve_pytest
from agentslint.resolvers.python import resolve_python, resolve_uv
from agentslint.workspace import Workspace

ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
DYNAMIC_RE = re.compile(r"\$\(|`|\$\{|<<")
PLACEHOLDER_RE = re.compile(r"<[A-Za-z_][^>]*>|\{[A-Za-z_][^}]*\}")
CONTROL = {"&&", "||", ";", "|", "&"}
REDIRECTS = {">", ">>", "<", "<<", ">&", "<&", "&>", "&>>", "<>", ">|"}
UNSUPPORTED_PACKAGE_MANAGERS = {"bun", "npx", "yarn"}


def resolve_shell(*, reference: Reference, workspace: Workspace) -> tuple[Diagnostic, ...]:
    diagnostics: list[Diagnostic] = []
    if DYNAMIC_RE.search(_without_shell_comment(command=reference.value)):
        diagnostics.append(
            diagnostic(
                reference=reference,
                rule="command-unsupported",
                message="command contains dynamic shell syntax; validated only static portions",
                severity=Severity.WARNING,
            )
        )
    if PLACEHOLDER_RE.search(reference.value):
        diagnostics.append(
            diagnostic(
                reference=reference,
                rule="command-unsupported",
                message="command contains placeholders; validated only static portions",
                severity=Severity.WARNING,
            )
        )
    try:
        segments = _segments(command=reference.value)
    except ValueError as exc:
        return (
            diagnostic(
                reference=reference,
                rule="shell-syntax",
                message=f"cannot tokenize shell command: {exc}",
                severity=Severity.WARNING,
            ),
        )

    scopes = reference.candidate_scopes
    for segment in segments:
        segment = _unwrap(tokens=segment)
        if not segment:
            continue
        if segment[0] == "cd":
            cd_diagnostics, new_scopes = _resolve_cd(
                reference=reference, workspace=workspace, tokens=segment, scopes=scopes
            )
            diagnostics.extend(cd_diagnostics)
            if not cd_diagnostics:
                scopes = new_scopes
            continue
        scoped_reference = replace(reference, candidate_scopes=scopes, value=shlex.join(segment))
        diagnostics.extend(
            _dispatch(reference=scoped_reference, workspace=workspace, tokens=segment)
        )

    if reference.metadata.get("intent") == ReferenceIntent.PROHIBITED.value:
        diagnostics = [
            replace(item, severity=Severity.WARNING) if item.severity is Severity.ERROR else item
            for item in diagnostics
        ]
    return tuple(diagnostics)


def _without_shell_comment(*, command: str) -> str:
    quote: str | None = None
    escaped = False
    for index, character in enumerate(command):
        if escaped:
            escaped = False
            continue
        if character == "\\" and quote != "'":
            escaped = True
            continue
        if character in {"'", '"'}:
            if quote == character:
                quote = None
            elif quote is None:
                quote = character
            continue
        if (
            character == "#"
            and quote is None
            and (index == 0 or command[index - 1].isspace() or command[index - 1] in ";&|<>")
        ):
            return command[:index]
    return command


def _segments(*, command: str) -> tuple[list[str], ...]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=";&|<>")
    lexer.whitespace_split = True
    lexer.commenters = "#"
    tokens = list(lexer)
    result: list[list[str]] = [[]]
    for token in tokens:
        if token in CONTROL:
            if result[-1]:
                result.append([])
            continue
        result[-1].append(token)
    return tuple(segment for segment in result if segment)


def _unwrap(*, tokens: list[str]) -> list[str]:
    result = list(tokens)
    while result and ASSIGNMENT_RE.match(result[0]):
        result.pop(0)
    if result and result[0] in {"command", "env"}:
        result.pop(0)
        while result and (result[0].startswith("-") or ASSIGNMENT_RE.match(result[0])):
            result.pop(0)
    return _without_redirects(tokens=result)


def _without_redirects(*, tokens: list[str]) -> list[str]:
    result: list[str] = []
    skip = False
    for token in tokens:
        if skip:
            skip = False
            continue
        if token in REDIRECTS:
            if result and result[-1].isdigit():
                result.pop()
            skip = True
            continue
        result.append(token)
    return result


def _resolve_cd(
    *,
    reference: Reference,
    workspace: Workspace,
    tokens: list[str],
    scopes: tuple[Path, ...],
) -> tuple[tuple[Diagnostic, ...], tuple[Path, ...]]:
    if len(tokens) != 2 or tokens[1].startswith(("$", "~", "-")):
        return (
            (
                diagnostic(
                    reference=reference,
                    rule="command-unsupported",
                    message=f"cannot resolve working-directory change: {shlex.join(tokens)}",
                    severity=Severity.WARNING,
                ),
            ),
            scopes,
        )
    candidate_scopes = scopes or (reference.document.parent,)
    cleaned = tokens[1].removeprefix("./")
    first = cleaned.split("/", 1)[0]
    if not tokens[1].startswith("./") and first in workspace.top_level_names:
        candidate_scopes = tuple(dict.fromkeys((*candidate_scopes, Path("."))))
    path_reference = replace(
        reference,
        kind=ReferenceKind.PATH,
        value=tokens[1] + "/",
        candidate_scopes=candidate_scopes,
        metadata={"intent": ReferenceIntent.EXISTING.value},
    )
    path_diagnostics = resolve_path(reference=path_reference, workspace=workspace)
    new_scopes = tuple(
        candidate
        for scope in candidate_scopes
        if (candidate := (Path(cleaned) if scope == Path(".") else scope / cleaned))
        in workspace.existing_paths
    )
    return path_diagnostics, new_scopes


def _dispatch(
    *, reference: Reference, workspace: Workspace, tokens: list[str]
) -> tuple[Diagnostic, ...]:
    executable = tokens[0]
    if executable == "make":
        return resolve_make(reference=reference, workspace=workspace, tokens=tokens)
    if executable == "npm":
        return resolve_npm(reference=reference, workspace=workspace, tokens=tokens)
    if executable == "pnpm":
        return resolve_pnpm(reference=reference, workspace=workspace, tokens=tokens)
    if executable == "poetry":
        return _resolve_poetry(reference=reference, workspace=workspace, tokens=tokens)
    if executable in {"python", "python3"} or re.fullmatch(r"python3\.\d+", executable):
        return resolve_python(reference=reference, workspace=workspace, tokens=tokens)
    if executable in {"pytest", "py.test"}:
        return resolve_pytest(reference=reference, workspace=workspace, tokens=tokens)
    if executable == "uv":
        return resolve_uv(reference=reference, workspace=workspace, tokens=tokens)
    if executable == "go" and len(tokens) > 1 and tokens[1] == "test":
        return resolve_go(reference=reference, workspace=workspace, tokens=tokens)
    if executable == "dbt":
        return resolve_dbt(reference=reference, workspace=workspace, tokens=tokens)
    if executable in UNSUPPORTED_PACKAGE_MANAGERS:
        return (
            diagnostic(
                reference=reference,
                rule="command-unsupported",
                message=f"{executable} commands are not statically validated",
                severity=Severity.WARNING,
            ),
        )
    if "/" in executable:
        return _resolve_direct_script(
            reference=reference, workspace=workspace, executable=executable
        )
    return ()


def _resolve_poetry(
    *,
    reference: Reference,
    workspace: Workspace,
    tokens: list[str],
) -> tuple[Diagnostic, ...]:
    try:
        run_index = tokens.index("run", 1)
    except ValueError:
        return ()
    scopes = list(reference.candidate_scopes)
    index = 1
    while index < run_index:
        if tokens[index] in {"-C", "--directory"} and index + 1 < run_index:
            directory = tokens[index + 1].removeprefix("./")
            scopes = [
                Path(directory) if scope == Path(".") else scope / directory
                for scope in (scopes or [Path(".")])
            ]
            index += 2
            continue
        index += 1
    nested = tokens[run_index + 1 :]
    if not nested:
        return (
            diagnostic(
                reference=reference,
                rule="command-unsupported",
                message="poetry run does not name a command",
                severity=Severity.WARNING,
            ),
        )
    return resolve_shell(
        reference=replace(
            reference,
            value=shlex.join(nested),
            candidate_scopes=tuple(scopes),
        ),
        workspace=workspace,
    )


def _resolve_direct_script(
    *, reference: Reference, workspace: Workspace, executable: str
) -> tuple[Diagnostic, ...]:
    if executable.startswith("/"):
        return (
            diagnostic(
                reference=reference,
                rule="command-unsupported",
                message=f"environment-specific absolute executable is not validated: {executable}",
                severity=Severity.WARNING,
            ),
        )
    path_reference = replace(
        reference,
        kind=ReferenceKind.PATH,
        value=executable,
        metadata={"intent": ReferenceIntent.EXISTING.value},
    )
    path_diagnostics = resolve_path(reference=path_reference, workspace=workspace)
    if path_diagnostics and reference.document.parent != Path("."):
        root_reference = replace(path_reference, candidate_scopes=(Path("."),))
        root_diagnostics = resolve_path(reference=root_reference, workspace=workspace)
        if not root_diagnostics:
            path_diagnostics = ()
            path_reference = root_reference
    if path_diagnostics:
        return path_diagnostics
    for scope in path_reference.candidate_scopes or (reference.document.parent,):
        relative = (
            Path(executable.removeprefix("./"))
            if scope == Path(".")
            else scope / executable.removeprefix("./")
        )
        absolute = workspace.absolute(relative=relative)
        if absolute.is_file() and not os.access(absolute, os.X_OK):
            return (
                diagnostic(
                    reference=reference,
                    rule="path-exists",
                    message=f"script is not executable: {executable}",
                ),
            )
    return ()
