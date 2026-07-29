# Configuration

Zero configuration is the primary path. When repository conventions need to be made explicit, use either a root `agentslint.toml` or `[tool.agentslint]` in the root `pyproject.toml`. Automatic discovery rejects repositories containing both forms so precedence is never hidden.

```toml
[tool.agentslint]
files = ["AGENTS.md", "**/AGENTS.md"]
exclude = ["vendor/**", "generated/**"]
additional-managed-tools = ["kubeconform"]
disabled-managed-tools = ["black"]
dbt-manifests = ["artifacts/manifest.json"]
untracked-roots = ["artifacts", "generated/reference"]

[tool.agentslint.tool-aliases]
dbt = "dbt-core"
http = "httpie"

[tool.agentslint.severity]
scope-ambiguous = "error"

[[tool.agentslint.ignore]]
file = "services/example/AGENTS.md"
rule = "path-exists"
reference = "src/example/{name}.py"
reason = "Illustrative path used to explain the naming convention"
```

In `agentslint.toml`, remove the `tool.agentslint` prefix:

```toml
additional-managed-tools = ["kubeconform"]

[tool-aliases]
dbt = "dbt-core"
```

Pass a nonstandard file explicitly with `--config PATH`.

Configured dbt manifests must be tracked or included through `untracked-roots`.

Ignores are deliberately narrow: they require an instruction file, rule, exact reference, and reason. Add `line = 42` only when duplicate references make the match ambiguous. Stale ignores fail with `error[unused-ignore]` so suppressions cannot accumulate unnoticed.

Only advisory rules can have their severity changed:

- `command-unsupported`
- `scope-ambiguous`
- `shell-syntax`
- `unsupported-template`
