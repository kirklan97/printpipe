"""SQLite store shared by all agents. Every state change is logged in `events`."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from .workflow import Status, check_transition, GateError  # noqa: F401

DEFAULT_DB = Path("printpipe.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS candidates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    source_url TEXT,
    status TEXT NOT NULL DEFAULT 'DISCOVERED',
    -- demand evidence from the Trend Scout
    est_monthly_demand REAL,
    competitor_count INTEGER,
    median_competitor_price REAL,
    -- model + license from the STL Finder
    model_url TEXT,
    license_raw TEXT,
    license_state TEXT,
    license_notes TEXT,
    ip_flags TEXT,
    scout_json TEXT,
    -- economics
    inputs_json TEXT,
    result_json TEXT,
    verdict TEXT,
    -- gates
    test_print_passed INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    candidate_id INTEGER NOT NULL,
    ts REAL NOT NULL,
    actor TEXT NOT NULL,
    from_status TEXT,
    to_status TEXT,
    note TEXT
);
"""

_UPDATABLE = {
    "title", "source_url", "est_monthly_demand", "competitor_count",
    "median_competitor_price", "model_url", "license_raw", "license_state",
    "license_notes", "ip_flags", "scout_json", "inputs_json", "result_json", "verdict",
    "test_print_passed",
}


class DB:
    def __init__(self, path: str | Path = DEFAULT_DB):
        self.conn = sqlite3.connect(str(path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(candidates)")}
        if "scout_json" not in cols:  # migrate databases created before the Scout existed
            self.conn.execute("ALTER TABLE candidates ADD COLUMN scout_json TEXT")
            self.conn.commit()

    def add_candidate(self, title: str, actor: str = "human", **fields) -> int:
        now = time.time()
        cur = self.conn.execute(
            "INSERT INTO candidates (title, created_at, updated_at) VALUES (?,?,?)",
            (title, now, now),
        )
        cid = cur.lastrowid
        self.conn.commit()
        if fields:
            self.update(cid, **fields)
        self._log(cid, actor, None, Status.DISCOVERED.value, "created")
        return cid

    def get(self, cid: int) -> dict:
        row = self.conn.execute("SELECT * FROM candidates WHERE id=?", (cid,)).fetchone()
        if row is None:
            raise KeyError(f"No candidate {cid}")
        return dict(row)

    def update(self, cid: int, **fields) -> None:
        bad = set(fields) - _UPDATABLE
        if bad:
            raise ValueError(f"Not updatable: {bad}")
        if not fields:
            return
        cols = ", ".join(f"{k}=?" for k in fields)
        vals = [json.dumps(v) if isinstance(v, (dict, list)) else v for v in fields.values()]
        self.conn.execute(
            f"UPDATE candidates SET {cols}, updated_at=? WHERE id=?",
            (*vals, time.time(), cid),
        )
        self.conn.commit()

    def advance(self, cid: int, new: Status, actor: str, note: str = "") -> None:
        row = self.get(cid)
        check_transition(row, new, actor)
        self.conn.execute(
            "UPDATE candidates SET status=?, updated_at=? WHERE id=?",
            (new.value, time.time(), cid),
        )
        self.conn.commit()
        self._log(cid, actor, row["status"], new.value, note)

    def list(self, status: Status | None = None) -> list[dict]:
        if status:
            rows = self.conn.execute(
                "SELECT * FROM candidates WHERE status=? ORDER BY id", (status.value,)
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM candidates ORDER BY id").fetchall()
        return [dict(r) for r in rows]

    def events(self, cid: int) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM events WHERE candidate_id=? ORDER BY id", (cid,)
        ).fetchall()
        return [dict(r) for r in rows]

    def _log(self, cid, actor, frm, to, note):
        self.conn.execute(
            "INSERT INTO events (candidate_id, ts, actor, from_status, to_status, note) VALUES (?,?,?,?,?,?)",
            (cid, time.time(), actor, frm, to, note),
        )
        self.conn.commit()
