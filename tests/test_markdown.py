from __future__ import annotations

from pathlib import Path

from conftest import track, write

from agentslint.discovery import build_workspace
from agentslint.markdown import document_anchors, extract_references, github_slug
from agentslint.models import ReferenceIntent, ReferenceKind


def test_extracts_links_paths_and_inline_commands_with_lines(repository: Path) -> None:
    write(
        repository / "AGENTS.md",
        """# Guide

Read [details](docs/guide.md#setup).
Use `src/app.py`.
Run `uv run pytest tests/test_app.py`.
""",
    )
    write(repository / "docs/guide.md", "# Setup\n")
    write(repository / "src/app.py")
    write(repository / "tests/test_app.py")
    track(repository, "AGENTS.md", "docs/guide.md", "src/app.py", "tests/test_app.py")
    workspace = build_workspace(target=repository)

    references = extract_references(workspace=workspace, document=Path("AGENTS.md"))

    assert any(
        item.kind is ReferenceKind.MARKDOWN_LINK
        and item.line == 3
        and item.value == "docs/guide.md#setup"
        for item in references
    )
    assert any(
        item.kind is ReferenceKind.PATH and item.line == 4 and item.value == "src/app.py"
        for item in references
    )
    assert any(
        item.kind is ReferenceKind.SHELL_COMMAND
        and item.line == 5
        and item.value == "uv run pytest tests/test_app.py"
        for item in references
    )


def test_shell_fence_tracks_scope_markers_and_cd(repository: Path) -> None:
    write(
        repository / "services/api/AGENTS.md",
        """```bash
# From repository root
make check
cd services/api
pytest
```
""",
    )
    track(repository, "services/api/AGENTS.md")
    workspace = build_workspace(target=repository)

    commands = [
        item
        for item in extract_references(workspace=workspace, document=Path("services/api/AGENTS.md"))
        if item.kind is ReferenceKind.SHELL_COMMAND
    ]

    assert commands[0].candidate_scopes == (Path("."),)
    assert commands[-1].candidate_scopes == (Path("services/api"),)


def test_command_and_path_intent_comes_from_prose(repository: Path) -> None:
    write(
        repository / "AGENTS.md",
        """Do not run `npm run dev`.
Create `src/new_module.py`.
""",
    )
    track(repository, "AGENTS.md")
    workspace = build_workspace(target=repository)

    references = extract_references(workspace=workspace, document=Path("AGENTS.md"))

    command = next(item for item in references if item.kind is ReferenceKind.SHELL_COMMAND)
    path = next(item for item in references if item.kind is ReferenceKind.PATH)
    assert command.metadata["intent"] == ReferenceIntent.PROHIBITED.value
    assert path.metadata["intent"] == ReferenceIntent.CREATION.value


def test_wildcard_directory_is_not_reused_as_a_contextual_scope(repository: Path) -> None:
    write(
        repository / "services/frontend/AGENTS.md",
        """### Test Structure

- Tests are in `**tests**/` directory
- Test files: `*.test.tsx` or `*.test.ts`
""",
    )
    write(repository / "services/frontend/__tests__/component.test.tsx")
    write(repository / "services/frontend/__tests__/helper.test.ts")
    track(
        repository,
        "services/frontend/AGENTS.md",
        "services/frontend/__tests__/component.test.tsx",
        "services/frontend/__tests__/helper.test.ts",
    )
    workspace = build_workspace(target=repository)

    globs = {
        item.value: item
        for item in extract_references(
            workspace=workspace, document=Path("services/frontend/AGENTS.md")
        )
        if item.kind is ReferenceKind.GLOB
    }

    assert set(globs) == {"**tests**/", "*.test.tsx", "*.test.ts"}
    assert all(item.candidate_scopes == (Path("services/frontend"),) for item in globs.values())


def test_path_headings_scope_bare_filenames_until_the_next_peer_section(
    repository: Path,
) -> None:
    write(
        repository / "AGENTS.md",
        """## `internal/skills`

Tests use path overrides (see `paths.go`).

## `internal/mcp`

Health checks live in `health.go`. Tests use path overrides (see `paths.go`).

## General

Health checks may also live in `health.go`.
""",
    )
    write(repository / "internal/skills/paths.go")
    write(repository / "internal/mcp/paths.go")
    write(repository / "internal/mcp/health.go")
    write(repository / "internal/ai/health.go")
    track(
        repository,
        "AGENTS.md",
        "internal/skills/paths.go",
        "internal/mcp/paths.go",
        "internal/mcp/health.go",
        "internal/ai/health.go",
    )
    workspace = build_workspace(target=repository)

    paths = {
        (item.line, item.value): item
        for item in extract_references(workspace=workspace, document=Path("AGENTS.md"))
        if item.kind is ReferenceKind.PATH
    }

    assert paths[(3, "paths.go")].candidate_scopes == (Path("internal/skills"), Path("."))
    assert paths[(7, "health.go")].candidate_scopes == (Path("internal/mcp"), Path("."))
    assert paths[(7, "paths.go")].candidate_scopes == (Path("internal/mcp"), Path("."))
    assert paths[(11, "health.go")].candidate_scopes == (Path("."),)


