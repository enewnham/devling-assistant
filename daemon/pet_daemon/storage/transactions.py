import sqlite3
import uuid
from collections.abc import Generator
from contextlib import contextmanager


@contextmanager
def transaction(db: sqlite3.Connection) -> Generator[None]:
    nested = db.in_transaction
    name = "pet_" + uuid.uuid4().hex
    db.execute(f"SAVEPOINT {name}")
    try:
        yield
        db.execute(f"RELEASE {name}")
    except BaseException:
        if nested:
            db.execute(f"ROLLBACK TO {name}")
            db.execute(f"RELEASE {name}")
        else:
            db.rollback()
        raise
