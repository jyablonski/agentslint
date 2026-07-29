# Adding a resolver

This guide explains how an `AGENTS.md` reference becomes a diagnostic and how to add a new static resolver safely.

The resolver modules are internal during the `0.x` series. Add support inside the package instead of designing a third-party plugin API; repeated real-world integrations will determine which interfaces should eventually become public.

## How validation works

The validation pipeline has six stages:

1. `discovery.build_workspace` locates the repository root, loads configuration, discovers instruction files, and builds the canonical path index.
2. `markdown.extract_references` parses each instruction document into immutable `Reference` values with source locations, candidate scopes, intent, and context.
3. `engine.check_workspace` dispatches paths, links, shell commands, and managed-tool mentions to their top-level resolvers.
4. `resolvers.shell.resolve_shell` statically tokenizes shell references, tracks working-directory changes, and dispatches supported executables to command-specific resolvers.
5. Resolvers inspect the immutable `Workspace` and return zero or more `Diagnostic` values. The engine applies configured severity overrides and exact-reference ignores.
6. `diagnostics.render` sorts and renders the results as text, GitHub annotations, or versioned JSON.

```mermaid
flowchart TD
    instructions[AGENTS.md] --> extraction[Markdown extraction]
    extraction --> reference["Reference<br/>document, line, kind, value, scopes, metadata"]
    reference --> dispatch[Engine dispatch]
    dispatch --> pathResolver[Path resolver]
    dispatch --> linkResolver[Link resolver]
    dispatch --> shellResolver[Shell resolver]
    dispatch --> toolResolver[Managed-tool resolver]
    shellResolver --> commandResolver[Command-specific resolver]
    pathResolver --> diagnostic["Diagnostic<br/>rule, severity, message"]
    linkResolver --> diagnostic
    commandResolver --> diagnostic
    toolResolver --> diagnostic
    diagnostic --> policy[Severity overrides and ignores]
    policy --> renderer[Text, GitHub, or JSON renderer]
```

The separation matters: extraction decides what the author referred to, scope inference records where it might apply, and resolution decides whether the repository can prove that reference. Keep those responsibilities distinct.

## Choose the resolver layer

Before adding a module, identify the smallest extension point that fits:

- A new reference kind or top-level Markdown construct belongs in `markdown.py`, `models.py`, and `engine.py`.
- A new executable such as `cargo` belongs in a command-specific module under `resolvers/` and is dispatched by `resolvers/shell.py`.
- Additional syntax for an existing executable belongs in that executable's current resolver.
- Shared manifest and scope lookup belongs in `resolvers/project.py` only when at least two resolvers need it.
- A new development-tool declaration source belongs in `resolvers/tools.py`; it does not need shell dispatch.

Prefer extending an existing resolver when the command shares a manifest, scope rules, and diagnostic contract. A new file is useful when the grammar and repository index are independently testable.

## Resolver contract

A command resolver follows this shape:

```python
from agentslint.models import Diagnostic, Reference
from agentslint.workspace import Workspace


def resolve_example(
    *,
    reference: Reference,
    workspace: Workspace,
    tokens: list[str],
) -> tuple[Diagnostic, ...]:
    ...
```

Follow these rules:

- Make function parameters keyword-only where possible, matching the rest of the package.
- Treat `Reference` and repository contents as untrusted input.
- Return `()` when the reference is valid or outside the syntax the resolver owns.
- Return diagnostics for expected validation failures; do not raise exceptions for a missing documented target.
- Use `resolvers.base.diagnostic` so file, line, column, and exact reference values remain consistent.
- Return tuples for deterministic, immutable results.
- Read repository data through `Workspace`. Its text, JSON, TOML, and YAML readers enforce repository boundaries, input-size limits, UTF-8 decoding, safe parsing, and per-run caching.
- Never execute a documented command, invoke its parser in an execution-capable mode, import application or test modules, install dependencies, access the network, or read outside the repository.

Confirmed stale references use `Severity.ERROR`, which is the default. Ambiguous scopes and syntax that cannot be proven safely use `Severity.WARNING`. Do not turn a confirmed failure into a warning merely because supporting the syntax is difficult.

## Preserve scope

Every `Reference` carries zero or more `candidate_scopes`. A nested instruction file normally starts in its own directory, while an explicit “from repository root” marker or `cd` can select another scope.

For manifest-backed commands, use `resolvers.project.manifest_scopes` to find the applicable project. For commands such as Make that need each requested directory directly, use `scope_paths`.

Handle the outcomes deliberately:

- No applicable project is usually a resolver-specific error.
- One applicable project can be validated.
- Multiple applicable projects should normally produce `warning[scope-ambiguous]` with the candidate manifests listed.

Do not pass a command because one of several plausible projects happens to contain its target. Ask the author to make the working directory explicit.

## Implement a command resolver

For a new executable:

