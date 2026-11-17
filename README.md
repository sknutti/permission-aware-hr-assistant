# permission-aware-hr-assistant

A permission-aware RAG assistant for HR-style data. Synthetic data only, with no real people.

## Development

```sh
uv sync --all-packages
uv run ruff check . && uv run ty check && uv run pyright && uv run pytest
uv run hr-synth
```
