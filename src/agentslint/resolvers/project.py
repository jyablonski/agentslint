from __future__ import annotations

from pathlib import Path

from agentslint.models import Reference
from agentslint.workspace import Workspace


def manifest_scopes(
    *,
    reference: Reference,
    workspace: Workspace,
    manifest_name: str,
) -> tuple[Path, ...]:
    manifests = workspace.manifests_named(name=manifest_name)
    if not manifests:
        return ()
    requested_scopes = reference.candidate_scopes
    if not requested_scopes:
        boundary = reference.document.parent
        return tuple(
            sorted(
                manifest.parent
                for manifest in manifests
                if _is_beneath(path=manifest.parent, boundary=boundary)
            )
        )

    result: list[Path] = []
    for scope in requested_scopes:
        nearest = _nearest_ancestor_manifest(scope=scope, manifests=manifests)
        if nearest is not None:
            result.append(nearest.parent)
            continue
        result.extend(
            manifest.parent
            for manifest in manifests
            if _is_beneath(path=manifest.parent, boundary=scope)
        )
    return tuple(dict.fromkeys(result))


def scope_paths(*, reference: Reference) -> tuple[Path, ...]:
    return reference.candidate_scopes or (reference.document.parent,)


def normalize_distribution(*, value: str) -> str:
    return value.strip().lower().replace("_", "-").replace(".", "-")


def _nearest_ancestor_manifest(*, scope: Path, manifests: tuple[Path, ...]) -> Path | None:
    manifest_set = set(manifests)
    current = scope
    while True:
        for manifest in manifest_set:
            if manifest.parent == current:
                return manifest
        if current == Path("."):
            return None
        current = current.parent
        if not current.parts:
            current = Path(".")


def _is_beneath(*, path: Path, boundary: Path) -> bool:
    if boundary == Path("."):
        return True
    try:
        path.relative_to(boundary)
    except ValueError:
        return False
    return True
