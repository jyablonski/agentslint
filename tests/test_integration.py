from __future__ import annotations

import os
import subprocess
import time
from importlib.metadata import version
from pathlib import Path

import yaml
from conftest import track, write

from agentslint import __version__
from agentslint.diagnostics import render_github
from agentslint.discovery import build_workspace
from agentslint.engine import check_workspace
from agentslint.models import Diagnostic, Reference, ReferenceKind, Severity
from agentslint.resolvers.links import resolve_link


def test_directory_tree_paths_are_resolved_hierarchically(repository: Path) -> None:
    write(
        repository / "AGENTS.md",
        """```text
src/
├── app.py
└── clients/
    └── api.py
```
""",
    )
    write(repository / "src/app.py")
    write(repository / "src/clients/api.py")
    track(repository, "AGENTS.md", "src/app.py", "src/clients/api.py")

    assert check_workspace(workspace=build_workspace(target=repository)) == ()


def test_code_span_inside_link_label_is_not_a_second_path(repository: Path) -> None:
    write(repository / "AGENTS.md", "Read [`friendly/path`](docs/guide.md).\n")
    write(repository / "docs/guide.md")
    track(repository, "AGENTS.md", "docs/guide.md")

    assert check_workspace(workspace=build_workspace(target=repository)) == ()


def test_directory_link_through_tracked_internal_symlink(repository: Path) -> None:
    write(repository / "AGENTS.md", "Read [the guide](docs/guide/).\n")
    write(repository / "content/guide/index.md")
    os.symlink("content", repository / "docs")
    track(repository, "AGENTS.md", "content/guide/index.md", "docs")

    assert check_workspace(workspace=build_workspace(target=repository)) == ()


def test_directory_link_and_common_path_forms(repository: Path) -> None:
    write(
        repository / "AGENTS.md",
        """Read [the docs](docs).
Rust code lives at `src/missing.rs`.
Shared code lives at `packages/missing`.
""",
    )
    write(repository / "docs/index.md")
    write(repository / "src/lib.rs")
    write(repository / "packages/core/index.ts")
    track(
        repository,
        "AGENTS.md",
        "docs/index.md",
        "src/lib.rs",
        "packages/core/index.ts",
    )

    diagnostics = check_workspace(workspace=build_workspace(target=repository))

    assert {(item.rule, item.reference) for item in diagnostics} == {
        ("path-exists", "src/missing.rs"),
        ("path-exists", "packages/missing"),
    }


def test_absolute_executable_is_a_warning(repository: Path) -> None:
    write(
        repository / "AGENTS.md",
        "```bash\n/opt/tools/uv run pytest\n```\n",
    )
    track(repository, "AGENTS.md")

    diagnostics = check_workspace(workspace=build_workspace(target=repository))

    assert diagnostics[0].rule == "command-unsupported"
    assert diagnostics[0].severity is Severity.WARNING


def test_single_src_package_is_an_implicit_path_scope(repository: Path) -> None:
    write(repository / "service/AGENTS.md", "Definitions live in `defs/`.\n")
    write(repository / "service/src/project/defs/example.py")
    track(repository, "service/AGENTS.md", "service/src/project/defs/example.py")

    assert check_workspace(workspace=build_workspace(target=repository)) == ()


def test_nested_paths_can_resolve_from_src_and_repository_root(repository: Path) -> None:
    write(
        repository / "service/AGENTS.md",
        "Use `utils/helper.py` and `pyproject.toml`.\n",
    )
    write(repository / "service/src/utils/helper.py")
    write(repository / "pyproject.toml", "[project]\nname='fixture'\nversion='0'\n")
    track(
        repository,
        "service/AGENTS.md",
        "service/src/utils/helper.py",
        "pyproject.toml",
    )

    assert check_workspace(workspace=build_workspace(target=repository)) == ()


def test_github_annotations_escape_properties() -> None:
    diagnostic = Diagnostic(
        document=Path("dir,name/AGENTS.md"),
        line=2,
        column=3,
        rule="path-exists",
        severity=Severity.ERROR,
        message="bad%path\nnext",
    )

    output = render_github(diagnostics=(diagnostic,))

    assert "file=dir%2Cname/AGENTS.md" in output
    assert "bad%25path%0Anext" in output


def test_links_skip_external_and_reject_escape_type_and_directory_anchor(repository: Path) -> None:
    write(repository / "AGENTS.md")
    write(repository / "docs/guide.md")
    track(repository, "AGENTS.md", "docs/guide.md")
    workspace = build_workspace(target=repository)

    def reference(value: str) -> Reference:
        return Reference(
            document=Path("AGENTS.md"),
            line=1,
            column=1,
            kind=ReferenceKind.MARKDOWN_LINK,
            value=value,
            candidate_scopes=(Path("."),),
        )

    assert resolve_link(reference=reference("https://example.com"), workspace=workspace) == ()
    assert resolve_link(reference=reference("../outside.md"), workspace=workspace)[0].rule == (
        "link-target"
    )
    assert resolve_link(reference=reference("docs/guide.md/"), workspace=workspace)[0].rule == (
        "link-target"
    )
    directory_anchor = resolve_link(
        reference=reference("docs/#setup"),
        workspace=workspace,
    )
    assert directory_anchor[0].rule == "document-anchor"
    assert "cannot target a directory" in directory_anchor[0].message


