import sqlite3
from pathlib import Path

from ..work.tickets import TicketObservation


class TicketCache:
    def __init__(self, path: Path) -> None:
        path.touch(mode=0o600, exist_ok=True)
        self.db = sqlite3.connect(path)
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version > 1:
            self.db.close()
            raise ValueError("Unsupported ticket cache version")
        if version < 1:
            self.db.executescript(
                "DROP TABLE IF EXISTS tickets; CREATE TABLE tickets(key TEXT PRIMARY KEY,data TEXT NOT NULL); PRAGMA user_version=1;"
            )

    def get(self, key: str) -> TicketObservation | None:
        row = self.db.execute("SELECT data FROM tickets WHERE key=?", (key,)).fetchone()
        return TicketObservation.model_validate_json(row[0]) if row else None

    def save(self, item: TicketObservation) -> None:
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO tickets VALUES (?,?)",
                (item.key, item.model_dump_json()),
            )

    def clear(self) -> None:
        with self.db:
            self.db.execute("DELETE FROM tickets")

    def close(self) -> None:
        self.db.close()
