"""Penyimpanan SQLite: skema, simpan pesan (dengan filter + dedup), retensi."""
from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timedelta

from . import autoreply, kb, outbox, qa
from .filters import classify, identify, msg_uid, parse_pre_text, text_hash

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id           INTEGER PRIMARY KEY,
    msg_id       TEXT NOT NULL UNIQUE,      -- data-id WA, kunci anti-duplikat
    chat_id      TEXT NOT NULL,             -- ...@g.us
    chat_name    TEXT,
    sender_id    TEXT,                      -- participant dari data-id
    sender_name  TEXT,                      -- nama/nomor dari data-pre-plain-text
    from_me      INTEGER NOT NULL DEFAULT 0,
    sent_at      TEXT,                      -- ISO lokal (WIB), bisa NULL kalau gagal parse
    sent_at_raw  TEXT,
    text         TEXT NOT NULL,
    text_hash    TEXT NOT NULL,
    captured_at  TEXT NOT NULL,             -- ISO lokal saat direkam
    summarized_at TEXT                      -- diisi job ringkasan (langkah 3)
);
CREATE INDEX IF NOT EXISTS ix_messages_chat_time ON messages(chat_id, captured_at);
CREATE INDEX IF NOT EXISTS ix_messages_hash ON messages(chat_id, text_hash, captured_at);
CREATE INDEX IF NOT EXISTS ix_messages_unsummarized ON messages(summarized_at) WHERE summarized_at IS NULL;

-- Hanya hitungan, tanpa isi pesan: berapa yang dibuang dan kenapa.
CREATE TABLE IF NOT EXISTS skip_stats (
    day    TEXT NOT NULL,
    reason TEXT NOT NULL,
    count  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, reason)
);

-- chat_id (@g.us) tiap grup allowlist, dipelajari saat grup dibuka.
-- Allowlist dicocokkan lewat chat_id, bukan judul header yang bisa telat berganti.
CREATE TABLE IF NOT EXISTS chat_groups (
    chat_id   TEXT PRIMARY KEY,
    chat_name TEXT NOT NULL
);

-- Kapan terakhir tiap grup dikunjungi (untuk full_visit_hours).
CREATE TABLE IF NOT EXISTS chat_visits (
    chat_name  TEXT PRIMARY KEY,
    visited_at TEXT NOT NULL
);

-- Tanda "collector masih hidup", dibaca MCP server.
CREATE TABLE IF NOT EXISTS heartbeat (
    name TEXT PRIMARY KEY,
    at   TEXT NOT NULL
);
"""

TS_FMT = "%Y-%m-%dT%H:%M:%S"


def connect(path: str) -> sqlite3.Connection:
    if path != ":memory:":
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")  # collector dan MCP server memakai DB yang sama
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA secure_delete=ON")  # isi yang dihapus ditimpa nol
    conn.executescript(SCHEMA)
    outbox.init(conn)
    kb.init(conn)
    autoreply.init(conn)
    qa.init(conn)
    if path != ":memory:":
        os.chmod(path, 0o600)
    return conn


def _bump_skip(conn: sqlite3.Connection, day: str, reason: str) -> None:
    conn.execute(
        "INSERT INTO skip_stats(day, reason, count) VALUES (?, ?, 1) "
        "ON CONFLICT(day, reason) DO UPDATE SET count = count + 1",
        (day, reason),
    )


def store(
    conn: sqlite3.Connection,
    raw: dict,
    now: datetime,
    *,
    allowed_chats: set[str] | None = None,
    min_chars: int = 3,
    dup_window_hours: int = 24,
    date_order: str = "DMY",
    extra_noise: set[str] | None = None,
    max_age_days: int | None = None,
) -> str:
    """Simpan satu pesan mentah dari observer.

    Kembalikan "stored" atau alasan dibuang. Tidak ada isi pesan yang ditulis
    ke DB kalau pesan dibuang (hanya hitungan di skip_stats).
    """
    day = now.strftime("%Y-%m-%d")
    reason = classify(raw, min_chars, extra_noise)
    chat_name = (raw.get("chat_name") or "").strip() or None
    if reason is None and allowed_chats is not None:
        if not chat_name or chat_name.casefold() not in allowed_chats:
            reason = "di_luar_allowlist"
    pid = identify(raw)
    uid = msg_uid(pid, raw["data_id"]) if pid else None
    if reason is None and conn.execute(
        "SELECT 1 FROM messages WHERE msg_id = ?", (uid,)
    ).fetchone():
        reason = "sudah_ada"
    if reason is None:
        h = text_hash(pid.chat_id, raw["text"])
        since = (now - timedelta(hours=dup_window_hours)).strftime(TS_FMT)
        if conn.execute(
            "SELECT 1 FROM messages WHERE chat_id = ? AND text_hash = ? AND captured_at >= ?",
            (pid.chat_id, h, since),
        ).fetchone():
            reason = "duplikat"
    sent_at, sender_name = parse_pre_text(raw.get("pre_text"), date_order)
    if reason is None and max_age_days is not None and sent_at:
        # Pesan lama yang ikut terbaca saat scroll ke atas: tidak perlu disimpan.
        if sent_at < (now - timedelta(days=max_age_days)).strftime(TS_FMT):
            reason = "terlalu_lama"
    if reason is not None:
        if reason != "sudah_ada":  # sudah_ada wajar (scan ulang), tidak dihitung
            _bump_skip(conn, day, reason)
        conn.commit()
        return reason

    conn.execute(
        """INSERT INTO messages
           (msg_id, chat_id, chat_name, sender_id, sender_name, from_me,
            sent_at, sent_at_raw, text, text_hash, captured_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            uid, pid.chat_id, chat_name, pid.participant, sender_name,
            int(pid.from_me), sent_at, raw.get("pre_text"), raw["text"].strip(),
            text_hash(pid.chat_id, raw["text"]), now.strftime(TS_FMT),
        ),
    )
    conn.commit()
    return "stored"


