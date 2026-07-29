from __future__ import annotations

from pathlib import Path

from conftest import track, write

from agentslint.discovery import build_workspace
from agentslint.engine import check_workspace
from agentslint.models import Severity


def test_make_targets_and_local_includes_are_resolved(repository: Path) -> None:
    write(
        repository / "AGENTS.md",
        """```bash
make check included missing
```
""",
    )
    write(repository / "Makefile", "include tasks.mk\ncheck:\n\t@true\n")
    write(repository / "tasks.mk", "included:\n\t@true\n")
    track(repository, "AGENTS.md", "Makefile", "tasks.mk")

    diagnostics = check_workspace(workspace=build_workspace(target=repository))

    assert [(item.rule, item.reference) for item in diagnostics] == [
        ("make-target", "make check included missing")
    ]
    assert "missing" in diagnostics[0].message


def test_makefile_content_is_never_executed(repository: Path) -> None:
    marker = repository / "executed"
    write(repository / "AGENTS.md", "Run `make check`.\n")
    write(
        repository / "Makefile",
        f"VALUE := $(shell touch {marker})\ncheck:\n\t@true\n",
    )
    track(repository, "AGENTS.md", "Makefile")

    assert check_workspace(workspace=build_workspace(target=repository)) == ()
    assert not marker.exists()


def test_npm_script_resolves_in_nested_service(repository: Path) -> None:
    write(repository / "services/web/AGENTS.md", "Run `npm run build`.\n")
    write(repository / "services/web/package.json", '{"scripts":{"build":"vite build"}}')
    track(repository, "services/web/AGENTS.md", "services/web/package.json")

    assert check_workspace(workspace=build_workspace(target=repository)) == ()


def test_npm_prefix_is_resolved_from_command_scope(repository: Path) -> None:
    write(
        repository / "service/AGENTS.md",
        "```bash\n# From repository root\nnpm --prefix service run build\n```\n",
    )
    write(repository / "service/package.json", '{"scripts":{"build":"vite build"}}')
    track(repository, "service/AGENTS.md", "service/package.json")

    assert check_workspace(workspace=build_workspace(target=repository)) == ()


def test_cd_to_root_project_from_nested_instructions(repository: Path) -> None:
    write(
        repository / "services/backend/AGENTS.md",
        "Run `cd services/backend && make generate`.\n",
    )
    write(repository / "services/backend/Makefile", "generate:\n\t@true\n")
    track(
        repository,
        "services/backend/AGENTS.md",
        "services/backend/Makefile",
    )

    assert check_workspace(workspace=build_workspace(target=repository)) == ()


def test_root_service_command_with_multiple_projects_warns(repository: Path) -> None:
    write(
        repository / "AGENTS.md",
        "From a service folder, run `npm run build`.\n",
    )
    write(repository / "services/a/package.json", '{"scripts":{"build":"a"}}')
    write(repository / "services/b/package.json", '{"scripts":{"build":"b"}}')
    track(
        repository,
        "AGENTS.md",
        "services/a/package.json",
        "services/b/package.json",
    )

    diagnostics = check_workspace(workspace=build_workspace(target=repository))

    assert len(diagnostics) == 1
    assert diagnostics[0].rule == "scope-ambiguous"
    assert diagnostics[0].severity is Severity.WARNING


def test_missing_prohibited_command_target_is_a_warning(repository: Path) -> None:
    write(repository / "AGENTS.md", "Do not run `npm run dev`.\n")
    write(repository / "package.json", '{"scripts":{}}')
    track(repository, "AGENTS.md", "package.json")

    diagnostics = check_workspace(workspace=build_workspace(target=repository))

    assert len(diagnostics) == 1
    assert diagnostics[0].rule == "npm-script"
    assert diagnostics[0].severity is Severity.WARNING


def test_python_script_and_module_are_resolved(repository: Path) -> None:
    write(
        repository / "AGENTS.md",
        """```bash
python scripts/check.py
python -m localtool
python -m declared_module
```
""",
    )
    write(repository / "scripts/check.py")
    write(repository / "localtool/__init__.py")
    write(
        repository / "pyproject.toml",
        '[project]\nname="fixture"\nversion="0.0.0"\ndependencies=["declared-module"]\n',
    )
    track(
        repository,
        "AGENTS.md",
        "scripts/check.py",
        "localtool/__init__.py",
        "pyproject.toml",
    )

    assert check_workspace(workspace=build_workspace(target=repository)) == ()


