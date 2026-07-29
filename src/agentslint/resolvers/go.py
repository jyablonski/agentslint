from __future__ import annotations

import re
from pathlib import Path

from agentslint.models import Diagnostic, Reference, Severity
from agentslint.resolvers.base import diagnostic
from agentslint.resolvers.project import manifest_scopes
from agentslint.workspace import Workspace

OPTIONS_WITH_VALUES = {
    "-bench",
    "-count",
    "-coverprofile",
    "-cpu",
    "-exec",
    "-list",
    "-parallel",
    "-run",
    "-tags",
    "-timeout",
}


def resolve_go(
    *, reference: Reference, workspace: Workspace, tokens: list[str]
) -> tuple[Diagnostic, ...]:
    scopes = manifest_scopes(reference=reference, workspace=workspace, manifest_name="go.mod")
    if len(scopes) > 1:
        return (
            diagnostic(
                reference=reference,
                rule="scope-ambiguous",
                message="go test has multiple applicable modules: "
                + ", ".join((scope / "go.mod").as_posix() for scope in scopes),
                severity=Severity.WARNING,
            ),
        )
    if not scopes:
        return (
            diagnostic(
                reference=reference, rule="go-target", message="no applicable go.mod exists"
            ),
        )
    module_scope = scopes[0]
    packages, run_pattern = _arguments(tokens=tokens[2:])
    if not packages:
        packages = (".",)
    package_roots: list[Path] = []
    for package in packages:
        if package in {"all", "cmd", "std"}:
            return (
                diagnostic(
                    reference=reference,
                    rule="command-unsupported",
                    message=f"Go special package pattern is not statically validated: {package}",
                    severity=Severity.WARNING,
                ),
            )
        resolved = _package_root(workspace=workspace, module_scope=module_scope, package=package)
        if resolved is None:
            return (
                diagnostic(
                    reference=reference,
                    rule="go-target",
                    message=f"Go package does not exist: {package}",
                ),
            )
        package_roots.append(resolved)

    if run_pattern is None:
        return ()
    literal = run_pattern.removeprefix("^").removesuffix("$")
    if not re.fullmatch(r"Test[A-Za-z0-9_]+", literal):
        return (
            diagnostic(
                reference=reference,
                rule="command-unsupported",
                message=f"cannot prove non-literal go test -run selector: {run_pattern}",
                severity=Severity.WARNING,
            ),
        )
    for root in package_roots:
        for path in workspace.existing_paths:
            if not path.name.endswith("_test.go") or not _beneath(path=path, root=root):
                continue
            if re.search(
                rf"(?m)^\s*func\s+{re.escape(literal)}\s*\(",
                workspace.read_text(relative=path),
            ):
                return ()
    return (
        diagnostic(
            reference=reference,
            rule="go-target",
            message=f"Go test function does not exist: {literal}",
        ),
    )


def go_declarations(*, content: str) -> set[str]:
    result: set[str] = set()
    for match in re.finditer(r"(?m)^\s*(?:require|tool)\s+([^\s()]+)", content):
        module = match.group(1)
        result.add(module.rsplit("/", 1)[-1].lower())
    in_require = False
    for line in content.splitlines():
        stripped = line.strip()
        if stripped == "require (":
            in_require = True
            continue
        if in_require and stripped == ")":
            in_require = False
            continue
        if in_require and stripped and not stripped.startswith("//"):
            module = stripped.split()[0]
            result.add(module.rsplit("/", 1)[-1].lower())
    return result


def _arguments(*, tokens: list[str]) -> tuple[tuple[str, ...], str | None]:
    packages: list[str] = []
    run_pattern: str | None = None
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token == "-run" and index + 1 < len(tokens):
            run_pattern = tokens[index + 1]
            index += 2
            continue
        if token.startswith("-run="):
            run_pattern = token.split("=", 1)[1]
            index += 1
            continue
        if token in OPTIONS_WITH_VALUES:
            index += 2
            continue
        if token.startswith("-"):
            index += 1
            continue
        packages.append(token)
        index += 1
    return tuple(packages), run_pattern


def _package_root(*, workspace: Workspace, module_scope: Path, package: str) -> Path | None:
    module_content = workspace.read_text(relative=module_scope / "go.mod")
    module_match = re.search(r"(?m)^\s*module\s+(\S+)", module_content)
    module_name = module_match.group(1) if module_match else ""
    if package in {".", "./"}:
        relative = module_scope
    elif package.startswith("./"):
        suffix = package[2:]
        suffix = "" if suffix == "..." else suffix.removesuffix("/...")
        relative = module_scope / suffix
    elif module_name and (package == module_name or package.startswith(module_name + "/")):
        suffix = package.removeprefix(module_name).removeprefix("/")
        relative = module_scope / suffix
    else:
        return None
    if package.endswith("/..."):
        return (
            relative
            if any(
                path.suffix == ".go" and _beneath(path=path, root=relative)
                for path in workspace.existing_paths
            )
            else None
        )
    return (
        relative
        if relative == Path(".")
        or relative in workspace.existing_paths
        or any(path.parent == relative for path in workspace.existing_paths)
        else None
    )


def _beneath(*, path: Path, root: Path) -> bool:
    if root == Path("."):
        return True
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True
