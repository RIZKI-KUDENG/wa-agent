"""Antrean pesan keluar. Agen hanya bisa MENGUSULKAN; pesan dikirim collector
setelah usulan disetujui dengan token yang terikat ke teks yang sama persis.

Status: menunggu -> disetujui -> mengirim -> terkirim | gagal
        menunggu/disetujui -> dibatalkan | kedaluwarsa

Tidak ada kirim ulang otomatis: sekali "mengirim", hasilnya terkirim atau gagal.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
from datetime import datetime, timedelta

TS_FMT = "%Y-%m-%dT%H:%M:%S"

SCHEMA = """
CREATE TABLE IF NOT EXISTS outbox (
    id          INTEGER PRIMARY KEY,
    chat_name   TEXT NOT NULL,
    text        TEXT NOT NULL,
    text_hash   TEXT NOT NULL,
    token_hash  TEXT NOT NULL,
    status      TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    approved_at TEXT,
    finished_at TEXT,
    error       TEXT
);
CREATE INDEX IF NOT EXISTS ix_outbox_status ON outbox(status, approved_at);
"""


class OutboxError(Exception):
    """Ditolak; pesannya aman ditampilkan ke agen/pengguna."""


def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()


def _ts(t: datetime) -> str:
    return t.strftime(TS_FMT)


def _clean(text: str) -> str:
    return "\n".join(line.rstrip() for line in text.strip().splitlines())


def init(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(outbox)")}
    if "sumber" not in cols:  # migrasi DB lama
        conn.execute("ALTER TABLE outbox ADD COLUMN sumber TEXT NOT NULL DEFAULT 'manual'")
        conn.commit()


def propose(conn: sqlite3.Connection, chat_name: str, text: str, now: datetime,
            *, max_chars: int = 2000) -> tuple[int, str, str]:
    """Buat usulan. Kembalikan (id, token, teks_bersih)."""
    text = _clean(text)
    if not text:
        raise OutboxError("teks kosong")
    if len(text) > max_chars:
        raise OutboxError(f"teks terlalu panjang ({len(text)} > {max_chars} karakter)")
    token = secrets.token_urlsafe(16)
    cur = conn.execute(
        "INSERT INTO outbox(chat_name, text, text_hash, token_hash, status, created_at) "
        "VALUES (?, ?, ?, ?, 'menunggu', ?)",
        (chat_name, text, _h(text), _h(token), _ts(now)),
    )
    conn.commit()
    return cur.lastrowid, token, text


def count_today(conn: sqlite3.Connection, now: datetime) -> int:
    day = now.strftime("%Y-%m-%d")
    return conn.execute(
        "SELECT COUNT(*) FROM outbox WHERE status IN ('disetujui','mengirim','terkirim') "
        "AND sumber = 'manual' AND substr(approved_at, 1, 10) = ?", (day,)
    ).fetchone()[0]


def approve(conn: sqlite3.Connection, msg_id: int, token: str, text: str, now: datetime,
            *, token_ttl_minutes: float = 10, max_per_day: int = 10) -> None:
    row = get(conn, msg_id)
    if row is None:
        raise OutboxError("usulan tidak ditemukan")
    if row["status"] != "menunggu":
        raise OutboxError(f"usulan berstatus {row['status']}, tidak bisa disetujui")
    if not hmac.compare_digest(row["token_hash"], _h(token or "")):
        raise OutboxError("token salah")
    if datetime.strptime(row["created_at"], TS_FMT) + timedelta(minutes=token_ttl_minutes) < now:
        _set(conn, msg_id, "kedaluwarsa", now, "token kedaluwarsa")
        raise OutboxError("token kedaluwarsa; buat usulan baru")
    if _h(_clean(text or "")) != row["text_hash"]:
        raise OutboxError("teks berbeda dari yang diusulkan; buat usulan baru")
    if count_today(conn, now) >= max_per_day:
        raise OutboxError(f"batas {max_per_day} pesan per hari tercapai")
    conn.execute("UPDATE outbox SET status='disetujui', approved_at=? WHERE id=? AND status='menunggu'",
                 (_ts(now), msg_id))
    conn.commit()


def enqueue_auto(conn: sqlite3.Connection, chat_name: str, text: str, now: datetime,
                 *, max_chars: int = 2000) -> int:
    """Pesan jawaban otomatis (autoreply): langsung 'disetujui', tanpa token.

    Batas hariannya diatur terpisah di autoreply.max_per_day.
    """
    text = _clean(text)
    if not text:
        raise OutboxError("teks kosong")
    if len(text) > max_chars:
        raise OutboxError(f"teks terlalu panjang ({len(text)} > {max_chars} karakter)")
    cur = conn.execute(
        "INSERT INTO outbox(chat_name, text, text_hash, token_hash, status, created_at, "
        "approved_at, sumber) VALUES (?, ?, ?, '', 'disetujui', ?, ?, 'auto')",
        (chat_name, text, _h(text), _ts(now), _ts(now)),
    )
    conn.commit()
    return cur.lastrowid


def cancel(conn: sqlite3.Connection, msg_id: int, now: datetime) -> bool:
    cur = conn.execute(
        "UPDATE outbox SET status='dibatalkan', finished_at=? "
        "WHERE id=? AND status IN ('menunggu','disetujui')", (_ts(now), msg_id))
    conn.commit()
    return cur.rowcount == 1


def get(conn: sqlite3.Connection, msg_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM outbox WHERE id=?", (msg_id,)).fetchone()


def _set(conn, msg_id, status, now, error=None):
    conn.execute("UPDATE outbox SET status=?, finished_at=?, error=? WHERE id=?",
                 (status, _ts(now), error, msg_id))
    conn.commit()


def claim_next(conn: sqlite3.Connection, now: datetime, *, approved_ttl_minutes: float = 30,
               min_gap_seconds: float = 60) -> sqlite3.Row | None:
    """Ambil satu pesan disetujui dan tandai 'mengirim' (atomik). None kalau tidak ada."""
    limit = _ts(now - timedelta(minutes=approved_ttl_minutes))
    conn.execute(
        "UPDATE outbox SET status='kedaluwarsa', finished_at=?, error='tidak terkirim tepat waktu' "
        "WHERE status='disetujui' AND approved_at < ?", (_ts(now), limit))
    conn.commit()
    last = conn.execute(
        "SELECT MAX(finished_at) FROM outbox WHERE status IN ('terkirim','gagal')").fetchone()[0]
    if last and datetime.strptime(last, TS_FMT) + timedelta(seconds=min_gap_seconds) > now:
        return None
    row = conn.execute(
        "SELECT * FROM outbox WHERE status='disetujui' ORDER BY approved_at, id LIMIT 1").fetchone()
    if row is None:
        return None
    cur = conn.execute("UPDATE outbox SET status='mengirim' WHERE id=? AND status='disetujui'",
                       (row["id"],))
    conn.commit()
    return row if cur.rowcount == 1 else None


def finish(conn: sqlite3.Connection, msg_id: int, ok: bool, now: datetime,
           error: str | None = None) -> None:
    _set(conn, msg_id, "terkirim" if ok else "gagal", now, error)
