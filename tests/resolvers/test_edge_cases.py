from __future__ import annotations

import os
from pathlib import Path

from conftest import track, write

from agentslint.discovery import build_workspace
from agentslint.models import Reference, ReferenceIntent, ReferenceKind, Severity
from agentslint.resolvers.dbt import resolve_dbt
from agentslint.resolvers.go import go_declarations, resolve_go
from agentslint.resolvers.make import resolve_make
from agentslint.resolvers.npm import resolve_npm, resolve_pnpm
from agentslint.resolvers.project import manifest_scopes
from agentslint.resolvers.pytest import resolve_pytest
from agentslint.resolvers.python import python_declarations, resolve_python, resolve_uv
from agentslint.resolvers.shell import resolve_shell
from agentslint.workspace import Workspace


def _workspace(*, repository: Path, files: dict[str, str]) -> Workspace:
    write(repository / "AGENTS.md")
    for path, content in files.items():
        write(repository / path, content)
    track(repository, "AGENTS.md", *files)
    return build_workspace(target=repository)


def _reference(
    *,
    value: str,
    document: Path = Path("AGENTS.md"),
    scopes: tuple[Path, ...] = (Path("."),),
) -> Reference:
    return Reference(
        document=document,
        line=1,
        column=1,
        kind=ReferenceKind.SHELL_COMMAND,
        value=value,
        candidate_scopes=scopes,
        metadata={"intent": ReferenceIntent.EXISTING.value},
    )


def test_dbt_reports_missing_and_ambiguous_projects(repository: Path) -> None:
    workspace = _workspace(repository=repository, files={})
    reference = _reference(value="dbt build --select orders")

    assert (
        resolve_dbt(
            reference=reference,
            workspace=workspace,
            tokens=["dbt", "docs", "generate"],
        )
        == ()
    )
    assert (
        resolve_dbt(
            reference=reference,
            workspace=workspace,
            tokens=["dbt", "build", "--select", "orders"],
        )[0].message
        == "no applicable dbt_project.yml exists"
    )

    workspace = _workspace(
        repository=repository,
        files={
            "services/a/dbt_project.yaml": "name: a\n",
            "services/b/dbt_project.yaml": "name: b\n",
        },
    )
    diagnostics = resolve_dbt(
        reference=_reference(
            value="dbt build --select orders",
            scopes=(Path("services/a"), Path("services/b")),
        ),
        workspace=workspace,
        tokens=["dbt", "build", "--select", "orders"],
    )

    assert diagnostics[0].rule == "scope-ambiguous"
    assert diagnostics[0].severity is Severity.WARNING


def test_dbt_source_index_handles_yaml_tags_and_unsupported_selectors(repository: Path) -> None:
    workspace = _workspace(
        repository=repository,
        files={
            "dbt_project.yml": """
name: fixture
model-paths: [warehouse, 42]
models:
  fixture:
    +tags: project
    nested:
      +tags: [daily, 7]
""",
            "warehouse/users.sql": "{{ config(tags=['sql_tag']) }}\nselect 1\n",
            "warehouse/schema.yml": """
version: 2
models:
  - ignored
  - name: users
    tags: [direct]
    config:
      tags: [configured]
sources:
  - ignored
  - name: raw
    tables:
      - ignored
      - name: events
""",
        },
    )
    reference = _reference(value="dbt build")

    assert (
        resolve_dbt(
            reference=reference,
            workspace=workspace,
            tokens=["dbt", "build"],
        )
        == ()
    )
    assert (
        resolve_dbt(
            reference=reference,
            workspace=workspace,
            tokens=[
                "dbt",
                "build",
                "--select=users tag:direct tag:configured tag:project source:raw.events",
            ],
        )
        == ()
    )

    diagnostics = resolve_dbt(
        reference=reference,
        workspace=workspace,
        tokens=[
            "dbt",
            "build",
            "--select",
            "<model> +users users,other missing",
        ],
    )

    assert [item.rule for item in diagnostics] == [
        "command-unsupported",
        "command-unsupported",
        "command-unsupported",
        "dbt-selector",
    ]


