from __future__ import annotations

import re
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath

from agentslint.config import ConfigError
from agentslint.models import Diagnostic, Reference, ReferenceIntent, Severity
from agentslint.resolvers.base import diagnostic, one_or_ambiguous
from agentslint.workspace import Workspace

TEMPLATE_RE = re.compile(r"<([A-Za-z_][^>]*)>|\{([A-Za-z_][^}]*)\}")


def resolve_path(*, reference: Reference, workspace: Workspace) -> tuple[Diagnostic, ...]:
    raw = _clean(value=reference.value)
    if not raw:
        return ()
    intent = ReferenceIntent(reference.metadata.get("intent", ReferenceIntent.EXISTING.value))
    if TEMPLATE_RE.search(raw) or any(character in raw for character in "<>{}"):
        return _resolve_template(reference=reference, workspace=workspace, raw=raw, intent=intent)
    if reference.kind.value == "glob" or _has_glob(value=raw):
        return _resolve_glob(reference=reference, workspace=workspace, raw=raw)
    if intent is ReferenceIntent.CREATION:
        return _resolve_creation(reference=reference, workspace=workspace, raw=raw)

    matches: list[str] = []
    escaped = False
    for candidate in _candidate_paths(reference=reference, raw=raw):
        try:
            absolute = workspace.absolute(relative=candidate)
        except ConfigError:
            escaped = True
            continue
        if candidate in workspace.existing_paths and absolute.exists():
            if raw.endswith("/") and not absolute.is_dir():
                continue
            matches.append(candidate.as_posix())
    if escaped:
        return (
            diagnostic(
                reference=reference, rule="path-escape", message=f"path escapes repository: {raw}"
            ),
        )
    ambiguity = one_or_ambiguous(reference=reference, matches=matches, noun="path")
    if ambiguity:
        return (ambiguity,)
    if matches:
        return ()
    if "/" not in raw:
        basename_matches = [
            path
            for path in workspace.existing_paths
            if path.name == raw and _beneath(path=path, scope=reference.document.parent)
        ]
        if len(basename_matches) == 1:
            return ()
        if len(basename_matches) > 1:
            return (
                diagnostic(
                    reference=reference,
                    rule="scope-ambiguous",
                    message="basename resolves in multiple scopes: "
                    + ", ".join(path.as_posix() for path in sorted(basename_matches)),
                    severity=Severity.WARNING,
                ),
            )
    return (
        diagnostic(reference=reference, rule="path-exists", message=f"path does not exist: {raw}"),
    )


def _resolve_creation(
    *, reference: Reference, workspace: Workspace, raw: str
) -> tuple[Diagnostic, ...]:
    parents = []
    for candidate in _candidate_paths(reference=reference, raw=raw):
        parent = candidate.parent
        if parent == Path(".") or parent in workspace.existing_paths:
            parents.append(parent.as_posix())
    ambiguity = one_or_ambiguous(reference=reference, matches=parents, noun="creation parent")
    if ambiguity:
        return (ambiguity,)
    if parents:
        return ()
    return (
        diagnostic(
            reference=reference,
            rule="creation-parent",
            message=f"creation parent does not exist: {PurePosixPath(raw).parent}",
        ),
    )


def _resolve_glob(
    *, reference: Reference, workspace: Workspace, raw: str
) -> tuple[Diagnostic, ...]:
    matches: list[str] = []
    scopes: set[str] = set()
    for candidate in _candidate_paths(reference=reference, raw=raw):
        pattern = candidate.as_posix()
        if "/" not in raw:
            scope = candidate.parent
            current = [
                path.as_posix()
                for path in workspace.existing_paths
                if _beneath(path=path, scope=scope) and fnmatchcase(path.name, raw)
            ]
        else:
            current = [
                path.as_posix()
                for path in workspace.existing_paths
                if fnmatchcase(path.as_posix(), pattern)
            ]
        if current:
            matches.extend(current)
            scopes.add(candidate.parent.as_posix())
    if len(scopes) > 1:
        return (
            diagnostic(
                reference=reference,
                rule="scope-ambiguous",
                message=f"glob matches in multiple scopes: {', '.join(sorted(scopes))}",
                severity=Severity.WARNING,
            ),
        )
    if matches:
        return ()
    return (
        diagnostic(
            reference=reference, rule="glob-match", message=f"glob matches no tracked paths: {raw}"
        ),
    )


def _resolve_template(
    *,
    reference: Reference,
    workspace: Workspace,
    raw: str,
    intent: ReferenceIntent,
) -> tuple[Diagnostic, ...]:
    if raw.count("<") != raw.count(">") or raw.count("{") != raw.count("}"):
        return (
            diagnostic(
                reference=reference,
                rule="unsupported-template",
                message=f"cannot interpret path template: {raw}",
                severity=Severity.WARNING,
            ),
        )
    literal_before_placeholder = TEMPLATE_RE.split(raw, maxsplit=1)[0]
    prefix = (
        literal_before_placeholder.rsplit("/", 1)[0] if "/" in literal_before_placeholder else ""
    )
    if prefix:
        prefix_ref = Reference(
            document=reference.document,
            line=reference.line,
            column=reference.column,
            kind=reference.kind,
            value=prefix + "/",
            candidate_scopes=reference.candidate_scopes,
            metadata={"intent": ReferenceIntent.EXISTING.value},
        )
        prefix_diagnostics = resolve_path(reference=prefix_ref, workspace=workspace)
        if prefix_diagnostics:
            return tuple(
                diagnostic(
                    reference=reference,
                    rule="template-prefix",
                    message=f"template prefix does not exist: {prefix}",
                )
                for _ in prefix_diagnostics[:1]
            )
    if intent is ReferenceIntent.CREATION:
        return ()
    pattern = TEMPLATE_RE.sub("*", raw)
    if "/" not in raw:
        scopes = reference.candidate_scopes or (reference.document.parent,)
        if any(
            _beneath(path=path, scope=scope) and fnmatchcase(path.name, pattern)
            for scope in scopes
            for path in workspace.existing_paths
        ):
            return ()
    for candidate in _candidate_paths(reference=reference, raw=pattern):
        if any(
            fnmatchcase(path.as_posix(), candidate.as_posix()) for path in workspace.existing_paths
        ):
            return ()
    return (
        diagnostic(
            reference=reference,
            rule="template-match",
            message=f"established path template has no tracked example: {raw}",
        ),
    )


def _candidate_paths(*, reference: Reference, raw: str) -> tuple[Path, ...]:
    normalized = raw.removeprefix("./").rstrip("/")
    if normalized.startswith("/"):
        normalized = normalized[1:]
    scopes = reference.candidate_scopes or (reference.document.parent,)
    return tuple(
        dict.fromkeys(
            Path(normalized) if scope == Path(".") else scope / normalized for scope in scopes
        )
    )


def _clean(*, value: str) -> str:
    return value.strip().strip("`").rstrip(".,:;")


def _has_glob(*, value: str) -> bool:
    return "*" in value or "?" in value or ("[" in value and "[..." not in value)


def _beneath(*, path: Path, scope: Path) -> bool:
    if scope == Path("."):
        return True
    try:
        path.relative_to(scope)
    except ValueError:
        return False
    return True
