from __future__ import annotations

from collections.abc import Iterable

from agentslint.models import Diagnostic, Reference, Severity


def diagnostic(
    *,
    reference: Reference,
    rule: str,
    message: str,
    severity: Severity = Severity.ERROR,
) -> Diagnostic:
    return Diagnostic(
        document=reference.document,
        line=reference.line,
        column=reference.column,
        rule=rule,
        severity=severity,
        message=message,
        reference=reference.value,
    )


def one_or_ambiguous(
    *,
    reference: Reference,
    matches: Iterable[str],
    noun: str,
) -> Diagnostic | None:
    values = tuple(dict.fromkeys(matches))
    if len(values) <= 1:
        return None
    return diagnostic(
        reference=reference,
        rule="scope-ambiguous",
        message=f"{noun} resolves in multiple scopes: {', '.join(values)}",
        severity=Severity.WARNING,
    )
