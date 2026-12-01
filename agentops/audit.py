import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


class AuditLog:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS event (
                    correlation_id TEXT NOT NULL,
                    sequence INTEGER NOT NULL,
                    timestamp TEXT NOT NULL,
                    phase TEXT NOT NULL,
                    attempt INTEGER NOT NULL,
                    detail TEXT NOT NULL,
                    PRIMARY KEY (correlation_id, sequence)
                )
            """)

    def append(self, correlation_id: str, sequence: int, phase: str, attempt: int, detail: dict) -> None:
        timestamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO event VALUES (?, ?, ?, ?, ?, ?)",
                       (correlation_id, sequence, timestamp, phase, attempt, json.dumps(detail, sort_keys=True)))

    def trace(self, correlation_id: str) -> list[dict]:
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute(
                "SELECT sequence, timestamp, phase, attempt, detail FROM event WHERE correlation_id = ? ORDER BY sequence",
                (correlation_id,),
            ).fetchall()
        return [
            {"sequence": sequence, "timestamp": timestamp, "phase": phase, "attempt": attempt,
             "detail": json.loads(detail)}
            for sequence, timestamp, phase, attempt, detail in rows
        ]
