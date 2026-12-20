from datetime import datetime
import pytest

from rusty_alchemy import (
    Database,
    Field,
    IntegrityError,
    Model,
    MultipleResultsFound,
    NoResultFound,
    String,
    select,
)


class Item(Model):
    __tablename__ = "dx_items"

    id: int | None = Field(primary_key=True, default=None)
    name: str = Field(String(80), index=True)
    sku: str = Field(unique=True)
    quantity: int = 0
    active: bool = True
    tags: list[str] = Field(default_factory=list)
    meta: dict[str, str] | None = None
    created_at: datetime = Field(default_factory=lambda: datetime(2026, 12, 20, 12, 0, 0))


def test_easy_crud_and_rich_python_types() -> None:
    db = Database.memory()
    db.create_tables(Item)

    item = Item(
        name="Rust Book",
        sku="BK-001",
        quantity=5,
        tags=["rust", "orm"],
        meta={"format": "hardcover"},
    )
    saved = db.save(item)
    assert saved.id == 1

    fetched = db.get(Item, 1)
    assert fetched is not None
    assert fetched.name == "Rust Book"
    assert fetched.active is True
    assert fetched.tags == ["rust", "orm"]
    assert fetched.meta == {"format": "hardcover"}
    assert isinstance(fetched.created_at, datetime)

    # Auto repr, to_dict, from_dict, model_copy
    assert "Item(id=1, name='Rust Book'" in repr(fetched)
    d = fetched.to_dict()
    assert d["sku"] == "BK-001"
    copied = fetched.model_copy(update={"id": None, "sku": "BK-002", "quantity": 10})
    assert copied.id is None
    assert copied.quantity == 10
    db.save(copied)

    # Modify and re-save (UPDATE path)
    fetched.quantity = 99
    db.save(fetched)
    assert db.get(Item, 1).quantity == 99

    # find / find_one / one / all / count / delete
    assert db.count(Item) == 2
    assert len(db.find(Item, name="Rust Book")) == 2
    assert db.find_one(Item, sku="BK-002").quantity == 10
    assert db.find_one(Item, sku="MISSING") is None

    with pytest.raises(MultipleResultsFound):
        db.one(Item, name="Rust Book")
    with pytest.raises(NoResultFound):
        db.one(Item, sku="MISSING")

    # Tier 2 fluent SQL expression directly on Model class attributes
    high_qty = db.scalars(
        select(Item).where(Item.quantity >= 50).order_by(Item.id.desc())
    ).all()
    assert [x.sku for x in high_qty] == ["BK-001"]

    assert db.delete(copied) == 1
    assert db.count(Item) == 1

    # No DetachedInstanceError after Database closes!
    db.close()
    assert fetched.name == "Rust Book"
    assert fetched.tags == ["rust", "orm"]


def test_save_all_batch_and_transactions() -> None:
    with Database.memory() as db:
        db.create_tables(Item)

        batch = [Item(name=f"Item {i}", sku=f"SKU-{i}", active=(i % 2 == 0)) for i in range(500)]
        db.save_all(batch)
        assert batch[0].id == 1
        assert batch[-1].id == 500
        assert db.count(Item, active=True) == 250

        with pytest.raises(IntegrityError):
            with db.transaction():
                db.save(Item(name="Valid", sku="NEW-1"))
                # Duplicate SKU triggers IntegrityError -> transaction rolls back NEW-1 too
                db.save(Item(name="Dup", sku="SKU-0"))

        assert db.find_one(Item, sku="NEW-1") is None
