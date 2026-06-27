"""
db.py
SQLite database initialisation, connection helpers, and all CRUD operations.
"""

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from utils.config_loader import settings
from utils.logger import get_logger

log = get_logger(__name__)

_lock = threading.Lock()


def _db_path() -> str:
    p = Path(settings.db_full_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    return str(p)


@contextmanager
def get_connection():
    """Yield a sqlite3 connection with WAL mode and foreign keys."""
    conn = sqlite3.connect(_db_path(), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ── Schema creation ────────────────────────────────────────────────────
_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    username        TEXT    UNIQUE NOT NULL,
    password_hash   TEXT    NOT NULL,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS cv_profiles (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER NOT NULL REFERENCES users(id),
    filename        TEXT,
    raw_text        TEXT,
    parsed_json     TEXT,
    embedding_json  TEXT,
    uploaded_at     TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS jobs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER NOT NULL REFERENCES users(id),
    source          TEXT,
    external_id     TEXT,
    title           TEXT,
    company         TEXT,
    location        TEXT,
    url             TEXT,
    description     TEXT,
    summary         TEXT,
    match_score     REAL    DEFAULT 0.0,
    keyword_score   REAL    DEFAULT 0.0,
    semantic_score  REAL    DEFAULT 0.0,
    category        TEXT    DEFAULT 'Unknown',
    embedding_json  TEXT,
    scraped_at      TEXT    NOT NULL DEFAULT (datetime('now')),
    UNIQUE(user_id, source, external_id)
);

CREATE INDEX IF NOT EXISTS idx_jobs_user_url ON jobs(user_id, url);
CREATE INDEX IF NOT EXISTS idx_jobs_user_score ON jobs(user_id, match_score);
CREATE INDEX IF NOT EXISTS idx_jobs_user_category ON jobs(user_id, category);

CREATE TABLE IF NOT EXISTS feedback (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER NOT NULL REFERENCES users(id),
    job_id          INTEGER NOT NULL REFERENCES jobs(id),
    rating          INTEGER NOT NULL,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_feedback_user_job ON feedback(user_id, job_id);

CREATE TABLE IF NOT EXISTS search_sessions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER NOT NULL REFERENCES users(id),
    status          TEXT    DEFAULT 'pending',
    query_keywords  TEXT,
    total_found     INTEGER DEFAULT 0,
    started_at      TEXT    NOT NULL DEFAULT (datetime('now')),
    finished_at     TEXT
);

CREATE TABLE IF NOT EXISTS reinforcement_state (
    user_id         INTEGER PRIMARY KEY REFERENCES users(id),
    adjusted_threshold REAL NOT NULL,
    updated_at      TEXT NOT NULL DEFAULT (datetime('now'))
);
"""


def init_db() -> None:
    with get_connection() as conn:
        conn.executescript(_SCHEMA_SQL)
    log.info("Database initialised at %s", _db_path())


# ── User CRUD ──────────────────────────────────────────────────────────
def create_user(username: str, password_hash: str) -> int:
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO users (username, password_hash) VALUES (?, ?)",
            (username, password_hash),
        )
        uid = cur.lastrowid
    log.info("User created: id=%s", uid)
    return uid


def get_user_by_username(username: str) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ?", (username,)
        ).fetchone()
    return dict(row) if row else None


def get_user_by_id(user_id: int) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE id = ?", (user_id,)
        ).fetchone()
    return dict(row) if row else None


# ── CV Profiles ────────────────────────────────────────────────────────
def save_cv_profile(
    user_id: int,
    filename: str,
    raw_text: str,
    parsed_json: str,
    embedding_json: str,
) -> int:
    with get_connection() as conn:
        conn.execute("DELETE FROM cv_profiles WHERE user_id = ?", (user_id,))
        cur = conn.execute(
            """INSERT INTO cv_profiles
               (user_id, filename, raw_text, parsed_json, embedding_json)
               VALUES (?, ?, ?, ?, ?)""",
            (user_id, filename, raw_text, parsed_json, embedding_json),
        )
        pid = cur.lastrowid
    log.info("CV profile saved: profile_id=%s user_id=%s", pid, user_id)
    return pid


def get_cv_profile(user_id: int) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM cv_profiles WHERE user_id = ? ORDER BY uploaded_at DESC LIMIT 1",
            (user_id,),
        ).fetchone()
    return dict(row) if row else None


# ── Jobs ───────────────────────────────────────────────────────────────
def upsert_job(user_id: int, job_data: Dict[str, Any]) -> int:
    """Insert or update a job, with URL-based duplicate detection."""
    with get_connection() as conn:
        # Check for existing job with same URL for this user
        url = job_data.get("url", "").strip()
        if url and not url.startswith("https://www.indeed.com/viewjob?demo=") \
               and not url.startswith("https://www.linkedin.com/jobs/view/demo-"):
            existing = conn.execute(
                "SELECT id FROM jobs WHERE user_id = ? AND url = ? LIMIT 1",
                (user_id, url),
            ).fetchone()
            if existing:
                # Update existing record instead of inserting duplicate
                conn.execute(
                    """UPDATE jobs SET
                        title = ?, company = ?, location = ?,
                        description = ?, summary = ?,
                        match_score = ?, keyword_score = ?,
                        semantic_score = ?, category = ?,
                        embedding_json = ?, scraped_at = datetime('now')
                    WHERE id = ?""",
                    (
                        job_data.get("title", ""),
                        job_data.get("company", ""),
                        job_data.get("location", ""),
                        job_data.get("description", ""),
                        job_data.get("summary", ""),
                        job_data.get("match_score", 0.0),
                        job_data.get("keyword_score", 0.0),
                        job_data.get("semantic_score", 0.0),
                        job_data.get("category", "Unknown"),
                        job_data.get("embedding_json", "[]"),
                        existing["id"],
                    ),
                )
                return existing["id"]

        # Normal upsert by source + external_id
        cur = conn.execute(
            """INSERT INTO jobs
               (user_id, source, external_id, title, company, location,
                url, description, summary, match_score, keyword_score,
                semantic_score, category, embedding_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(user_id, source, external_id) DO UPDATE SET
                   title=excluded.title,
                   company=excluded.company,
                   location=excluded.location,
                   url=excluded.url,
                   description=excluded.description,
                   summary=excluded.summary,
                   match_score=excluded.match_score,
                   keyword_score=excluded.keyword_score,
                   semantic_score=excluded.semantic_score,
                   category=excluded.category,
                   embedding_json=excluded.embedding_json,
                   scraped_at=datetime('now')
            """,
            (
                user_id,
                job_data.get("source", "unknown"),
                job_data.get("external_id", ""),
                job_data.get("title", ""),
                job_data.get("company", ""),
                job_data.get("location", ""),
                job_data.get("url", ""),
                job_data.get("description", ""),
                job_data.get("summary", ""),
                job_data.get("match_score", 0.0),
                job_data.get("keyword_score", 0.0),
                job_data.get("semantic_score", 0.0),
                job_data.get("category", "Unknown"),
                job_data.get("embedding_json", "[]"),
            ),
        )
        jid = cur.lastrowid
    return jid


def get_jobs_for_user(
    user_id: int,
    min_score: float = 0.0,
    limit: int = 100,
    category: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Return matched jobs for a user, optionally filtered by category and min score."""
    query = "SELECT * FROM jobs WHERE user_id = ? AND match_score >= ?"
    params: list = [user_id, min_score]
    if category:
        query += " AND category = ?"
        params.append(category)
    query += " ORDER BY match_score DESC LIMIT ?"
    params.append(limit)
    with get_connection() as conn:
        rows = conn.execute(query, params).fetchall()
    return [dict(r) for r in rows]


def get_job_by_id(job_id: int) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return dict(row) if row else None


def delete_jobs_for_user(user_id: int) -> int:
    """Delete all jobs for a user, return count deleted."""
    with get_connection() as conn:
        cur = conn.execute("DELETE FROM jobs WHERE user_id = ?", (user_id,))
        return cur.rowcount


def count_jobs_for_user(user_id: int) -> int:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT COUNT(*) as cnt FROM jobs WHERE user_id = ?", (user_id,)
        ).fetchone()
    return row["cnt"] if row else 0


# ── Feedback ───────────────────────────────────────────────────────────
def save_feedback(user_id: int, job_id: int, rating: int) -> int:
    with get_connection() as conn:
        # Remove prior feedback on same job from same user
        conn.execute(
            "DELETE FROM feedback WHERE user_id = ? AND job_id = ?",
            (user_id, job_id),
        )
        cur = conn.execute(
            "INSERT INTO feedback (user_id, job_id, rating) VALUES (?, ?, ?)",
            (user_id, job_id, rating),
        )
        fid = cur.lastrowid
    log.info("Feedback saved: feedback_id=%s user=%s job=%s rating=%s", fid, user_id, job_id, rating)
    return fid


def get_feedback_for_user(user_id: int, days: int = 30) -> List[Dict[str, Any]]:
    with get_connection() as conn:
        rows = conn.execute(
            """SELECT f.*, j.match_score, j.category
               FROM feedback f
               JOIN jobs j ON j.id = f.job_id
               WHERE f.user_id = ?
                 AND f.created_at >= datetime('now', ?)
               ORDER BY f.created_at DESC""",
            (user_id, f"-{days} days"),
        ).fetchall()
    return [dict(r) for r in rows]


def get_feedback_for_job(user_id: int, job_id: int) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM feedback WHERE user_id = ? AND job_id = ?",
            (user_id, job_id),
        ).fetchone()
    return dict(row) if row else None


# ── Search Sessions ───────────────────────────────────────────────────
def create_search_session(user_id: int, query_keywords: str) -> int:
    with get_connection() as conn:
        cur = conn.execute(
            "INSERT INTO search_sessions (user_id, status, query_keywords) VALUES (?, 'pending', ?)",
            (user_id, query_keywords),
        )
        sid = cur.lastrowid
    log.info("Search session created: session_id=%s user=%s", sid, user_id)
    return sid


def update_search_session(session_id: int, status: str, total_found: int = 0) -> None:
    finished = datetime.utcnow().isoformat() if status in ("done", "error") else None
    with get_connection() as conn:
        conn.execute(
            """UPDATE search_sessions
               SET status = ?, total_found = ?, finished_at = ?
               WHERE id = ?""",
            (status, total_found, finished, session_id),
        )


def get_search_session(session_id: int) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM search_sessions WHERE id = ?", (session_id,)
        ).fetchone()
    return dict(row) if row else None


def get_latest_session(user_id: int) -> Optional[Dict[str, Any]]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT * FROM search_sessions WHERE user_id = ? ORDER BY started_at DESC LIMIT 1",
            (user_id,),
        ).fetchone()
    return dict(row) if row else None


# ── Reinforcement State ───────────────────────────────────────────────
def get_reinforcement_threshold(user_id: int) -> Optional[float]:
    with get_connection() as conn:
        row = conn.execute(
            "SELECT adjusted_threshold FROM reinforcement_state WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    return row["adjusted_threshold"] if row else None


def set_reinforcement_threshold(user_id: int, threshold: float) -> None:
    with get_connection() as conn:
        conn.execute(
            """INSERT INTO reinforcement_state (user_id, adjusted_threshold, updated_at)
               VALUES (?, ?, datetime('now'))
               ON CONFLICT(user_id) DO UPDATE SET
                   adjusted_threshold = excluded.adjusted_threshold,
                   updated_at = datetime('now')""",
            (user_id, threshold),
        )
    log.info("Reinforcement threshold updated: user=%s threshold=%.4f", user_id, threshold)