def test_python_missing_module_fails(repository: Path) -> None:
    write(repository / "AGENTS.md", "Run `python -m absent`.\n")
    write(
        repository / "pyproject.toml",
        '[project]\nname="fixture"\nversion="0.0.0"\n',
    )
    track(repository, "AGENTS.md", "pyproject.toml")

    diagnostics = check_workspace(workspace=build_workspace(target=repository))

    assert [item.rule for item in diagnostics] == ["python-target"]


def test_uv_directory_and_pytest_node_resolution(repository: Path) -> None:
    write(
        repository / "AGENTS.md",
        "Run `uv run --directory services/api pytest tests/test_api.py::TestAPI::test_ok`.\n",
    )
    write(
        repository / "services/api/pyproject.toml",
        '[project]\nname="api"\nversion="0.0.0"\ndependencies=["pytest"]\n',
    )
    write(
        repository / "services/api/tests/test_api.py",
        "class TestAPI:\n    def test_ok(self):\n        pass\n",
    )
    track(
        repository,
        "AGENTS.md",
        "services/api/pyproject.toml",
        "services/api/tests/test_api.py",
    )

    assert check_workspace(workspace=build_workspace(target=repository)) == ()


def test_uv_global_directory_option_is_resolved(repository: Path) -> None:
    write(
        repository / "AGENTS.md",
        "Run `uv --directory services/api run pytest tests/test_api.py`.\n",
    )
    write(
        repository / "services/api/pyproject.toml",
        '[project]\nname="api"\nversion="0.0.0"\ndependencies=["pytest"]\n',
    )
    write(repository / "services/api/tests/test_api.py", "def test_ok(): pass\n")
    track(
        repository,
        "AGENTS.md",
        "services/api/pyproject.toml",
        "services/api/tests/test_api.py",
    )

    assert check_workspace(workspace=build_workspace(target=repository)) == ()


def test_missing_pytest_node_fails_without_importing_test(repository: Path) -> None:
    marker = repository / "imported"
    write(repository / "AGENTS.md", "Run `pytest tests/test_api.py::TestMissing`.\n")
    write(
        repository / "pyproject.toml",
        '[project]\nname="fixture"\nversion="0.0.0"\ndependencies=["pytest"]\n',
    )
    write(
        repository / "tests/test_api.py",
        f"from pathlib import Path\nPath({str(marker)!r}).touch()\nclass TestAPI: pass\n",
    )
    track(repository, "AGENTS.md", "pyproject.toml", "tests/test_api.py")

    diagnostics = check_workspace(workspace=build_workspace(target=repository))

    assert any(item.rule == "pytest-target" for item in diagnostics)
    assert not marker.exists()


def test_go_package_and_literal_run_target(repository: Path) -> None:
    write(repository / "AGENTS.md", "Run `go test ./... -run TestThing`.\n")
    write(repository / "go.mod", "module example.com/project\n\ngo 1.24\n")
    write(repository / "pkg/thing.go", "package pkg\n")
    write(
        repository / "pkg/thing_test.go",
        "package pkg\n\nfunc TestThing(t *testing.T) {}\n",
    )
    track(repository, "AGENTS.md", "go.mod", "pkg/thing.go", "pkg/thing_test.go")

    assert check_workspace(workspace=build_workspace(target=repository)) == ()


def test_go_regex_run_target_warns(repository: Path) -> None:
    write(repository / "AGENTS.md", "Run `go test ./... -run 'Test.*'`.\n")
    write(repository / "go.mod", "module example.com/project\n")
    write(repository / "pkg/thing.go", "package pkg\n")
    track(repository, "AGENTS.md", "go.mod", "pkg/thing.go")

    diagnostics = check_workspace(workspace=build_workspace(target=repository))

    assert diagnostics[0].rule == "command-unsupported"
    assert diagnostics[0].severity is Severity.WARNING