def test_dbt_manifest_mode_indexes_nodes_sources_and_tags(repository: Path) -> None:
    workspace = _workspace(
        repository=repository,
        files={
            "agentslint.toml": (
                'dbt-manifests = ["target/manifest-one.json", "target/manifest-two.json"]\n'
            ),
            "dbt_project.yml": "name: fixture\n",
            "target/manifest-one.json": """
{
  "nodes": {
    "model.fixture.orders": {"name": "orders", "tags": ["nightly"]},
    "ignored": "not-a-node"
  },
  "sources": []
}
""",
            "target/manifest-two.json": """
{
  "nodes": [],
  "sources": {
    "source.fixture.raw.orders": {
      "name": "orders",
      "source_name": "raw",
      "tags": ["source_tag"]
    }
  }
}
""",
        },
    )

    assert (
        resolve_dbt(
            reference=_reference(value="dbt build"),
            workspace=workspace,
            tokens=[
                "dbt",
                "build",
                "--select",
                "orders tag:nightly tag:source_tag source:raw source:raw.orders",
            ],
        )
        == ()
    )


def test_go_reports_project_package_and_test_target_failures(repository: Path) -> None:
    workspace = _workspace(repository=repository, files={})
    reference = _reference(value="go test ./...")

    assert (
        resolve_go(
            reference=reference,
            workspace=workspace,
            tokens=["go", "test", "./..."],
        )[0].message
        == "no applicable go.mod exists"
    )

    workspace = _workspace(
        repository=repository,
        files={
            "go.mod": "module example.com/project\n",
            "pkg/thing.go": "package pkg\n",
            "pkg/thing_test.go": "package pkg\nfunc TestExisting(t *testing.T) {}\n",
        },
    )
    assert (
        resolve_go(
            reference=reference,
            workspace=workspace,
            tokens=["go", "test"],
        )
        == ()
    )
    assert (
        "does not exist"
        in resolve_go(
            reference=reference,
            workspace=workspace,
            tokens=["go", "test", "./missing"],
        )[0].message
    )
    assert (
        "TestMissing"
        in resolve_go(
            reference=reference,
            workspace=workspace,
            tokens=[
                "go",
                "test",
                "example.com/project/pkg",
                "-count",
                "1",
                "-run=TestMissing",
                "-v",
            ],
        )[0].message
    )
    assert (
        resolve_go(
            reference=reference,
            workspace=workspace,
            tokens=["go", "test", "./pkg/..."],
        )
        == ()
    )
    assert (
        resolve_go(
            reference=reference,
            workspace=workspace,
            tokens=["go", "test", "./absent/..."],
        )[0].rule
        == "go-target"
    )
    assert (
        resolve_go(
            reference=reference,
            workspace=workspace,
            tokens=["go", "test", "example.net/other"],
        )[0].rule
        == "go-target"
    )


def test_go_reports_ambiguous_modules_and_parses_declarations(repository: Path) -> None:
    workspace = _workspace(
        repository=repository,
        files={
            "services/a/go.mod": "module example.com/a\n",
            "services/b/go.mod": "module example.com/b\n",
        },
    )
    diagnostics = resolve_go(
        reference=_reference(
            value="go test ./...",
            scopes=(Path("services/a"), Path("services/b")),
        ),
        workspace=workspace,
        tokens=["go", "test", "./..."],
    )

    assert diagnostics[0].rule == "scope-ambiguous"
    assert go_declarations(
        content="""
require example.com/tools/alpha v1.0.0
tool example.com/tools/beta
require (
    example.com/tools/gamma v1.0.0
    // ignored
)
"""
    ) == {"alpha", "beta", "gamma"}


