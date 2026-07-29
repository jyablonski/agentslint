# Repository instructions

## Purpose

agentslint is a Python CLI that statically validates referential integrity in tracked `AGENTS.md` files. It must remain read-only with respect to the repository being checked and must never execute documented commands, import application code, install target-project dependencies, or access external URLs.

## Setup and validation

- Run `make setup` to create or refresh the locked development environment.
- Run `make test` for the complete pytest suite and coverage gate.
- Run `make quality` for Ruff, ty, YAML checks, and the strict agentslint self-check.
- Run `make build` to create the wheel and source distribution.
- Keep supported Python versions and package metadata in `pyproject.toml`.

## Project layout

- CLI argument and exit-code handling lives in `src/agentslint/cli.py`.
- Repository discovery and the immutable workspace index live in `src/agentslint/discovery.py` and `src/agentslint/workspace.py`.
- Markdown extraction lives in `src/agentslint/markdown.py`.
- Validation orchestration and registered rules live in `src/agentslint/engine.py`.
- Resolver implementations live under `src/agentslint/resolvers/`.
- Normal tests live under `tests/`; end-to-end repository fixtures live under `tests/fixtures/e2e/`.
- Resolver contribution guidance lives in `docs/adding-a-resolver.md`.

## Implementation conventions

- Use keyword-only parameters for functions where possible.
- Preserve the existing immutable `Reference` and `Diagnostic` contracts.
- Return tuples of diagnostics and use `resolvers.base.diagnostic` for consistent source locations.
- Read repository files through `Workspace` so boundary, size, encoding, parsing, and caching protections remain active.
- Treat confirmed stale references as errors and genuinely ambiguous or unsupported constructs as warnings.
- Prefer a narrow resolver extension over a general plugin interface during the `0.x` series.
- Register new diagnostic rules in the engine and add advisory rules to configuration only when severity overrides are safe.
- Do not weaken validation globally to accommodate an example; use an exact, reasoned ignore when the example is intentional.

## Tests

- Add focused valid, invalid, ambiguous, nested-scope, and hostile-input tests for resolver changes.
- Extend the end-to-end fixtures when behavior crosses extraction, discovery, configuration, or CLI boundaries.
- Assert rule, severity, reference, and useful message content rather than only diagnostic counts.
- Never make a safety test execute repository content.
- Maintain the coverage floor configured in `pyproject.toml`.

## Documentation

- Keep `README.md` accurate for both GitHub and PyPI.
- Update `docs/adding-a-resolver.md` when resolver wiring or contributor expectations change.
- Do not claim support for syntax that is only partially or heuristically validated.
- Keep prose paragraphs and list items on one logical line.

## Releases

- Keep repository hooks in `.pre-commit-config.yaml`; this repository does not publish remote hook metadata.
- Treat `pyproject.toml` as the package-version source of truth and read the installed version through distribution metadata.
- The package version must be committed to `pyproject.toml` and `uv.lock` on synchronized `main` before release.
- Run `make release VERSION=v0.1.0` with the matching version to create and push an annotated tag.
- The tag triggers `.github/workflows/ci_cd.yaml`, which validates, builds, uploads GitHub Release assets, and publishes to PyPI.
- Never bypass the clean-tree, branch, version, or remote synchronization checks in the release target.
