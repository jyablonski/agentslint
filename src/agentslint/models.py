from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any


class Severity(StrEnum):
    ERROR = "error"
    WARNING = "warning"


class ReferenceKind(StrEnum):
    PATH = "path"
    GLOB = "glob"
    MARKDOWN_LINK = "markdown-link"
    DOCUMENT_ANCHOR = "document-anchor"
    SHELL_COMMAND = "shell-command"
    TOOL_NAME = "tool-name"


class ReferenceIntent(StrEnum):
    EXISTING = "existing"
    CREATION = "creation"
    PROHIBITED = "prohibited"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Reference:
    document: Path
    line: int
    column: int | None
    kind: ReferenceKind
    value: str
    candidate_scopes: tuple[Path, ...]
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Diagnostic:
    document: Path
    line: int
    column: int | None
    rule: str
    severity: Severity
    message: str
    reference: str | None = None

    def sort_key(self) -> tuple[str, int, int, str, str]:
        return (
            self.document.as_posix(),
            self.line,
            self.column or 0,
            self.rule,
            self.message,
        )
