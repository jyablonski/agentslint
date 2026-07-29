from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote, urlsplit

from agentslint.config import ConfigError
from agentslint.markdown import document_anchors
from agentslint.models import Diagnostic, Reference
from agentslint.resolvers.base import diagnostic
from agentslint.workspace import Workspace

EXTERNAL_SCHEMES = {"http", "https", "mailto", "ftp", "tel", "data"}


def resolve_link(*, reference: Reference, workspace: Workspace) -> tuple[Diagnostic, ...]:
    parsed = urlsplit(reference.value)
    if parsed.scheme.lower() in EXTERNAL_SCHEMES or parsed.netloc:
        return ()
    raw_path = unquote(parsed.path)
    target = reference.document.parent / raw_path if raw_path else reference.document
    target = Path(target.as_posix())
    try:
        absolute = workspace.absolute(relative=target)
    except ConfigError:
        return (
            diagnostic(
                reference=reference,
                rule="link-target",
                message=f"link target escapes repository: {reference.value}",
            ),
        )
    canonical = absolute.relative_to(workspace.root)
    exists_in_index = target in workspace.existing_paths or canonical in workspace.existing_paths
    expected_type = (
        absolute.is_dir() if raw_path.endswith("/") else absolute.is_file() or absolute.is_dir()
    )
    if not exists_in_index or not expected_type:
        return (
            diagnostic(
                reference=reference,
                rule="link-target",
                message=f"link target does not exist: {raw_path or reference.document.as_posix()}",
            ),
        )
    if parsed.fragment:
        if not absolute.is_file():
            return (
                diagnostic(
                    reference=reference,
                    rule="document-anchor",
                    message=f"document anchor cannot target a directory: #{parsed.fragment}",
                ),
            )
        anchors = document_anchors(workspace=workspace, document=target)
        fragment = unquote(parsed.fragment).lower()
        if fragment not in anchors:
            return (
                diagnostic(
                    reference=reference,
                    rule="document-anchor",
                    message=f"document anchor does not exist: #{parsed.fragment}",
                ),
            )
    return ()
