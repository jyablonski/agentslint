# Repository instructions

Read the [development guide](docs/development.md#setup) before making changes.

The application entry point is `src/example_app/main.py`.

Frontend-specific instructions live in [`services/frontend/AGENTS.md`](services/frontend/AGENTS.md).

Run the repository checks from the repository root:

```bash
python scripts/check.py
pytest checks/example.py::test_example
make verify
```
