from __future__ import annotations

from dataclasses import replace

from agentslint.config import ConfigError, Ignore
from agentslint.markdown import extract_references
from agentslint.models import Diagnostic, ReferenceKind, Severity
from agentslint.resolvers.links import resolve_link
from agentslint.resolvers.paths import resolve_path
from agentslint.resolvers.shell import resolve_shell
from agentslint.resolvers.tools import resolve_tool
from agentslint.workspace import Workspace

KNOWN_RULES = frozenset(
    {
        "command-unsupported",
        "creation-parent",
        "dbt-selector",
        "document-anchor",
        "glob-match",
        "go-target",
        "link-target",
        "make-target",
        "npm-script",
        "path-escape",
        "path-exists",
        "python-target",
        "pytest-target",
        "scope-ambiguous",
        "shell-syntax",
        "template-match",
        "template-prefix",
        "tool-declared",
        "unused-ignore",
        "unsupported-template",
    }
)


def check_workspace(*, workspace: Workspace) -> tuple[Diagnostic, ...]:
    _validate_config_references(workspace=workspace)
    diagnostics: list[Diagnostic] = []
    for document in workspace.instruction_files:
        for reference in extract_references(workspace=workspace, document=document):
            if reference.kind in {ReferenceKind.PATH, ReferenceKind.GLOB}:
                diagnostics.extend(resolve_path(reference=reference, workspace=workspace))
            elif reference.kind is ReferenceKind.MARKDOWN_LINK:
                diagnostics.extend(resolve_link(reference=reference, workspace=workspace))
            elif reference.kind is ReferenceKind.SHELL_COMMAND:
                diagnostics.extend(resolve_shell(reference=reference, workspace=workspace))
            elif reference.kind is ReferenceKind.TOOL_NAME:
                diagnostics.extend(resolve_tool(reference=reference, workspace=workspace))

    diagnostics = [_apply_severity(diagnostic=item, workspace=workspace) for item in diagnostics]
    diagnostics = _apply_ignores(diagnostics=diagnostics, workspace=workspace)
    return tuple(sorted(diagnostics, key=Diagnostic.sort_key))


def _validate_config_references(*, workspace: Workspace) -> None:
    unknown_rules = (
        {ignore.rule for ignore in workspace.config.ignores} | set(workspace.config.severity)
    ) - KNOWN_RULES
    if unknown_rules:
        raise ConfigError(f"unknown rule(s): {', '.join(sorted(unknown_rules))}")
    for ignore in workspace.config.ignores:
        if ignore.file not in workspace.existing_paths:
            raise ConfigError(f"ignore names a nonexistent instruction file: {ignore.file}")
    for manifest in workspace.config.dbt_manifests:
        if manifest not in workspace.existing_paths:
            raise ConfigError(f"configured dbt manifest does not exist: {manifest}")


def _apply_severity(*, diagnostic: Diagnostic, workspace: Workspace) -> Diagnostic:
    severity = workspace.config.severity.get(diagnostic.rule)
    return replace(diagnostic, severity=severity) if severity else diagnostic


def _apply_ignores(*, diagnostics: list[Diagnostic], workspace: Workspace) -> list[Diagnostic]:
    remaining = list(diagnostics)
    selected = set(workspace.instruction_files)
    unused: list[Diagnostic] = []
    for ignore in workspace.config.ignores:
        if ignore.file not in selected:
            continue
        matches = [
            diagnostic
            for diagnostic in remaining
            if _matches_ignore(diagnostic=diagnostic, ignore=ignore)
        ]
        if len(matches) > 1:
            raise ConfigError(
                f"ignore for {ignore.file}:{ignore.rule}:{ignore.reference!r} "
                "matches multiple diagnostics; add line"
            )
        if not matches:
            unused.append(
                Diagnostic(
                    document=ignore.file,
                    line=ignore.line or 1,
                    column=None,
                    rule="unused-ignore",
                    severity=Severity.ERROR,
                    message=(f"ignore matches no diagnostic: {ignore.rule} {ignore.reference!r}"),
                    reference=ignore.reference,
                )
            )
            continue
        remaining.remove(matches[0])
    remaining.extend(unused)
    return remaining


def _matches_ignore(*, diagnostic: Diagnostic, ignore: Ignore) -> bool:
    return (
        diagnostic.document == ignore.file
        and diagnostic.rule == ignore.rule
        and diagnostic.reference == ignore.reference
        and (ignore.line is None or diagnostic.line == ignore.line)
    )
