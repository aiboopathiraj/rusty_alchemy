# Example 02 — Relationships Blog (1-to-Many, Many-to-Many, Cascades & Proxy)

Shows how to model connected tables cleanly without SQL N+1 slowdowns:

- **One-to-Many**: `Author` has many `Article`s (`cascade="all, delete-orphan"`)
- **Many-to-Many**: `Article` <-> `Tag` through an association `Table(..., secondary=...)`
- **Eager Loading**: `.include(...)` / `selectinload(...)` (2 batched queries) and `joinedload(...)` (1 SQL `LEFT OUTER JOIN`)
- **Association Proxy**: Access `article.tag_names` directly as strings (`["rust", "orm"]`)

## Run

```bash
python examples/02_relationships_blog/main.py
```