def test_shell_handles_tokenization_cd_wrappers_and_redirects(repository: Path) -> None:
    workspace = _workspace(
        repository=repository,
        files={
            "service/run.py": "",
            "scripts/root.sh": "#!/bin/sh\n",
        },
    )
    os.chmod(repository / "scripts/root.sh", 0o755)

    assert (
        resolve_shell(
            reference=_reference(value="'"),
            workspace=workspace,
        )[0].rule
        == "shell-syntax"
    )
    assert (
        resolve_shell(
            reference=_reference(value="FOO=1"),
            workspace=workspace,
        )
        == ()
    )
    assert (
        resolve_shell(
            reference=_reference(value="env -u NAME command unknown > output.txt"),
            workspace=workspace,
        )
        == ()
    )
    assert (
        resolve_shell(
            reference=_reference(value="cd ~"),
            workspace=workspace,
        )[0].rule
        == "command-unsupported"
    )
    assert (
        resolve_shell(
            reference=_reference(value="cd service && python run.py"),
            workspace=workspace,
        )
        == ()
    )
    assert (
        resolve_shell(
            reference=_reference(
                value="./scripts/root.sh",
                document=Path("service/AGENTS.md"),
                scopes=(Path("service"),),
            ),
            workspace=workspace,
        )
        == ()
    )

    os.chmod(repository / "scripts/root.sh", 0o644)
    assert (
        "not executable"
        in resolve_shell(
            reference=_reference(value="./scripts/root.sh"),
            workspace=workspace,
        )[0].message
    )
    assert resolve_shell(reference=_reference(value="poetry install"), workspace=workspace) == ()
    assert (
        resolve_shell(reference=_reference(value="poetry run"), workspace=workspace)[0].rule
        == "command-unsupported"
    )
    assert (
        resolve_shell(
            reference=_reference(value="poetry --quiet run python service/run.py"),
            workspace=workspace,
        )
        == ()
    )
    assert (
        resolve_shell(
            reference=_reference(value="poetry --directory service run python run.py"),
            workspace=workspace,
        )
        == ()
    )
    assert (
        resolve_shell(reference=_reference(value="./missing.sh"), workspace=workspace)[0].rule
        == "path-exists"
    )
    assert any(
        item.rule == "command-unsupported"
        for item in resolve_shell(
            reference=_reference(value="python scripts/<name>.py"),
            workspace=workspace,
        )
    )


def test_manifest_scope_fallbacks(repository: Path) -> None:
    workspace = _workspace(
        repository=repository,
        files={
            "services/a/pyproject.toml": "[project]\nname='a'\nversion='0'\n",
            "services/b/pyproject.toml": "[project]\nname='b'\nversion='0'\n",
        },
    )

    nested = _reference(
        value="python",
        document=Path("services/AGENTS.md"),
        scopes=(),
    )
    assert manifest_scopes(
        reference=nested,
        workspace=workspace,
        manifest_name="pyproject.toml",
    ) == (Path("services/a"), Path("services/b"))

    root = _reference(value="python", scopes=())
    assert manifest_scopes(
        reference=root,
        workspace=workspace,
        manifest_name="pyproject.toml",
    ) == (Path("services/a"), Path("services/b"))

    nearest = _reference(value="python", scopes=(Path("services/a/src"),))
    assert manifest_scopes(
        reference=nearest,
        workspace=workspace,
        manifest_name="pyproject.toml",
    ) == (Path("services/a"),)

    outside = _reference(value="python", scopes=(Path("outside"),))
    assert (
        manifest_scopes(
            reference=outside,
            workspace=workspace,
            manifest_name="pyproject.toml",
        )
        == ()
    )


def test_pytest_options_globs_and_syntax_errors(repository: Path) -> None:
    workspace = _workspace(
        repository=repository,
        files={
            "pyproject.toml": "[project]\nname='fixture'\nversion='0'\n",
            "tests/test_ok.py": "def test_ok(): pass\n",
            "tests/test_bad.py": "def broken(:\n",
        },
    )
    reference = _reference(value="pytest")

    assert (
        resolve_pytest(
            reference=reference,
            workspace=workspace,
            tokens=["pytest", "-c", "pyproject.toml", "-q", "tests/test_*.py"],
        )
        == ()
    )
    diagnostics = resolve_pytest(
        reference=reference,
        workspace=workspace,
        tokens=["pytest", "tests/test_bad.py::test_broken"],
    )
    assert diagnostics[0].rule == "pytest-target"
    assert diagnostics[0].severity is Severity.WARNING
    assert "cannot parse" in diagnostics[0].message


