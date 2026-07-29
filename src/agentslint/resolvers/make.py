from __future__ import annotations

import re
from pathlib import Path

from agentslint.models import Diagnostic, Reference, Severity
from agentslint.resolvers.base import diagnostic
from agentslint.resolvers.project import scope_paths
from agentslint.workspace import Workspace

TARGET_RE = re.compile(r"^([^#\s][^:=]*?)::?(?:\s|$)")
INCLUDE_RE = re.compile(r"^\s*-?include\s+(.+)$")


def resolve_make(
    *, reference: Reference, workspace: Workspace, tokens: list[str]
) -> tuple[Diagnostic, ...]:
    scopes = list(scope_paths(reference=reference))
    targets: list[str] = []
    explicit_makefiles: list[Path] = []
    index = 1
    while index < len(tokens):
        token = tokens[index]
        if token in {"-C", "--directory"} and index + 1 < len(tokens):
            scopes = [_join(scope=scope, value=tokens[index + 1]) for scope in scopes]
            index += 2
            continue
        if token in {"-f", "--file", "--makefile"} and index + 1 < len(tokens):
            explicit_makefiles.extend(
                _join(scope=scope, value=tokens[index + 1]) for scope in scopes
            )
            index += 2
            continue
        if token.startswith(("--file=", "--makefile=")):
            explicit_makefiles.extend(
                _join(scope=scope, value=token.split("=", 1)[1]) for scope in scopes
            )
            index += 1
            continue
        if token.startswith("--directory="):
            scopes = [_join(scope=scope, value=token.split("=", 1)[1]) for scope in scopes]
        elif not token.startswith("-") and "=" not in token:
            targets.append(token)
        index += 1

    makefiles = [path for path in explicit_makefiles if path in workspace.existing_paths]
    if explicit_makefiles and not makefiles:
        return (
            diagnostic(
                reference=reference,
                rule="make-target",
                message="explicit Makefile does not exist: "
                + ", ".join(path.as_posix() for path in explicit_makefiles),
            ),
        )
    if not explicit_makefiles:
        for scope in scopes:
            for name in ("GNUmakefile", "makefile", "Makefile"):
                candidate = scope / name if scope != Path(".") else Path(name)
                if candidate in workspace.existing_paths:
                    makefiles.append(candidate)
                    break
    if not makefiles and reference.document.parent != Path("."):
        for name in ("GNUmakefile", "makefile", "Makefile"):
            candidate = Path(name)
            if candidate in workspace.existing_paths:
                makefiles.append(candidate)
                break
    makefiles = list(dict.fromkeys(makefiles))
    if len(makefiles) > 1:
        return (
            diagnostic(
                reference=reference,
                rule="scope-ambiguous",
                message="make command has multiple applicable Makefiles: "
                + ", ".join(path.as_posix() for path in makefiles),
                severity=Severity.WARNING,
            ),
        )
    if not makefiles:
        return (
            diagnostic(
                reference=reference, rule="make-target", message="no applicable Makefile exists"
            ),
        )
    if not targets:
        return ()
    known = _make_targets(workspace=workspace, makefile=makefiles[0], visited=set())
    missing = [target for target in targets if target not in known]
    return tuple(
        diagnostic(
            reference=reference, rule="make-target", message=f"Make target does not exist: {target}"
        )
        for target in missing
    )


def _make_targets(*, workspace: Workspace, makefile: Path, visited: set[Path]) -> set[str]:
    if makefile in visited:
        return set()
    visited.add(makefile)
    result: set[str] = set()
    for line in workspace.read_text(relative=makefile).splitlines():
        match = TARGET_RE.match(line)
        if match:
            for target in match.group(1).split():
                if "%" not in target and not target.startswith("."):
                    result.add(target)
            if match.group(1).strip() == ".PHONY":
                result.update(line.split(":", 1)[1].split())
        include = INCLUDE_RE.match(line)
        if include:
            for value in include.group(1).split():
                if "$" in value or any(character in value for character in "*?["):
                    continue
                child = makefile.parent / value
                if child in workspace.existing_paths:
                    result.update(
                        _make_targets(workspace=workspace, makefile=child, visited=visited)
                    )
    return result


def _join(*, scope: Path, value: str) -> Path:
    clean = value.removeprefix("./")
    return Path(clean) if scope == Path(".") else scope / clean
