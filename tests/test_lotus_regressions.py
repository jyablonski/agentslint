from __future__ import annotations

from pathlib import Path

from conftest import track, write

from agentslint.discovery import build_workspace
from agentslint.engine import check_workspace


def test_known_lotus_drift_is_detected(repository: Path) -> None:
    write(
        repository / "services/experiments/AGENTS.md",
        "Use `src/models/topic_extractor.py` and `tests/models/test_topic_extractor.py`.\n",
    )
    write(repository / "services/experiments/src/models/semantic_topic_extractor.py")
    write(repository / "services/experiments/tests/models/test_semantic_topic_extractor.py")

    write(
        repository / "services/dagster/AGENTS.md",
        """Assets live in `src/dagster_project/assets/`.
Run `pytest tests/test_assets.py`.
""",
    )
    write(repository / "services/dagster/src/dagster_project/defs/assets/example.py")
    write(
        repository / "services/dagster/pyproject.toml",
        '[project]\nname="dagster"\nversion="0.0.0"\ndependencies=["pytest"]\n',
    )

    write(
        repository / "services/django/AGENTS.md",
        "Run `pytest tests/test_models.py::TestUserModel`.\n",
    )
    write(
        repository / "services/django/tests/test_models.py",
        "class TestUser:\n    pass\n",
    )
    write(
        repository / "services/django/pyproject.toml",
        '[project]\nname="django"\nversion="0.0.0"\ndependencies=["pytest"]\n',
    )
    paths = [
        path.relative_to(repository).as_posix() for path in repository.rglob("*") if path.is_file()
    ]
    track(repository, *paths)

    diagnostics = check_workspace(workspace=build_workspace(target=repository))

    keyed = {(item.document.as_posix(), item.rule, item.reference) for item in diagnostics}
    assert (
        "services/experiments/AGENTS.md",
        "path-exists",
        "src/models/topic_extractor.py",
    ) in keyed
    assert (
        "services/experiments/AGENTS.md",
        "path-exists",
        "tests/models/test_topic_extractor.py",
    ) in keyed
    assert (
        "services/dagster/AGENTS.md",
        "path-exists",
        "src/dagster_project/assets/",
    ) in keyed
    assert (
        "services/dagster/AGENTS.md",
        "pytest-target",
        "tests/test_assets.py",
    ) in keyed
    assert (
        "services/django/AGENTS.md",
        "pytest-target",
        "pytest tests/test_models.py::TestUserModel",
    ) in keyed