def test_python_and_uv_option_and_declaration_edges(repository: Path) -> None:
    workspace = _workspace(
        repository=repository,
        files={
            "README.md": "# Fixture\n",
            "scripts/run.py": "",
            "pyproject.toml": """
[project]
name = "fixture"
version = "0.0.0"
dependencies = ["declared-tool>=1", 7]

[project.optional-dependencies]
test = ["optional-tool", 8]

[project.scripts]
fixture-command = "fixture:main"

[dependency-groups]
dev = ["group-tool", 9]
""",
        },
    )
    reference = _reference(value="python")

    assert (
        resolve_python(
            reference=reference,
            workspace=workspace,
            tokens=["python", "-m"],
        )[0].rule
        == "command-unsupported"
    )
    assert (
        resolve_python(
            reference=reference,
            workspace=workspace,
            tokens=["python", "-m", "sys"],
        )
        == ()
    )
    assert (
        resolve_python(
            reference=reference,
            workspace=workspace,
            tokens=["python", "-W", "ignore", "-B", "scripts/run.py"],
        )
        == ()
    )
    assert (
        "does not have a .py suffix"
        in resolve_python(
            reference=reference,
            workspace=workspace,
            tokens=["python", "README.md"],
        )[0].message
    )
    assert (
        resolve_python(
            reference=reference,
            workspace=workspace,
            tokens=["python"],
        )
        == ()
    )
    assert (
        resolve_uv(
            reference=reference,
            workspace=workspace,
            tokens=["uv", "sync"],
        )
        == ()
    )
    assert (
        resolve_uv(
            reference=reference,
            workspace=workspace,
            tokens=["uv", "run", "--python", "3.11"],
        )[0].rule
        == "command-unsupported"
    )
    assert (
        resolve_uv(
            reference=reference,
            workspace=workspace,
            tokens=["uv", "run", "--with=extra", "fixture-command"],
        )
        == ()
    )
    assert (
        "not declared"
        in resolve_uv(
            reference=reference,
            workspace=workspace,
            tokens=["uv", "run", "missing-command"],
        )[0].message
    )
    assert python_declarations(
        data={
            "project": {
                "dependencies": None,
                "optional-dependencies": {"bad": "not-a-list"},
                "scripts": [],
            },
            "dependency-groups": {"bad": "not-a-list"},
        }
    ) == (set(), set())
    assert python_declarations(data=[]) == (set(), set())


def test_uv_reports_missing_and_ambiguous_projects(repository: Path) -> None:
    workspace = _workspace(repository=repository, files={})
    diagnostics = resolve_uv(
        reference=_reference(value="uv run custom"),
        workspace=workspace,
        tokens=["uv", "run", "custom"],
    )
    assert diagnostics[0].message == "no applicable pyproject.toml exists"

    workspace = _workspace(
        repository=repository,
        files={
            "services/a/pyproject.toml": '[project]\nname="a"\nversion="0.0.0"\n',
            "services/b/pyproject.toml": '[project]\nname="b"\nversion="0.0.0"\n',
        },
    )
    diagnostics = resolve_uv(
        reference=_reference(
            value="uv run custom",
            scopes=(Path("services/a"), Path("services/b")),
        ),
        workspace=workspace,
        tokens=["uv", "run", "custom"],
    )

    assert diagnostics[0].rule == "scope-ambiguous"


def test_make_directory_options_fallback_and_include_cycles(repository: Path) -> None:
    workspace = _workspace(
        repository=repository,
        files={
            "Makefile": "root:\n\t@true\n",
            "service/makefile": (
                ".PHONY: check\n"
                "check:\n\t@true\n"
                "include nested.mk $(DYNAMIC) *.mk\n"
                "pattern-%:\n\t@true\n"
            ),
            "service/nested.mk": "include makefile\nnested:\n\t@true\n",
        },
    )
    root_reference = _reference(value="make")

    assert (
        resolve_make(
            reference=root_reference,
            workspace=workspace,
            tokens=["make", "--file", "missing.mk", "check"],
        )[0].message
        == "explicit Makefile does not exist: missing.mk"
    )
    assert (
        resolve_make(
            reference=root_reference,
            workspace=workspace,
            tokens=["make"],
        )
        == ()
    )
    assert (
        resolve_make(
            reference=root_reference,
            workspace=workspace,
            tokens=["make", "-C", "service", "check", "nested"],
        )
        == ()
    )
    assert (
        resolve_make(
            reference=root_reference,
            workspace=workspace,
            tokens=["make", "--directory=service", "check", "VARIABLE=value"],
        )
        == ()
    )
    assert (
        resolve_make(
            reference=_reference(
                value="make root",
                document=Path("docs/AGENTS.md"),
                scopes=(Path("docs"),),
            ),
            workspace=workspace,
            tokens=["make", "root"],
        )
        == ()
    )


