from __future__ import annotations

from pathlib import Path

from conftest import track, write

from agentslint.discovery import build_workspace
from agentslint.models import Reference, ReferenceIntent, ReferenceKind, Severity
from agentslint.resolvers.paths import resolve_path


def _reference(
    *,
    value: str,
    scopes: tuple[Path, ...] = (Path("."),),
    kind: ReferenceKind = ReferenceKind.PATH,
    intent: ReferenceIntent = ReferenceIntent.EXISTING,
    document: Path = Path("AGENTS.md"),
) -> Reference:
    return Reference(
        document=document,
        line=1,
        column=1,
        kind=kind,
        value=value,
        candidate_scopes=scopes,
        metadata={"intent": intent.value},
    )


def test_path_empty_escape_type_and_basename_resolution(repository: Path) -> None:
    write(repository / "AGENTS.md")
    write(repository / "services/a/config.yaml")
    write(repository / "services/b/config.yaml")
    write(repository / "services/a/unique.toml")
    write(repository / "file.txt")
    track(
        repository,
        "AGENTS.md",
        "services/a/config.yaml",
        "services/b/config.yaml",
        "services/a/unique.toml",
        "file.txt",
    )
    workspace = build_workspace(target=repository)

    assert resolve_path(reference=_reference(value=""), workspace=workspace) == ()
    assert (
        resolve_path(
            reference=_reference(value="../../outside"),
            workspace=workspace,
        )[0].rule
        == "path-escape"
    )
    assert (
        resolve_path(
            reference=_reference(value="file.txt/"),
            workspace=workspace,
        )[0].rule
        == "path-exists"
    )
    assert (
        resolve_path(
            reference=_reference(
                value="unique.toml",
                scopes=(Path("services"),),
                document=Path("services/AGENTS.md"),
            ),
            workspace=workspace,
        )
        == ()
    )

    diagnostics = resolve_path(
        reference=_reference(
            value="config.yaml",
            scopes=(Path("services"),),
            document=Path("services/AGENTS.md"),
        ),
        workspace=workspace,
    )
    assert diagnostics[0].rule == "scope-ambiguous"
    assert diagnostics[0].severity is Severity.WARNING


def test_creation_and_glob_scope_ambiguity(repository: Path) -> None:
    write(repository / "AGENTS.md")
    write(repository / "services/a/existing.py")
    write(repository / "services/b/existing.py")
    track(
        repository,
        "AGENTS.md",
        "services/a/existing.py",
        "services/b/existing.py",
    )
    workspace = build_workspace(target=repository)
    scopes = (Path("services/a"), Path("services/b"))

    diagnostics = resolve_path(
        reference=_reference(
            value="new.py",
            scopes=scopes,
            intent=ReferenceIntent.CREATION,
        ),
        workspace=workspace,
    )
    assert diagnostics[0].rule == "scope-ambiguous"

    diagnostics = resolve_path(
        reference=_reference(
            value="missing/new.py",
            intent=ReferenceIntent.CREATION,
        ),
        workspace=workspace,
    )
    assert diagnostics[0].rule == "creation-parent"

    diagnostics = resolve_path(
        reference=_reference(value="*.py", scopes=scopes, kind=ReferenceKind.GLOB),
        workspace=workspace,
    )
    assert diagnostics[0].rule == "scope-ambiguous"
    diagnostics = resolve_path(
        reference=_reference(value="existing.py", scopes=scopes),
        workspace=workspace,
    )
    assert diagnostics[0].rule == "scope-ambiguous"
    assert (
        resolve_path(
            reference=_reference(value="missing/*.py", kind=ReferenceKind.GLOB),
            workspace=workspace,
        )[0].rule
        == "glob-match"
    )


def test_template_prefix_creation_and_matching_modes(repository: Path) -> None:
    write(repository / "AGENTS.md")
    write(repository / "services/api/config_alpha.yaml")
    write(repository / "named_example.py")
    track(
        repository,
        "AGENTS.md",
        "services/api/config_alpha.yaml",
        "named_example.py",
    )
    workspace = build_workspace(target=repository)

    assert (
        resolve_path(
            reference=_reference(value="missing/<service>/config.yaml"),
            workspace=workspace,
        )[0].rule
        == "template-prefix"
    )
    assert (
        resolve_path(
            reference=_reference(
                value="future/<service>/config.yaml",
                intent=ReferenceIntent.CREATION,
            ),
            workspace=workspace,
        )[0].rule
        == "template-prefix"
    )
    assert (
        resolve_path(
            reference=_reference(
                value="services/<service>/new.yaml",
                intent=ReferenceIntent.CREATION,
            ),
            workspace=workspace,
        )
        == ()
    )
    assert (
        resolve_path(
            reference=_reference(value="named_<name>.py"),
            workspace=workspace,
        )
        == ()
    )
    assert (
        resolve_path(
            reference=_reference(value="/services/<service>/config_alpha.yaml"),
            workspace=workspace,
        )
        == ()
    )
    assert (
        resolve_path(
            reference=_reference(value="services/<service>/absent.yaml"),
            workspace=workspace,
        )[0].rule
        == "template-match"
    )
