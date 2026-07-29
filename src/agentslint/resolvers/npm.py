from __future__ import annotations

from pathlib import Path

from agentslint.models import Diagnostic, Reference, Severity
from agentslint.resolvers.base import diagnostic
from agentslint.resolvers.project import manifest_scopes
from agentslint.workspace import Workspace

LIFECYCLE = {"test", "start", "stop", "restart"}
RUN_COMMANDS = {"run", "run-script"}


def resolve_npm(
    *, reference: Reference, workspace: Workspace, tokens: list[str]
) -> tuple[Diagnostic, ...]:
    scoped_reference, arguments, option_diagnostics = _project_options(
        reference=reference,
        workspace=workspace,
        tokens=tokens[1:],
        directory_options={"--prefix"},
        workspace_options={"-w", "--workspace"},
        manager="npm",
    )
    if option_diagnostics:
        return option_diagnostics
    command, script = _script_command(arguments=arguments, allow_direct=False)
    if command not in {*RUN_COMMANDS, *LIFECYCLE}:
        return ()
    if not script:
        return (
            diagnostic(
                reference=reference,
                rule="command-unsupported",
                message=f"npm {command or 'run'} does not name a script",
                severity=Severity.WARNING,
            ),
        )
    return _resolve_script(
        reference=reference,
        scoped_reference=scoped_reference,
        workspace=workspace,
        manager="npm",
        script=script,
    )


def resolve_pnpm(
    *, reference: Reference, workspace: Workspace, tokens: list[str]
) -> tuple[Diagnostic, ...]:
    scoped_reference, arguments, option_diagnostics = _project_options(
        reference=reference,
        workspace=workspace,
        tokens=tokens[1:],
        directory_options={"-C", "--dir"},
        workspace_options={"-F", "--filter"},
        manager="pnpm",
    )
    if option_diagnostics:
        return option_diagnostics
    command, script = _script_command(arguments=arguments, allow_direct=True)
    if command in {"install", "add", "remove", "update", "create", "list"}:
        return ()
    if command in {"dlx", "exec"}:
        return (
            diagnostic(
                reference=reference,
                rule="command-unsupported",
                message=f"pnpm {command} command targets are not statically validated",
                severity=Severity.WARNING,
            ),
        )
    if command is None:
        return ()
    if command not in {*RUN_COMMANDS, *LIFECYCLE}:
        return _resolve_pnpm_direct(
            reference=reference,
            scoped_reference=scoped_reference,
            workspace=workspace,
            command=command,
        )
    if command in RUN_COMMANDS and not script:
        return (
            diagnostic(
                reference=reference,
                rule="command-unsupported",
                message=f"pnpm {command} does not name a script",
                severity=Severity.WARNING,
            ),
        )
    if script is None:
        return (
            diagnostic(
                reference=reference,
                rule="command-unsupported",
                message=f"pnpm command is not statically validated: {command}",
                severity=Severity.WARNING,
            ),
        )
    return _resolve_script(
        reference=reference,
        scoped_reference=scoped_reference,
        workspace=workspace,
        manager="pnpm",
        script=script,
    )


def _resolve_pnpm_direct(
    *,
    reference: Reference,
    scoped_reference: Reference,
    workspace: Workspace,
    command: str,
) -> tuple[Diagnostic, ...]:
    scopes = manifest_scopes(
        reference=scoped_reference,
        workspace=workspace,
        manifest_name="package.json",
    )
    if len(scopes) != 1:
        return _resolve_script(
            reference=reference,
            scoped_reference=scoped_reference,
            workspace=workspace,
            manager="pnpm",
            script=command,
        )
    manifest = scopes[0] / "package.json"
    data = workspace.read_json(relative=manifest)
    if not isinstance(data, dict):
        return _resolve_script(
            reference=reference,
            scoped_reference=scoped_reference,
            workspace=workspace,
            manager="pnpm",
            script=command,
        )
    scripts = data.get("scripts", {})
    if isinstance(scripts, dict) and command in scripts:
        return ()
    declarations = {
        str(name).lower()
        for key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies")
        for name in (data.get(key, {}) if isinstance(data.get(key, {}), dict) else {})
    }
    command_name = command.lower()
    if any(command_name in {name, name.rsplit("/", 1)[-1]} for name in declarations):
        return (
            diagnostic(
                reference=reference,
                rule="command-unsupported",
                message=f"pnpm executable arguments are not statically validated: {command}",
                severity=Severity.WARNING,
            ),
        )
    return (
        diagnostic(
            reference=reference,
            rule="npm-script",
            message=f"pnpm script or executable does not exist in {manifest}: {command}",
        ),
    )