def test_make_and_npm_report_missing_and_ambiguous_projects(repository: Path) -> None:
    workspace = _workspace(repository=repository, files={})
    reference = _reference(value="make check")
    assert (
        resolve_make(
            reference=reference,
            workspace=workspace,
            tokens=["make", "check"],
        )[0].message
        == "no applicable Makefile exists"
    )

    workspace = _workspace(
        repository=repository,
        files={
            "services/a/Makefile": "check:\n\t@true\n",
            "services/b/Makefile": "check:\n\t@true\n",
            "services/a/package.json": '{"scripts":{"test":"ok"}}',
            "services/b/package.json": '{"scripts":{"test":"ok"}}',
        },
    )
    scopes = (Path("services/a"), Path("services/b"))
    assert (
        resolve_make(
            reference=_reference(value="make check", scopes=scopes),
            workspace=workspace,
            tokens=["make", "check"],
        )[0].rule
        == "scope-ambiguous"
    )
    assert (
        resolve_npm(
            reference=_reference(value="npm test", scopes=scopes),
            workspace=workspace,
            tokens=["npm", "test"],
        )[0].rule
        == "scope-ambiguous"
    )


def test_npm_handles_workspace_lifecycle_and_missing_script_edges(repository: Path) -> None:
    workspace = _workspace(repository=repository, files={})
    reference = _reference(value="npm")

    assert (
        resolve_npm(
            reference=reference,
            workspace=workspace,
            tokens=["npm", "--workspace", "web", "run", "build"],
        )[0].rule
        == "npm-script"
    )
    assert (
        resolve_npm(
            reference=reference,
            workspace=workspace,
            tokens=["npm", "--silent", "install"],
        )
        == ()
    )
    assert (
        resolve_npm(
            reference=reference,
            workspace=workspace,
            tokens=["npm", "run"],
        )[0].message
        == "npm run does not name a script"
    )
    assert (
        resolve_npm(
            reference=reference,
            workspace=workspace,
            tokens=["npm", "start"],
        )[0].message
        == "no applicable package.json exists"
    )
    assert (
        resolve_pnpm(
            reference=reference,
            workspace=workspace,
            tokens=["pnpm", "custom"],
        )[0].message
        == "no applicable package.json exists for pnpm"
    )

    workspace = _workspace(
        repository=repository,
        files={"package.json": '{"scripts":[]}'},
    )
    assert (
        resolve_npm(
            reference=reference,
            workspace=workspace,
            tokens=["npm", "test"],
        )[0].rule
        == "npm-script"
    )

    workspace = _workspace(repository=repository, files={"package.json": "[]"})
    assert (
        resolve_pnpm(
            reference=reference,
            workspace=workspace,
            tokens=["pnpm", "custom"],
        )[0].rule
        == "npm-script"
    )


def test_pnpm_commands_and_project_options(repository: Path) -> None:
    workspace = _workspace(
        repository=repository,
        files={
            "web/package.json": (
                '{"name":"web","scripts":{"build":"vite build"},'
                '"devDependencies":{"vitest":"latest"}}'
            ),
        },
    )
    reference = _reference(value="pnpm")

    assert (
        resolve_pnpm(
            reference=reference,
            workspace=workspace,
            tokens=["pnpm", "--dir=web", "run", "build"],
        )
        == ()
    )
    assert (
        resolve_pnpm(
            reference=reference,
            workspace=workspace,
            tokens=["pnpm", "--filter=web", "run", "build"],
        )
        == ()
    )
    assert resolve_pnpm(reference=reference, workspace=workspace, tokens=["pnpm", "install"]) == ()
    assert (
        resolve_pnpm(
            reference=reference,
            workspace=workspace,
            tokens=["pnpm", "dlx", "tool"],
        )[0].rule
        == "command-unsupported"
    )
    assert (
        resolve_pnpm(
            reference=reference,
            workspace=workspace,
            tokens=["pnpm", "run"],
        )[0].message
        == "pnpm run does not name a script"
    )
    assert resolve_pnpm(reference=reference, workspace=workspace, tokens=["pnpm"]) == ()
    assert (
        resolve_pnpm(
            reference=reference,
            workspace=workspace,
            tokens=["pnpm", "--dir", "web", "build"],
        )
        == ()
    )
    assert (
        resolve_pnpm(
            reference=reference,
            workspace=workspace,
            tokens=["pnpm", "--dir", "web", "vitest", "run"],
        )[0].rule
        == "command-unsupported"
    )
    assert (
        resolve_pnpm(
            reference=reference,
            workspace=workspace,
            tokens=["pnpm", "--dir", "web", "missing"],
        )[0].rule
        == "npm-script"
    )
    assert (
        resolve_pnpm(
            reference=reference,
            workspace=workspace,
            tokens=["pnpm", "--filter", "<project>", "test"],
        )[0].rule
        == "command-unsupported"
    )