def test_reusable_workflow_has_strict_input_and_exact_release() -> None:
    workflow = Path(".github/workflows/check.yml").read_text(encoding="utf-8")
    data = yaml.load(workflow, Loader=yaml.BaseLoader)

    assert data["on"]["workflow_call"]["inputs"]["strict"]["default"] == "false"
    assert "agentslint==0.1.0" in workflow
    assert "--strict" in workflow
    assert "permissions:\n  contents: read" in workflow


def test_ci_cd_workflow_separates_quality_and_release_gated_deployment() -> None:
    workflow_path = Path(".github/workflows/ci_cd.yaml")
    workflow = workflow_path.read_text(encoding="utf-8")
    data = yaml.load(workflow, Loader=yaml.BaseLoader)

    assert not Path(".github/workflows/ci.yml").exists()
    assert data["name"] == "CI/CD"
    assert data["on"]["push"]["tags"] == ["v*"]
    assert "release" not in data["on"]
    assert data["env"] == {"UV_VERSION": "0.11.16", "PYTHON_VERSION": "3.11"}
    assert data["jobs"]["build"]["needs"] == ["test", "quality"]
    setup_uv_steps = [
        step
        for job in ("test", "quality", "build", "deploy")
        for step in data["jobs"][job]["steps"]
        if step.get("uses", "").startswith("astral-sh/setup-uv@")
    ]
    assert all(step["with"]["version"] == "${{ env.UV_VERSION }}" for step in setup_uv_steps)
    assert all(
        step["with"]["python-version"] == "${{ env.PYTHON_VERSION }}" for step in setup_uv_steps[1:]
    )
    assert [step["run"] for step in data["jobs"]["quality"]["steps"] if "run" in step] == [
        "uv sync --locked --all-groups",
        "uv run --frozen ruff check .",
        "uv run --frozen ruff format --check .",
        "uv run --frozen ty check",
        "uv run --frozen agentslint check . --strict",
        "uv run --frozen pre-commit run --all-files --show-diff-on-failure",
    ]
    assert any(
        step.get("name") == "Verify tag matches package version"
        for step in data["jobs"]["build"]["steps"]
    )
    deploy = data["jobs"]["deploy"]
    assert deploy["needs"] == "build"
    assert deploy["permissions"]["contents"] == "write"
    assert deploy["permissions"]["id-token"] == "write"
    assert deploy["env"]["GH_REPO"] == "${{ github.repository }}"
    assert "refs/tags/v" in deploy["if"]
    assert "actions/upload-artifact@" not in workflow
    assert "actions/download-artifact@" not in workflow
    assert any(step.get("uses", "").startswith("actions/checkout@") for step in deploy["steps"])
    assert any(step.get("run") == "uv build" for step in deploy["steps"])
    assert any(
        step.get("uses", "").startswith("pypa/gh-action-pypi-publish@") for step in deploy["steps"]
    )
    run_steps = [step["run"] for step in deploy["steps"] if "run" in step]
    assert any("gh release create" in step and "--draft" in step for step in run_steps)
    assert any("gh release upload" in step and "--clobber" in step for step in run_steps)
    assert any("gh release edit" in step and "--draft=false" in step for step in run_steps)
    notification = deploy["steps"][-1]
    assert "always()" in notification["if"]
    assert notification["uses"].startswith("jyablonski/actions/deploy-notification@")
    assert notification["with"]["slack-webhook"] == "${{ secrets.SLACK_WEBHOOK_URL }}"


def test_precommit_config_covers_code_yaml_and_agents() -> None:
    config = yaml.safe_load(Path(".pre-commit-config.yaml").read_text(encoding="utf-8"))
    hooks = {hook["id"]: hook for repository in config["repos"] for hook in repository["hooks"]}

    assert not Path(".pre-commit-hooks.yaml").exists()
    assert {
        "ruff-check",
        "ruff-format",
        "ty",
        "yamlfix",
        "yamllint",
        "agentslint",
    } <= hooks.keys()
    assert hooks["agentslint"]["entry"] == ".venv/bin/python -m agentslint check . --strict"
    assert hooks["agentslint"]["language"] == "system"
    assert hooks["agentslint"]["always_run"] is True
    assert hooks["agentslint"]["pass_filenames"] is False


def test_release_target_only_creates_and_pushes_tag() -> None:
    makefile = Path("Makefile").read_text(encoding="utf-8")

    assert 'git tag --annotate "$(VERSION)"' in makefile
    assert 'git push origin "$(VERSION)"' in makefile
    assert '".github/workflows/check.yml must pin agentslint==$$tag_version"' in makefile
    assert "gh release create" not in makefile
    assert "$(MAKE) build" not in makefile


def test_lotus_sized_fixture_stays_under_performance_budget(repository: Path) -> None:
    paths = []
    for index in range(8):
        document = f"services/service-{index}/AGENTS.md"
        target = f"services/service-{index}/src/app.py"
        lines = [f"Use `src/app.py`. <!-- {line} -->" for line in range(270)]
        write(repository / document, "\n".join(lines) + "\n")
        write(repository / target)
        paths.extend((document, target))
    track(repository, *paths)

    started = time.perf_counter()
    diagnostics = check_workspace(workspace=build_workspace(target=repository))
    elapsed = time.perf_counter() - started

    assert diagnostics == ()
    assert elapsed < 30.0


def test_module_entry_point_is_installed() -> None:
    result = subprocess.run(
        [".venv/bin/python", "-m", "agentslint", "--help"],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0
    assert "agentslint" in result.stdout

    version_result = subprocess.run(
        [".venv/bin/python", "-m", "agentslint", "--version"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert version_result.returncode == 0
    assert version_result.stdout.strip() == f"agentslint {__version__}"
    assert __version__ == version("agentslint")