def test_github_style_duplicate_heading_anchors(repository: Path) -> None:
    write(repository / "AGENTS.md", "# Setup!\n\n## Setup!\n")
    track(repository, "AGENTS.md")
    workspace = build_workspace(target=repository)

    assert github_slug(value="Hello, World!") == "hello-world"
    assert document_anchors(workspace=workspace, document=Path("AGENTS.md")) == frozenset(
        {"setup", "setup-1"}
    )


def test_skips_urls_api_routes_model_uris_and_dotted_symbols(repository: Path) -> None:
    write(
        repository / "AGENTS.md",
        (
            "`https://example.com` `/v1` `models:/name/version` "
            "`mlflow.pyfunc.PythonModel` `two words` `@scope/pkg` "
            "`mailto:user@example.com` `thing:value` `.` `$ROOT` "
            "`~/.config/arc/state.json` `~/ai/skills/` `internal/ai.Provider`\n"
        ),
    )
    write(repository / "internal/ai/provider.go")
    track(repository, "AGENTS.md", "internal/ai/provider.go")
    workspace = build_workspace(target=repository)

    references = extract_references(workspace=workspace, document=Path("AGENTS.md"))

    assert not [
        item for item in references if item.kind in {ReferenceKind.PATH, ReferenceKind.GLOB}
    ]


def test_non_shell_fences_and_multiline_shell_commands(repository: Path) -> None:
    write(
        repository / "AGENTS.md",
        """```text
setting = true  # config/settings.yaml
```

```bash
# From service directory

# Ignore this comment.
$ python \\
  scripts/check.py
python scripts/pending.py \\
```
""",
    )
    track(repository, "AGENTS.md")
    workspace = build_workspace(target=repository)

    references = extract_references(workspace=workspace, document=Path("AGENTS.md"))
    paths = [item for item in references if item.kind is ReferenceKind.PATH]
    commands = [item for item in references if item.kind is ReferenceKind.SHELL_COMMAND]

    assert [item.value for item in paths] == ["config/settings.yaml"]
    assert [item.value for item in commands] == [
        "python  scripts/check.py",
        "python scripts/pending.py",
    ]
    assert all(item.candidate_scopes == () for item in commands)


def test_common_command_blocks_tree_styles_and_reference_local_intent(repository: Path) -> None:
    write(
        repository / "AGENTS.md",
        """Run `cd web && npm run build`.

Run from the repository root:

    pnpm run check

Inspect `src/existing.py`, then create `tests/new_test.py`.
Create tests for the code in `src/existing.py`.

Create the following structure:

```text
generated/
+-- new.py
```

Never run this obsolete test:

```bash
pytest tests/obsolete.py
```
""",
    )
    write(repository / "src/existing.py")
    write(repository / "tests/existing.py")
    write(repository / "generated/existing.py")
    track(
        repository,
        "AGENTS.md",
        "src/existing.py",
        "tests/existing.py",
        "generated/existing.py",
    )
    workspace = build_workspace(target=repository)

    references = extract_references(workspace=workspace, document=Path("AGENTS.md"))
    commands = [item for item in references if item.kind is ReferenceKind.SHELL_COMMAND]
    paths = {item.value: item for item in references if item.kind is ReferenceKind.PATH}

    assert [item.value for item in commands] == [
        "cd web && npm run build",
        "pnpm run check",
        "pytest tests/obsolete.py",
    ]
    assert commands[1].candidate_scopes == (Path("."),)
    assert commands[2].metadata["intent"] == ReferenceIntent.PROHIBITED.value
    assert paths["src/existing.py"].metadata["intent"] == ReferenceIntent.EXISTING.value
    assert paths["tests/new_test.py"].metadata["intent"] == ReferenceIntent.CREATION.value
    assert paths["generated/new.py"].metadata["intent"] == ReferenceIntent.CREATION.value
