import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_DB_PATH = Path("output/audit.db")


def get_connection(db_path: Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


def init_db(db_path: Path = DEFAULT_DB_PATH) -> None:
    with get_connection(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS visited_urls (
                url TEXT PRIMARY KEY,
                status TEXT NOT NULL,
                crawled_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS scanned_pdfs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT UNIQUE NOT NULL,
                source_page_url TEXT DEFAULT '',
                file_hash TEXT,
                filename TEXT,
                status TEXT NOT NULL,          -- clean, flagged, error, timeout, duplicate
                error_msg TEXT,
                findings_json TEXT,            -- JSON list of {page, text, bbox, screenshot}
                saved_pdf_path TEXT,
                scanned_at TEXT NOT NULL,
                review_status TEXT DEFAULT 'pending', -- pending, high_risk, confirmed, false_positive
                review_note TEXT DEFAULT ''
            );

            CREATE INDEX IF NOT EXISTS idx_scanned_hash ON scanned_pdfs(file_hash);
            CREATE INDEX IF NOT EXISTS idx_scanned_status ON scanned_pdfs(status);
            CREATE INDEX IF NOT EXISTS idx_review_status ON scanned_pdfs(review_status);
            """
        )
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(scanned_pdfs)").fetchall()}
        if "source_page_url" not in cols:
            conn.execute("ALTER TABLE scanned_pdfs ADD COLUMN source_page_url TEXT DEFAULT ''")


def load_visited_urls(db_path: Path = DEFAULT_DB_PATH) -> set:
    with get_connection(db_path) as conn:
        rows = conn.execute("SELECT url FROM visited_urls").fetchall()
        return {r["url"] for r in rows}


def load_scanned_hashes(db_path: Path = DEFAULT_DB_PATH) -> set:
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT DISTINCT file_hash FROM scanned_pdfs WHERE file_hash IS NOT NULL AND status IN ('clean', 'flagged')"
        ).fetchall()
        return {r["file_hash"] for r in rows}


def mark_url_visited(url: str, status: str, db_path: Path = DEFAULT_DB_PATH) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    with get_connection(db_path) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO visited_urls (url, status, crawled_at) VALUES (?, ?, ?)",
            (url, status, now),
        )


def save_pdf_result(
    url: str,
    file_hash: Optional[str],
    filename: str,
    status: str,
    error_msg: Optional[str] = None,
    findings: Optional[List[Dict[str, Any]]] = None,
    saved_pdf_path: Optional[str] = None,
    source_page_url: str = "",
    db_path: Path = DEFAULT_DB_PATH,
) -> None:
    now = datetime.now().isoformat(timespec="seconds")
    findings_json = json.dumps(findings, ensure_ascii=False) if findings else None
    with get_connection(db_path) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO scanned_pdfs
                (url, source_page_url, file_hash, filename, status, error_msg, findings_json, saved_pdf_path, scanned_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (url, source_page_url, file_hash, filename, status, error_msg, findings_json, saved_pdf_path, now),
        )


def update_review(
    record_id: int,
    review_status: str,
    review_note: str,
    db_path: Path = DEFAULT_DB_PATH,
) -> None:
    with get_connection(db_path) as conn:
        conn.execute(
            "UPDATE scanned_pdfs SET review_status = ?, review_note = ? WHERE id = ?",
            (review_status, review_note, record_id),
        )


def get_stats(db_path: Path = DEFAULT_DB_PATH) -> Dict[str, int]:
    if not db_path.exists():
        return {}
    with get_connection(db_path) as conn:
        stats: Dict[str, int] = {}
        stats["visited_urls"] = conn.execute("SELECT COUNT(*) FROM visited_urls").fetchone()[0]
        for st in ("clean", "flagged", "error", "timeout", "duplicate"):
            stats[st] = conn.execute(
                "SELECT COUNT(*) FROM scanned_pdfs WHERE status = ?", (st,)
            ).fetchone()[0]
        for rv in ("pending", "high_risk", "confirmed", "false_positive"):
            stats[f"review_{rv}"] = conn.execute(
                "SELECT COUNT(*) FROM scanned_pdfs WHERE status = 'flagged' AND review_status = ?",
                (rv,),
            ).fetchone()[0]
        return stats


def get_flagged_records(
    review_filter: str = "all", db_path: Path = DEFAULT_DB_PATH
) -> List[Dict[str, Any]]:
    with get_connection(db_path) as conn:
        if review_filter == "all":
            rows = conn.execute(
                "SELECT * FROM scanned_pdfs WHERE status = 'flagged' ORDER BY id ASC"
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM scanned_pdfs WHERE status = 'flagged' AND review_status = ? ORDER BY id ASC",
                (review_filter,),
            ).fetchall()
        return [dict(r) for r in rows]


def get_all_records(db_path: Path = DEFAULT_DB_PATH) -> List[Dict[str, Any]]:
    with get_connection(db_path) as conn:
        rows = conn.execute("SELECT * FROM scanned_pdfs ORDER BY id ASC").fetchall()
        return [dict(r) for r in rows]