1. Add `src/agentslint/resolvers/<name>.py`.
2. Parse only the static subset needed to identify project location and documented targets.
3. Locate the applicable manifest or repository objects through `Workspace`.
4. Return one actionable diagnostic per invalid target when that is useful.
5. Add the executable to `_dispatch` in `resolvers/shell.py`.
6. Add its inline-command prefix to `COMMAND_PREFIX_RE` in `markdown.py` if it should be recognized inside inline code spans.
7. If it can appear inside `uv run`, add it to `_known_nested_command` in `resolvers/python.py`.
8. Add each new rule name to `engine.KNOWN_RULES`. Add it to `config.ADVISORY_RULES` only if users may safely promote or demote that inherently advisory rule.

A minimal resolver looks like:

```python
from agentslint.models import Diagnostic, Reference
from agentslint.resolvers.base import diagnostic
from agentslint.resolvers.project import manifest_scopes
from agentslint.workspace import Workspace


def resolve_example(
    *,
    reference: Reference,
    workspace: Workspace,
    tokens: list[str],
) -> tuple[Diagnostic, ...]:
    scopes = manifest_scopes(
        reference=reference,
        workspace=workspace,
        manifest_name="example.toml",
    )
    if not scopes:
        return (
            diagnostic(
                reference=reference,
                rule="example-target",
                message="no applicable example.toml exists",
            ),
        )

    target = _literal_target(tokens=tokens)
    if target is None:
        return ()
    if _target_exists(workspace=workspace, scope=scopes[0], target=target):
        return ()
    return (
        diagnostic(
            reference=reference,
            rule="example-target",
            message=f"example target does not exist: {target}",
        ),
    )
```

The real implementation must also handle multiple scopes before indexing `scopes[0]`. The abbreviated example keeps the target lookup visible; copy the ambiguity pattern from an existing manifest-backed resolver.

## Add or reuse an index

Use `Workspace.existing_paths` for repository membership rather than accepting any file visible on disk. In a Git worktree, this ensures ignored and untracked files do not accidentally satisfy documentation.

Use the cached readers:

```python
data = workspace.read_json(relative=manifest)
text = workspace.read_text(relative=source)
```

Build indexes from data, not by importing or invoking the target tool. Existing examples include:

- Make targets parsed from Makefiles and literal local includes.
- pytest nodes parsed with `ast`.
- Python declarations read from `pyproject.toml`.
- dbt models, sources, and tags read from source files or an explicitly configured manifest.
- managed tools inventoried from Python, Node, Go, and pre-commit manifests.

Keep an index local to its resolver until another resolver genuinely needs the same interpretation. This prevents a general abstraction from erasing tool-specific rules.

## Design diagnostics

Use a stable, specific rule name such as `cargo-target` or `example-task`. A diagnostic message should state what could not be resolved and include the literal target or applicable manifest when that helps the author fix it.

```python
return (
    diagnostic(
        reference=reference,
        rule="example-target",
        message=f"example target does not exist in {manifest}: {target}",
    ),
)
```

Use `one_or_ambiguous` when a collection of otherwise valid matches proves that the reference has multiple meanings. Preserve `reference.value`; exact reference values are part of the ignore contract and JSON output.

When a prohibited command such as “Do not run `example unsafe`” has a missing target, the shell layer converts resolver errors to warnings. Command resolvers should therefore report confirmed missing targets normally and let the shared polarity behavior apply.

## Test the full contract

Add normal pytest tests under `tests/resolvers/`. Use the repository fixture plus the `write` and `track` helpers so tests exercise the same Git-aware workspace as production.

At minimum, cover:

- A valid target.
- A missing manifest or project.
- A missing target.
- Nested instruction and project scopes.
- Explicit working-directory options supported by the command.
- Multiple applicable projects.
- Options that should not be mistaken for targets.
- Dynamic or unsupported syntax.
- Malformed but safely parseable manifest values.
- A safety regression proving project content is not executed or imported.

Add or extend an end-to-end fixture when the resolver changes extraction, nested `AGENTS.md` behavior, configuration, or CLI rendering. Tests should assert rule names, severities, references, and useful message content rather than only counting diagnostics.

Run the complete validation suite:

```bash
uv run ruff format --check src tests
uv run ruff check .
uv run ty check
uv run pytest
```

The repository enforces at least 95% test coverage. Do not use coverage exclusions for ordinary resolver branches; use focused fixtures that represent realistic instructions.

## Review checklist

Before opening a pull request, verify:

- The resolver is static, read-only, bounded, and deterministic.
- No repository command, application module, test, template, or build file is executed.
- The parser accepts only the supported syntax and warns clearly when ambiguity matters.
- Candidate scopes are preserved until the resolver can prove one applies.
- New rules are registered and use the intended severity.
- Inline, indented-block, and fenced command discovery are all wired when applicable.
- Errors preserve the original document location and exact reference.
- Valid, invalid, ambiguous, nested, and hostile fixtures are covered.
- Formatting, linting, typing, tests, and the coverage gate pass.