def test_dbt_source_index_resolves_model_tag_and_source(repository: Path) -> None:
    write(
        repository / "AGENTS.md",
        """```bash
dbt build --select orders tag:nightly source:raw.orders
```
""",
    )
    write(
        repository / "pyproject.toml",
        '[project]\nname="fixture"\nversion="0.0.0"\ndependencies=["dbt-core"]\n',
    )
    write(repository / "dbt_project.yml", "name: fixture\nmodel-paths: [models]\n")
    write(
        repository / "models/orders.sql",
        "{{ config(tags=['nightly']) }}\nselect 1\n",
    )
    write(
        repository / "models/schema.yml",
        "version: 2\nsources:\n  - name: raw\n    tables:\n      - name: orders\n",
    )
    track(
        repository,
        "AGENTS.md",
        "pyproject.toml",
        "dbt_project.yml",
        "models/orders.sql",
        "models/schema.yml",
    )

    assert check_workspace(workspace=build_workspace(target=repository)) == ()


def test_dynamic_shell_syntax_warns_but_is_not_executed(repository: Path) -> None:
    marker = repository / "dynamic"
    write(repository / "AGENTS.md", f"Run `make check && $(touch {marker})`.\n")
    write(repository / "Makefile", "check:\n\t@true\n")
    track(repository, "AGENTS.md", "Makefile")

    diagnostics = check_workspace(workspace=build_workspace(target=repository))

    assert any(item.rule == "command-unsupported" for item in diagnostics)
    assert not marker.exists()


def test_dynamic_syntax_inside_shell_comment_does_not_warn(repository: Path) -> None:
    write(
        repository / "AGENTS.md",
        """```bash
make mocks  # regenerates moq `*_moq.go` files
```
""",
    )
    write(repository / "Makefile", "mocks:\n\t@true\n")
    track(repository, "AGENTS.md", "Makefile")

    assert check_workspace(workspace=build_workspace(target=repository)) == ()


def test_common_wrappers_workspaces_makefiles_and_redirections(repository: Path) -> None:
    write(
        repository / "AGENTS.md",
        """Run `cd web && npm run build`.
Run `npm -w web run build`.
Run `pnpm -C web run build`.
Run `python -m pytest tests`.
Run `poetry run pytest tests`.
Run `pytest tests 2>/dev/null`.
Run `make -f alt.mk test >/dev/null`.
Run `make --file=alt.mk test`.
Run `make double`.
""",
    )
    write(repository / "web/package.json", '{"name":"web","scripts":{"build":"vite build"}}')
    write(
        repository / "pyproject.toml",
        """[tool.poetry]
name = "fixture"
version = "0.0.0"

[tool.poetry.group.dev.dependencies]
pytest = "^8.0"
""",
    )
    write(repository / "tests/test_ok.py", "def test_ok(): pass\n")
    write(repository / "alt.mk", "test:\n\t@true\n")
    write(repository / "Makefile", "double::\n\t@true\n")
    track(
        repository,
        "AGENTS.md",
        "web/package.json",
        "pyproject.toml",
        "tests/test_ok.py",
        "alt.mk",
        "Makefile",
    )

    assert check_workspace(workspace=build_workspace(target=repository)) == ()


def test_new_command_forms_report_stale_or_unsupported_targets(repository: Path) -> None:
    write(
        repository / "AGENTS.md",
        """Run `python -m pytest missing_tests`.
Run `pnpm run missing`.
Run `yarn test`.
Run `go test all`.
""",
    )
    write(
        repository / "pyproject.toml",
        '[project]\nname="fixture"\nversion="0.0.0"\ndependencies=["pytest"]\n',
    )
    write(repository / "package.json", '{"scripts":{"test":"vitest"}}')
    write(repository / "go.mod", "module example.com/fixture\n")
    write(repository / "main.go", "package main\n")
    track(repository, "AGENTS.md", "pyproject.toml", "package.json", "go.mod", "main.go")

    diagnostics = check_workspace(workspace=build_workspace(target=repository))

    assert {(item.rule, item.reference) for item in diagnostics} == {
        ("pytest-target", "missing_tests"),
        ("npm-script", "pnpm run missing"),
        ("command-unsupported", "yarn test"),
        ("command-unsupported", "go test all"),
    }
    assert all(
        item.severity is Severity.WARNING
        for item in diagnostics
        if item.rule == "command-unsupported"
    )
