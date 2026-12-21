# Models & Fields

Models subclass `Model` and use standard Python type annotations.

## Automatic Table Naming & Column Mapping

```python
from datetime import datetime
from rusty_alchemy import Field, Model, String

class UserProfile(Model):
    # __tablename__ defaults to "user_profiles" when omitted
    id: int | None = Field(primary_key=True, default=None)
    username: str = Field(String(50), unique=True, index=True)
    age: int = 18
    active: bool = True
    tags: list[str] = Field(default_factory=list)
    bio: str | None = None
    created_at: datetime = Field(default_factory=datetime.utcnow)
```

### Supported Python Types

| Python Type | SQLite Storage | Hydrated Python Value |
| :--- | :--- | :--- |
| `int` | `INTEGER` | `int` |
| `str` | `TEXT` | `str` |
| `float` | `REAL` | `float` |
| `bool` | `INTEGER` (`0`/`1`) | `bool` |
| `bytes` | `BLOB` | `bytes` |
| `datetime` | `TEXT` (ISO-8601) | `datetime` |
| `dict` / `list` | `TEXT` (JSON) | `dict` / `list` |

## Auto-Generated Helpers

Every `Model` automatically provides:
- Keyword-checked `__init__(...)` with default, `default_factory`, and `@hybrid_property` setter support
- Readable `__repr__()`
- `instance.to_dict(exclude_none=False, include_relationships=False)` and `instance.model_dump(...)`
- `Model.from_dict(mapping)`
- `instance.model_copy(update={...})`
- Value equality (`a == b`)
- Single and composite primary keys (`Model` with multiple `primary_key=True` columns, looked up via `db.get(Model, (pk1, pk2))` or dict)
- Declarative Mixins (`TimestampMixin`) and `@declared_attr` / `@declared_attr.directive`
- Single-table and joined-table polymorphic inheritance via `__mapper_args__` (`polymorphic_on`, `polymorphic_identity`)
