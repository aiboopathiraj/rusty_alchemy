"""Beginner Example 08: FastAPI Dependency Pattern, Pagination, and JSON Serialization."""

from __future__ import annotations

import contextlib
from typing import Annotated

from rusty_alchemy import (
    Database,
    DeclarativeBase,
    Mapped,
    MetaData,
    Session,
    mapped_column,
    select,
    sessionmaker,
)
from rusty_alchemy.ext.fastapi import paginate, session_dependency


def build_models():
    class Base(DeclarativeBase):
        metadata = MetaData()

    class Product(Base):
        __tablename__ = "products"
        id: Mapped[int] = mapped_column(primary_key=True)
        name: Mapped[str]
        price: Mapped[float]
        in_stock: Mapped[bool] = mapped_column(default=True)

    return Base, Product


def create_fastapi_app(url: str = "sqlite:///app.db"):
    """Optional FastAPI app factory for `uvicorn ... --factory`."""
    from fastapi import Depends, FastAPI

    Base, Product = build_models()
    db = Database(url)
    Base.metadata.create_all(db.engine)
    SessionLocal = sessionmaker(bind=db.engine)
    get_session = session_dependency(SessionLocal)

    app = FastAPI(title="rusty_alchemy Store API")

    session_dep = Depends(get_session)

    @app.get("/products")
    def list_products(
        session: Annotated[Session, session_dep],
        page: int = 1,
        per_page: int = 10,
    ):
        res = paginate(
            session,
            select(Product).order_by(Product.id.asc()),
            page=page,
            per_page=per_page,
        )
        return res.to_dict()

    @app.post("/products")
    def create_product(
        name: str,
        price: float,
        session: Annotated[Session, session_dep],
    ):
        item = Product(name=name, price=price)
        session.add(item)
        session.flush()
        return item.model_dump()

    return app


def main() -> None:
    Base, Product = build_models()
    with Database.memory() as db:
        Base.metadata.create_all(db.engine)
        SessionLocal = sessionmaker(bind=db.engine)
        get_session = session_dependency(SessionLocal)

        # Simulate a POST request creating 12 products inside a managed FastAPI dependency session
        post_gen = get_session()
        post_session = next(post_gen)
        post_session.add_all(
            [Product(name=f"Gadget {i}", price=9.99 + i) for i in range(1, 13)]
        )
        with contextlib.suppress(StopIteration):
            next(post_gen)  # Dependency automatically committed and closed!

        # Simulate a GET /products?page=2&per_page=5 request
        get_gen = get_session()
        get_session_obj = next(get_gen)
        page2 = paginate(
            get_session_obj,
            select(Product).order_by(Product.id.asc()),
            page=2,
            per_page=5,
        )
        payload = page2.to_dict()
        print("Page metadata:", {k: v for k, v in payload.items() if k != "items"})
        print("Page 2 item names:", [item["name"] for item in payload["items"]])
        with contextlib.suppress(StopIteration):
            next(get_gen)


if __name__ == "__main__":
    main()