def _resolve_script(
    *,
    reference: Reference,
    scoped_reference: Reference,
    workspace: Workspace,
    manager: str,
    script: str,
) -> tuple[Diagnostic, ...]:
    scopes = manifest_scopes(
        reference=scoped_reference, workspace=workspace, manifest_name="package.json"
    )
    if len(scopes) > 1:
        return (
            diagnostic(
                reference=reference,
                rule="scope-ambiguous",
                message=f"{manager} command has multiple applicable package.json files: "
                + ", ".join((scope / "package.json").as_posix() for scope in scopes),
                severity=Severity.WARNING,
            ),
        )
    if not scopes:
        message = "no applicable package.json exists"
        if manager != "npm":
            message += f" for {manager}"
        return (
            diagnostic(
                reference=reference,
                rule="npm-script",
                message=message,
            ),
        )
    manifest = scopes[0] / "package.json"
    data = workspace.read_json(relative=manifest)
    scripts = data.get("scripts", {}) if isinstance(data, dict) else {}
    if not isinstance(scripts, dict) or script not in scripts:
        return (
            diagnostic(
                reference=reference,
                rule="npm-script",
                message=f"{manager} script does not exist in {manifest}: {script}",
            ),
        )
    return ()


def _project_options(
    *,
    reference: Reference,
    workspace: Workspace,
    tokens: list[str],
    directory_options: set[str],
    workspace_options: set[str],
    manager: str,
) -> tuple[Reference, list[str], tuple[Diagnostic, ...]]:
    bases = reference.candidate_scopes or (reference.document.parent,)
    arguments: list[str] = []
    workspace_selector: str | None = None
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token in directory_options and index + 1 < len(tokens):
            bases = tuple(_join(scope=base, value=tokens[index + 1]) for base in bases)
            index += 2
            continue
        directory_match = next(
            (option for option in directory_options if token.startswith(option + "=")),
            None,
        )
        if directory_match:
            value = token.split("=", 1)[1]
            bases = tuple(_join(scope=base, value=value) for base in bases)
            index += 1
            continue
        if token in workspace_options and index + 1 < len(tokens):
            workspace_selector = tokens[index + 1]
            index += 2
            continue
        workspace_match = next(
            (option for option in workspace_options if token.startswith(option + "=")),
            None,
        )
        if workspace_match:
            workspace_selector = token.split("=", 1)[1]
            index += 1
            continue
        arguments.append(token)
        index += 1

    scoped_reference = _replace_scopes(reference=reference, scopes=bases)
    if workspace_selector is None:
        return scoped_reference, arguments, ()
    if any(character in workspace_selector for character in "<>{}*?["):
        return (
            scoped_reference,
            arguments,
            (
                diagnostic(
                    reference=reference,
                    rule="command-unsupported",
                    message=f"cannot resolve dynamic {manager} workspace selector: "
                    f"{workspace_selector}",
                    severity=Severity.WARNING,
                ),
            ),
        )
    workspace_scopes = _workspace_scopes(
        workspace=workspace,
        bases=bases,
        selector=workspace_selector,
    )
    if len(workspace_scopes) > 1:
        return (
            scoped_reference,
            arguments,
            (
                diagnostic(
                    reference=reference,
                    rule="scope-ambiguous",
                    message=f"{manager} workspace resolves to multiple package.json files: "
                    + ", ".join((scope / "package.json").as_posix() for scope in workspace_scopes),
                    severity=Severity.WARNING,
                ),
            ),
        )
    if not workspace_scopes:
        return (
            scoped_reference,
            arguments,
            (
                diagnostic(
                    reference=reference,
                    rule="npm-script",
                    message=f"{manager} workspace does not exist: {workspace_selector}",
                ),
            ),
        )
    return _replace_scopes(reference=reference, scopes=workspace_scopes), arguments, ()


def _script_command(*, arguments: list[str], allow_direct: bool) -> tuple[str | None, str | None]:
    meaningful = [token for token in arguments if not token.startswith("-")]
    if not meaningful:
        return None, None
    command = meaningful[0]
    if command in RUN_COMMANDS:
        return command, meaningful[1] if len(meaningful) > 1 else None
    if command in LIFECYCLE:
        return command, command
    return command, command if allow_direct else None


def _workspace_scopes(
    *,
    workspace: Workspace,
    bases: tuple[Path, ...],
    selector: str,
) -> tuple[Path, ...]:
    result: list[Path] = []
    for base in bases:
        direct = _join(scope=base, value=selector)
        if direct / "package.json" in workspace.existing_paths:
            result.append(direct)
        for manifest in workspace.manifests_named(name="package.json"):
            try:
                manifest.relative_to(base)
            except ValueError:
                continue
            data = workspace.read_json(relative=manifest)
            if isinstance(data, dict) and data.get("name") == selector:
                result.append(manifest.parent)
    return tuple(dict.fromkeys(result))


def _replace_scopes(*, reference: Reference, scopes: tuple[Path, ...]) -> Reference:
    return Reference(
        document=reference.document,
        line=reference.line,
        column=reference.column,
        kind=reference.kind,
        value=reference.value,
        candidate_scopes=scopes,
        metadata=reference.metadata,
    )


def _join(*, scope: Path, value: str) -> Path:
    clean = value.removeprefix("./")
    return Path(clean) if scope == Path(".") else scope / clean