def known_ids(conn: sqlite3.Connection, ids: list[str]) -> set[str]:
    if not ids:
        return set()
    marks = ",".join("?" * len(ids))
    rows = conn.execute(f"SELECT msg_id FROM messages WHERE msg_id IN ({marks})", ids)
    return {r[0] for r in rows}


def chat_groups(conn: sqlite3.Connection) -> dict[str, str]:
    return {r[0]: r[1] for r in conn.execute("SELECT chat_id, chat_name FROM chat_groups")}


def set_chat_group(conn: sqlite3.Connection, chat_id: str, chat_name: str) -> None:
    conn.execute("DELETE FROM chat_groups WHERE chat_name = ? AND chat_id != ?", (chat_name, chat_id))
    conn.execute(
        "INSERT INTO chat_groups(chat_id, chat_name) VALUES (?, ?) "
        "ON CONFLICT(chat_id) DO UPDATE SET chat_name = excluded.chat_name",
        (chat_id, chat_name),
    )
    conn.commit()


def beat(conn: sqlite3.Connection, now: datetime, name: str = "collector") -> None:
    conn.execute(
        "INSERT INTO heartbeat(name, at) VALUES (?, ?) "
        "ON CONFLICT(name) DO UPDATE SET at = excluded.at",
        (name, now.strftime(TS_FMT)),
    )
    conn.commit()


def last_beat(conn: sqlite3.Connection, name: str = "collector") -> datetime | None:
    row = conn.execute("SELECT at FROM heartbeat WHERE name = ?", (name,)).fetchone()
    return datetime.strptime(row[0], TS_FMT) if row else None


def mark_visited(conn: sqlite3.Connection, chat_name: str, now: datetime) -> None:
    conn.execute(
        "INSERT INTO chat_visits(chat_name, visited_at) VALUES (?, ?) "
        "ON CONFLICT(chat_name) DO UPDATE SET visited_at = excluded.visited_at",
        (chat_name.casefold(), now.strftime(TS_FMT)),
    )
    conn.commit()


def last_visit(conn: sqlite3.Connection, chat_name: str) -> datetime | None:
    row = conn.execute(
        "SELECT visited_at FROM chat_visits WHERE chat_name = ?", (chat_name.casefold(),)
    ).fetchone()
    return datetime.strptime(row[0], TS_FMT) if row else None


def purge(conn: sqlite3.Connection, retention_days: int, now: datetime) -> int:
    """Hapus pesan (dan statistik) lebih tua dari retention_days, menurut waktu kirim."""
    cutoff = now - timedelta(days=retention_days)
    cur = conn.execute(
        "DELETE FROM messages WHERE COALESCE(sent_at, captured_at) < ?",
        (cutoff.strftime(TS_FMT),),
    )
    conn.execute("DELETE FROM skip_stats WHERE day < ?", (cutoff.strftime("%Y-%m-%d"),))
    conn.commit()
    return cur.rowcount


def stats(conn: sqlite3.Connection) -> dict:
    per_chat = conn.execute(
        "SELECT chat_name, COUNT(*) n, MAX(captured_at) last FROM messages "
        "GROUP BY chat_id ORDER BY n DESC"
    ).fetchall()
    skips = conn.execute(
        "SELECT reason, SUM(count) n FROM skip_stats GROUP BY reason ORDER BY n DESC"
    ).fetchall()
    return {
        "per_chat": [dict(r) for r in per_chat],
        "skipped": {r["reason"]: r["n"] for r in skips},
    }
