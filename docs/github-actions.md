# GitHub Actions

Run agentslint unconditionally because any repository change can invalidate an unchanged instruction file. Do not add path filters to this job.

```yaml
name: AGENTS.md Integrity

on:
  pull_request:
  push:
    branches: [main]
  merge_group:

permissions:
  contents: read # Required by actions/checkout to read repository files.

jobs:
  agentslint:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          persist-credentials: false
      - uses: astral-sh/setup-uv@c771a70e6277c0a99b617c7a806ffedaca235ff9 # v9.0.0
        with:
          version: "0.11.16"
      - run: uvx --from agentslint==0.1.0 agentslint check . --format github --strict
```

The example pins third-party actions to immutable commit SHAs and agentslint to a reviewed release so CI behavior does not change unexpectedly.
