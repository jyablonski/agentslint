from __future__ import annotations

import json
from collections.abc import Iterable

from agentslint.models import Diagnostic, Severity


def render_text(*, diagnostics: Iterable[Diagnostic], files_checked: int) -> str:
    values = tuple(diagnostics)
    lines = []
    for diagnostic in sorted(values, key=Diagnostic.sort_key):
        location = f"{diagnostic.document.as_posix()}:{diagnostic.line}"
        if diagnostic.column is not None:
            location += f":{diagnostic.column}"
        lines.append(
            f"{location}: {diagnostic.severity.value}[{diagnostic.rule}]: {diagnostic.message}"
        )
    if lines:
        lines.append("")
    lines.append(_text_summary(diagnostics=values, files_checked=files_checked))
    return "\n".join(lines)


def render_github(*, diagnostics: Iterable[Diagnostic]) -> str:
    lines = []
    for diagnostic in sorted(diagnostics, key=Diagnostic.sort_key):
        properties = [
            f"file={_escape_property(value=diagnostic.document.as_posix())}",
            f"line={diagnostic.line}",
            f"title={_escape_property(value=f'agentslint/{diagnostic.rule}')}",
        ]
        if diagnostic.column is not None:
            properties.append(f"col={diagnostic.column}")
        lines.append(
            f"::{diagnostic.severity.value} {','.join(properties)}::"
            f"{_escape_message(value=diagnostic.message)}"
        )
    return "\n".join(lines)


def render_json(*, diagnostics: Iterable[Diagnostic], files_checked: int) -> str:
    diagnostics = tuple(diagnostics)
    values = []
    for diagnostic in sorted(diagnostics, key=Diagnostic.sort_key):
        values.append(
            {
                "file": diagnostic.document.as_posix(),
                "line": diagnostic.line,
                "column": diagnostic.column,
                "rule": diagnostic.rule,
                "severity": diagnostic.severity.value,
                "message": diagnostic.message,
                "reference": diagnostic.reference,
            }
        )
    errors, warnings = _severity_counts(diagnostics=diagnostics)
    return json.dumps(
        {
            "schema_version": 1,
            "summary": {
                "files_checked": files_checked,
                "errors": errors,
                "warnings": warnings,
            },
            "diagnostics": values,
        },
        indent=2,
    )


def render(*, diagnostics: Iterable[Diagnostic], output_format: str, files_checked: int) -> str:
    if output_format == "json":
        return render_json(diagnostics=diagnostics, files_checked=files_checked)
    if output_format == "github":
        return render_github(diagnostics=diagnostics)
    return render_text(diagnostics=diagnostics, files_checked=files_checked)


def _text_summary(*, diagnostics: Iterable[Diagnostic], files_checked: int) -> str:
    errors, warnings = _severity_counts(diagnostics=diagnostics)
    file_label = "instruction file" if files_checked == 1 else "instruction files"
    prefix = f"agentslint: checked {files_checked} {file_label}; "
    if not errors and not warnings:
        return prefix + "no issues found"
    counts = []
    if errors:
        counts.append(f"{errors} {'error' if errors == 1 else 'errors'}")
    if warnings:
        counts.append(f"{warnings} {'warning' if warnings == 1 else 'warnings'}")
    return prefix + ", ".join(counts)


def _severity_counts(*, diagnostics: Iterable[Diagnostic]) -> tuple[int, int]:
    errors = 0
    warnings = 0
    for diagnostic in diagnostics:
        if diagnostic.severity is Severity.ERROR:
            errors += 1
        else:
            warnings += 1
    return errors, warnings


def _escape_property(*, value: str) -> str:
    return (
        value.replace("%", "%25")
        .replace("\r", "%0D")
        .replace("\n", "%0A")
        .replace(":", "%3A")
        .replace(",", "%2C")
    )


def _escape_message(*, value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
