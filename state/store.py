"""État persistant en SQLite : ce qui permet de reprendre après un crash sans doublon.

- done   : clés des décisions déjà écrites (on ne les retraite pas)
- outbox : décisions à écrire ; une écriture échouée reste là et repart au cycle suivant
- cursor : date de la dernière lecture des opportunités
"""

import json
import os
import sqlite3
from datetime import datetime

DB_PATH = os.getenv("STATE_DB", "state.db")


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.execute("CREATE TABLE IF NOT EXISTS done (key TEXT PRIMARY KEY, at TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS outbox (key TEXT PRIMARY KEY, kind TEXT, payload TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT)")
    return conn


# ----- décisions déjà traitées -----
def is_done(key: str) -> bool:
    with _conn() as c:
        return c.execute("SELECT 1 FROM done WHERE key = ?", (key,)).fetchone() is not None


def mark_done(key: str) -> None:
    with _conn() as c:
        c.execute("INSERT OR IGNORE INTO done VALUES (?, ?)", (key, datetime.now().isoformat()))


# ----- outbox -----
def outbox_put(key: str, kind: str, payload: dict) -> None:
    with _conn() as c:
        c.execute("INSERT OR REPLACE INTO outbox VALUES (?, ?, ?)", (key, kind, json.dumps(payload)))


def outbox_pending() -> list[tuple[str, str, dict]]:
    with _conn() as c:
        rows = c.execute("SELECT key, kind, payload FROM outbox").fetchall()
    return [(k, kind, json.loads(p)) for k, kind, p in rows]


def outbox_remove(key: str) -> None:
    with _conn() as c:
        c.execute("DELETE FROM outbox WHERE key = ?", (key,))


# ----- curseur -----
def get_cursor() -> datetime | None:
    with _conn() as c:
        row = c.execute("SELECT value FROM meta WHERE name = 'cursor'").fetchone()
    return datetime.fromisoformat(row[0]) if row else None


def set_cursor(ts: datetime) -> None:
    with _conn() as c:
        c.execute("INSERT OR REPLACE INTO meta VALUES ('cursor', ?)", (ts.isoformat(),))
