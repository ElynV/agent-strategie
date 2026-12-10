"""État persistant en SQLite : ce qui permet de reprendre après un crash sans doublon.

- done      : clés déjà traitées (décision écrite, ou opportunité écartée) : on ne les retraite pas
- outbox    : décisions et questions à écrire ; une écriture échouée reste là et repart au cycle suivant
- meta      : date de la dernière lecture des opportunités (le curseur)
- llm_cache : réponses du LLM déjà payées ; même demande = même réponse, 0 token
- watch     : décisions dont la date limite approche (déclencheur « échéance »)
- reminders : rappels d'échéance déjà faits (pour ne pas les refaire)
- written    : copie de référence de CE QUE L'AGENT A ÉCRIT (le gardien compare l'API à ceci)
"""

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime

DB_PATH = os.getenv("STATE_DB", "state.db")


@contextmanager
def _conn():
    """Ouvre la base, valide les changements, puis la ferme toujours (même en cas d'erreur)."""
    conn = sqlite3.connect(DB_PATH)
    try:
        _create_tables(conn)
        yield conn
        conn.commit()
    finally:
        conn.close()


def _create_tables(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS done (key TEXT PRIMARY KEY, at TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS outbox (key TEXT PRIMARY KEY, kind TEXT, payload TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS meta (name TEXT PRIMARY KEY, value TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS llm_cache (key TEXT PRIMARY KEY, response TEXT, at TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS watch (key TEXT PRIMARY KEY, opportunity_id TEXT, "
                 "title TEXT, verdict TEXT, deadline TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS reminders (key TEXT, days INTEGER, PRIMARY KEY (key, days))")
    conn.execute("CREATE TABLE IF NOT EXISTS failures (key TEXT PRIMARY KEY, count INTEGER, last_error TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS written (event_id TEXT PRIMARY KEY, body TEXT, validation TEXT)")
    conn.execute("CREATE TABLE IF NOT EXISTS questioned (event_id TEXT PRIMARY KEY, at TEXT)")


# ----- événements déjà questionnés (une seule question ouverte par événement) -----
def questioned_all() -> set[str]:
    """Événements pour lesquels une question a déjà été posée lors d'un cycle précédent."""
    with _conn() as c:
        return {row[0] for row in c.execute("SELECT event_id FROM questioned").fetchall()}


def questioned_mark(event_id: str) -> None:
    with _conn() as c:
        c.execute("INSERT OR IGNORE INTO questioned VALUES (?, ?)", (event_id, datetime.now().isoformat()))


def questioned_clear(event_id: str) -> None:
    """À appeler quand l'événement est résolu (réponse humaine) : on autorise de nouveau une question."""
    with _conn() as c:
        c.execute("DELETE FROM questioned WHERE event_id = ?", (event_id,))


# ----- clés déjà traitées -----
def is_done(key: str) -> bool:
    with _conn() as c:
        return c.execute("SELECT 1 FROM done WHERE key = ?", (key,)).fetchone() is not None


def mark_done(key: str) -> None:
    with _conn() as c:
        c.execute("INSERT OR IGNORE INTO done VALUES (?, ?)", (key, datetime.now().isoformat()))


def unmark_done(key: str) -> None:
    """Permet de réanalyser une opportunité (ex. « à surveiller » dont l'échéance approche)."""
    with _conn() as c:
        c.execute("DELETE FROM done WHERE key = ?", (key,))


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


def record_failure(key: str, error: str) -> int:
    """Compte les refus d'une écriture ; renvoie le nombre de refus."""
    with _conn() as c:
        c.execute("INSERT INTO failures VALUES (?, 1, ?) ON CONFLICT(key) DO UPDATE SET count = count + 1, "
                  "last_error = excluded.last_error", (key, error[:300]))
        return c.execute("SELECT count FROM failures WHERE key = ?", (key,)).fetchone()[0]


# ----- curseur -----
def get_cursor() -> datetime | None:
    with _conn() as c:
        row = c.execute("SELECT value FROM meta WHERE name = 'cursor'").fetchone()
    return datetime.fromisoformat(row[0]) if row else None


def set_cursor(ts: datetime) -> None:
    with _conn() as c:
        c.execute("INSERT OR REPLACE INTO meta VALUES ('cursor', ?)", (ts.isoformat(),))


def get_meta(name: str) -> str | None:
    with _conn() as c:
        row = c.execute("SELECT value FROM meta WHERE name = ?", (name,)).fetchone()
    return row[0] if row else None


def set_meta(name: str, value: str) -> None:
    with _conn() as c:
        c.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (name, value))


# ----- cache des réponses du LLM -----
def cache_get(key: str) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT response FROM llm_cache WHERE key = ?", (key,)).fetchone()
    return json.loads(row[0]) if row else None


def cache_put(key: str, response: dict) -> None:
    with _conn() as c:
        c.execute("INSERT OR REPLACE INTO llm_cache VALUES (?, ?, ?)",
                  (key, json.dumps(response, ensure_ascii=False), datetime.now().isoformat()))


# ----- échéances à surveiller -----
def watch_put(key: str, opportunity_id: str, title: str, verdict: str, deadline: date | None) -> None:
    with _conn() as c:
        if deadline is None:
            c.execute("DELETE FROM watch WHERE key = ?", (key,))
        else:
            c.execute("INSERT OR REPLACE INTO watch VALUES (?, ?, ?, ?, ?)",
                      (key, opportunity_id, title, verdict, deadline.isoformat()))


def watch_all() -> list[dict]:
    with _conn() as c:
        rows = c.execute("SELECT key, opportunity_id, title, verdict, deadline FROM watch").fetchall()
    return [{"key": k, "opportunity_id": o, "title": t, "verdict": v, "deadline": date.fromisoformat(d)}
            for k, o, t, v, d in rows]


def watch_remove(key: str) -> None:
    with _conn() as c:
        c.execute("DELETE FROM watch WHERE key = ?", (key,))


def reminder_done(key: str, days: int) -> bool:
    with _conn() as c:
        return c.execute("SELECT 1 FROM reminders WHERE key = ? AND days = ?", (key, days)).fetchone() is not None


def mark_reminder(key: str, days: int) -> None:
    with _conn() as c:
        c.execute("INSERT OR IGNORE INTO reminders VALUES (?, ?)", (key, days))


# ----- copie de référence pour le gardien -----
def written_put(event_id: str, body: dict, validation: str = "en_attente") -> None:
    """Mémorise la dernière version que L'AGENT a écrite pour cet événement (source de vérité)."""
    with _conn() as c:
        c.execute("INSERT OR REPLACE INTO written VALUES (?, ?, ?)",
                  (str(event_id), json.dumps(body, ensure_ascii=False), validation))


def written_all() -> list[dict]:
    with _conn() as c:
        rows = c.execute("SELECT event_id, body, validation FROM written").fetchall()
    return [{"event_id": e, "body": json.loads(b), "validation": v} for e, b, v in rows]


def written_set_validation(event_id: str, validation: str) -> None:
    """Un humain a tranché (validée/refusée) : on le note, le gardien ne restaurera plus cet événement."""
    with _conn() as c:
        c.execute("UPDATE written SET validation = ? WHERE event_id = ?", (validation, str(event_id)))
        