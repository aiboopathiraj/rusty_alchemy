"""Beginner Example 01: Simple Todo CRUD with Database, Model, and Field."""

from __future__ import annotations

from rusty_alchemy import Database, Field, Model


class Todo(Model):
    __tablename__ = "ex01_todos"

    id: int | None = Field(primary_key=True, default=None)
    title: str
    done: bool = False
    priority: int = 1


def main() -> None:
    # 1. Open a SQLite database in memory (use Database("sqlite:///todos.db") for a file)
    with Database.memory() as db:
        db.create_tables(Todo)

        # 2. Save a single item or batch-insert a list
        first = db.save(Todo(title="Learn rusty_alchemy", priority=2))
        db.save_all(
            [
                Todo(title="Write my first Model", done=True),
                Todo(title="Ship fast queries"),
            ]
        )

        # 3. Look up by primary key, filter by columns, or fetch all
        fetched = db.get(Todo, first.id)
        pending = db.find(Todo, done=False, order_by=Todo.priority.desc())
        print("Fetched by ID:", fetched)
        print("Pending count:", len(pending))

        # 4. Update an attribute and save again
        assert fetched is not None
        fetched.done = True
        db.save(fetched)
        print("Updated todo:", fetched.to_dict())

        # 5. Delete an item by instance
        deleted_rows = db.delete(pending[-1])
        print("Deleted rows:", deleted_rows)
        print("Remaining count:", db.count(Todo))

    # 6. Attributes stay plain Python values even after closing the database!
    print("Still readable after close:", fetched.title, "done =", fetched.done)


if __name__ == "__main__":
    main()
