# api

The HR assistant's HTTP API. `POST /summaries/{employee_id}` takes the caller from the JWT
claims API Gateway has already verified, checks `can_summarize` in OpenFGA (403 if not
allowed), then runs the permission-aware retriever on documents about that employee.

```sh
uv run pytest packages/api        # needs OpenFGA on :8080, like the leak test
```
