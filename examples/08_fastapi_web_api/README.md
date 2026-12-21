# Example 08 — FastAPI Web API Pattern (`paginate` & Dependency Helpers)

Shows how to wire `rusty_alchemy` cleanly into FastAPI / Litestar web endpoints:

- `session_dependency(SessionLocal)` for automatic commit / rollback / close per request
- `db.paginate(...)` and `paginate(session, ...)` returning `Page` metadata (`items`, `total`, `page`, `pages`, `has_next`)
- `.model_dump()` for clean JSON response payloads
- Optional `create_fastapi_app()` helper ready for `uvicorn` when `fastapi` is installed

## Run Standalone Demo

```bash
python examples/08_fastapi_web_api/main.py
```

## Run with FastAPI + Uvicorn (Optional)

```bash
pip install fastapi uvicorn
uvicorn examples.08_fastapi_web_api.main:create_fastapi_app --factory --reload
```
