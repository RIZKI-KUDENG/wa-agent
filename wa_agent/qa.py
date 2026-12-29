"""Tanya-jawab dari grup WA (misal grup tanya-jawab aplikasi) sebagai sumber RAG, tanpa AI.

Dua jenis pasangan:
- "balas": pesan yang dikutip lewat reply WA = pertanyaan, balasannya = jawaban.
- "tebakan": pesan tanpa reply dipasangkan dengan pertanyaan terbaru dari orang
  lain dalam 30 menit sebelumnya; kategori "(belum pasti)". Bisa dicari lewat MCP,
  tapi tidak dipakai autoreply (kecuali autoreply.pakai_tebakan = true).
Jawaban yang terpecah ke beberapa gelembung beruntun dari orang yang sama
(jeda <= 5 menit) digabung jadi satu. Disimpan ke kb_piket (sheet_id = SHEET_ID),
jadi otomatis ikut dicari BM25 + embedding bersama catatan piket, dan tidak ikut
terhapus oleh retensi tabel messages.

Yang dibuang: jawaban basa-basi/pendek, jawaban berupa pertanyaan balik,
pertanyaan yang diteruskan, mengutip pesan sendiri, pesan keluar akun ini sebagai
"pertanyaan", dan semua yang menyangkut jawaban bot (autoreply).
Nama, nomor telepon, email, dan @mention dihapus sebelum disimpan.
"""
from __future__ import annotations

import re
import sqlite3
import unicodedata
from datetime import datetime, timedelta

from .filters import NOISE_WORDS, HONORIFICS

SHEET_ID = "wa-qa"
KATEGORI = "Diskusi grup"
KATEGORI_TEBAKAN = "Diskusi grup (belum pasti)"
GUESS_WINDOW_MIN = 30
# Penanda pesan yang kemungkinan besar pertanyaan (untuk pasangan tanpa reply).
_ASK_RE = re.compile(
    r"\?|\b(tanya|bertanya|gimana|bagaimana|kenapa|mengapa|apakah|kok|mohon|bantu|"
    r"kendala|error|eror|gagal|tidak bisa|tdk bisa|gak bisa|ga bisa|gabisa|nggak bisa|"
    r"belum bisa|belum muncul|tidak muncul|caranya)\b", re.I)
# Penanda bahwa sebuah "jawaban" sebenarnya pertanyaan (misal keluhan agen yang
# diteruskan). Lebih sempit dari _ASK_RE: jawaban yang sah sering memuat "error"
# atau "mohon".
_TANYA_RE = re.compile(
    r"\b(gimana|gmna|gmn|gimna|bagaimana|kenapa|knp|mengapa|apakah|(mau|izin|ingin) (ber)?tanya|"
    r"ada kendala)\b", re.I)
# Jawaban singkat yang cuma meminta data ("kasih nomornya dulu"), belum solusi.
_MINTA_DATA_RE = re.compile(
    r"^\W*(coba |tolong |boleh )?(kasih|minta|kirim|kirimin|share|spill)\w*\s+"
    r"(\w+\s+)?(nomor|nomer|no|pkk|ss|screenshot|datanya)", re.I)
RUN_GAP_MIN = 5     # jeda maksimal antar gelembung beruntun satu orang
RUN_MAX = 8
MIN_Q_CHARS = 15
MIN_A_CHARS = 15
MIN_A_WORDS = 3

SCHEMA = """
-- Satu baris per pesan jawaban, supaya tidak masuk dua kali.
CREATE TABLE IF NOT EXISTS kb_qa (
    msg_id     TEXT PRIMARY KEY,    -- msg_id pesan jawaban
    head_id    TEXT,                -- gelembung pertama jawaban (jawaban bisa beberapa gelembung)
    q_msg_id   TEXT,                -- msg_id pesan pertanyaan (kalau ada di messages)
    q_text     TEXT,                -- pertanyaan (sudah dibersihkan), untuk menyambung jawaban
    jenis      TEXT NOT NULL,       -- balas (pakai reply) | tebakan (tanpa reply)
    kb_id      INTEGER,             -- baris kb_piket (NULL kalau dibuang)
    chat_name  TEXT NOT NULL,
    created_at TEXT NOT NULL,
    status     TEXT NOT NULL        -- disimpan | alasan dibuang
);
CREATE INDEX IF NOT EXISTS ix_kb_qa_q ON kb_qa(q_msg_id);
CREATE INDEX IF NOT EXISTS ix_kb_qa_head ON kb_qa(head_id);
"""

_PHONE_RE = re.compile(r"(?:\+62|\b62|\b0)[\s\-.]?8\d(?:[\s\-.]?\d){6,11}\b")
_EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_MENTION_RE = re.compile(r"@[~+]?[^\s,.:;!?]+(?:[ \-][0-9]{2,5})*")
_SELF = {"anda", "you"}


def init(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def scrub(text: str | None) -> str:
    """Hapus nomor telepon, email, dan @mention; rapikan spasi (baris baru dipertahankan)."""
    t = unicodedata.normalize("NFKC", text or "").strip()
    lines = t.splitlines()
    # Baris pembuka berisi tag ("@Nama Lengkap Selamat malam"): nama bisa
    # bersepasi, jadi buang seluruh baris itu kalau masih ada isi sesudahnya.
    if len(lines) > 1 and lines[0].lstrip().startswith("@"):
        t = "\n".join(lines[1:])
    t = _EMAIL_RE.sub(" ", t)
    t = _MENTION_RE.sub(" ", t)
    t = _PHONE_RE.sub(" ", t)
    lines = [" ".join(line.split()) for line in t.splitlines()]
    return "\n".join(line for line in lines if line).strip(" ,.:;-\n")


def _key(t: str) -> str:
    t = unicodedata.normalize("NFKC", t or "").casefold().replace("️", "")
    return " ".join(t.split()).rstrip("…").rstrip(". ")


# Kata permintaan yang tidak menambah isi ("@akun bantu jawab dong").
FILLER = {"jawab", "jawabin", "dijawab", "bantuin", "bantu", "tolong", "tlg", "dong", "donk",
          "help", "plis", "pls", "please", "cek", "coba", "nih", "sini", "kasih", "tau",
          "infoin", "gan", "bro", "min"}


def substantive(t: str) -> int:
    """Jumlah kata bermakna (bukan kata umum / kata permintaan)."""
    from .kb import terms
    return sum(1 for w in terms(t or "") if w not in FILLER)


def _chit_chat(t: str) -> bool:
    words = re.findall(r"[^\W_]+", t.casefold())
    return all(w in NOISE_WORDS or w in HONORIFICS for w in words)


# Pembuka khas jawaban autoreply (template), untuk DB yang outbox-nya tidak
# memuat jawaban itu (misal bot jalan di mesin lain).
_BOT_RE = re.compile(
    r"^(dari catatan piket, kasus serupa|kasus seperti ini (sudah beberapa kali|pernah) masuk di (catatan piket|diskusi grup)"
    r"|ada kasus yang mungkin mirip di (catatan piket|diskusi grup)"
    r"|saya belum menemukan kasus serupa|kasus serupa pernah masuk di catatan piket"
    r"|maaf, saya belum tahu pertanyaan yang mana)", re.I)


def _is_bot_text(conn: sqlite3.Connection, chat_name: str, text: str) -> bool:
    """True kalau teks jawaban autoreply: sama dengan yang pernah dikirim ke grup
    ini, atau berpola jawaban template bot."""
    k = _key(text)
    if not k:
        return False
    if _BOT_RE.match(k):
        return True
    for (t,) in conn.execute(
            "SELECT text FROM outbox WHERE sumber = 'auto' AND chat_name = ?", (chat_name,)):
        kt = _key(t)
        # Kutipan bisa terpotong: cukup awalnya sama.
        if kt == k or (len(k) >= 30 and kt.startswith(k)):
            return True
    return False


def full_question(conn: sqlite3.Connection, chat_id: str, quoted: str) -> tuple[str | None, str]:
    """(msg_id, teks lengkap) pesan yang dikutip kalau ada di messages (kutipan WA
    bisa terpotong); kalau tidak ketemu, (None, teks kutipan itu sendiri)."""
    k = _key(quoted)
    if len(k) < 10:
        return None, quoted
    rows = conn.execute(
        "SELECT msg_id, text FROM messages WHERE chat_id = ? ORDER BY id DESC LIMIT 2000", (chat_id,))
    for mid, t in rows:
        kt = _key(t)
        if kt == k or kt.startswith(k):
            return mid, t
    return None, quoted


def looks_like_question(text: str) -> bool:
    return len(scrub(text)) >= MIN_Q_CHARS and bool(_ASK_RE.search(text or ""))


def asks_back(answer: str) -> bool:
    """True kalau teks jawaban sebenarnya pertanyaan atau cuma minta data."""
    return (answer.rstrip().endswith("?") or bool(_TANYA_RE.search(answer))
            or (len(answer.split()) <= 6 and bool(_MINTA_DATA_RE.match(answer))))


def layak_dikutip(row: dict, pakai_tebakan: bool = False) -> bool:
    """Boleh tidaknya sebuah baris kb_piket dipakai autoreply. Catatan piket selalu
    boleh. Pasangan dari grup hanya kalau jawabannya lewat Balas, yang dibalas
    memang pertanyaan, dan jawabannya bukan pertanyaan. Dicek saat mencari, jadi
    berlaku juga untuk pasangan yang tersimpan sebelum aturan ini ada."""
    if row["sheet_id"] != SHEET_ID:
        return True
    if row["kategori"] == KATEGORI_TEBAKAN and not pakai_tebakan:
        return False
    q = row["permasalahan"] or ""
    return (looks_like_question(q) and not _BOT_RE.match(_key(q))
            and not asks_back(row["tindak_lanjut"] or ""))


def judge(conn: sqlite3.Connection, *, chat_name: str, question: str, answer: str,
          quoted_author: str | None, sender_name: str | None, from_me: bool,
          q_msg_id: str | None = None) -> str | None:
    """Alasan pasangan dibuang, atau None kalau layak disimpan."""
    qa_ = (quoted_author or "").strip().casefold().lstrip("~ ")
    if qa_ and (qa_ in _SELF and from_me
                or (sender_name and qa_ == sender_name.strip().casefold().lstrip("~ "))):
        return "kutip_diri_sendiri"
    if _is_bot_text(conn, chat_name, question) or (from_me and _is_bot_text(conn, chat_name, answer)):
        return "jawaban_bot"
    q_row = _row(conn, q_msg_id) if q_msg_id else None
    if qa_ in _SELF or (q_row is not None and q_row[4]):
        return "pesan_keluar"  # yang dibalas pesan akun ini, bukan pertanyaan orang
    if len(question) < MIN_Q_CHARS:
        return "pertanyaan_pendek"
    if (len(answer) < MIN_A_CHARS or len(answer.split()) < MIN_A_WORDS or _chit_chat(answer)
            or substantive(answer) < 2):
        return "jawaban_pendek"
    if asks_back(answer):
        return "jawaban_bertanya"
    return None


# --- gelembung beruntun ------------------------------------------------------

def _row(conn: sqlite3.Connection, msg_id: str):
    return conn.execute(
        "SELECT id, msg_id, chat_id, sender_name, from_me, sent_at, text FROM messages "
        "WHERE msg_id = ?", (msg_id,)).fetchone()


def _same_sender(a, b) -> bool:
    if bool(a[4]) != bool(b[4]):
        return False
    return bool(a[4]) or ((a[3] or "").strip().casefold() == (b[3] or "").strip().casefold()
                          and bool(a[3]))


def _gap_ok(earlier: str | None, later: str | None, gap_min: int) -> bool:
    if not earlier or not later:
        return False
    d = datetime.fromisoformat(later) - datetime.fromisoformat(earlier)
    return timedelta(0) <= d <= timedelta(minutes=gap_min)


def run_of(conn: sqlite3.Connection, msg_id: str, gap_min: int = RUN_GAP_MIN,
           until_id: int | None = None) -> list:
    """Gelembung beruntun dari pengirim yang sama yang berakhir di msg_id
    (urut lama -> baru). Jeda antar gelembung maksimal gap_min menit. Dengan
    until_id, gelembung sesudah msg_id (id < until_id) juga diikutkan."""
    last = _row(conn, msg_id)
    if last is None:
        return []
    out = [last]
    cur = last
    while len(out) < RUN_MAX:
        prev = conn.execute(
            "SELECT id, msg_id, chat_id, sender_name, from_me, sent_at, text FROM messages "
            "WHERE chat_id = ? AND id < ? ORDER BY id DESC LIMIT 1",
            (cur[2], cur[0])).fetchone()
        if prev is None or not _same_sender(prev, last) or not _gap_ok(prev[5], cur[5], gap_min):
            break
        out.append(prev)
        cur = prev
    out = out[::-1]
    if until_id is not None:
        # Untuk pertanyaan: gelembung lanjutan sesudahnya juga, sampai sebelum until_id.
        cur = last
        while len(out) < RUN_MAX:
            nxt = conn.execute(
                "SELECT id, msg_id, chat_id, sender_name, from_me, sent_at, text FROM messages "
                "WHERE chat_id = ? AND id > ? AND id < ? ORDER BY id LIMIT 1",
                (cur[2], cur[0], until_id)).fetchone()
            if nxt is None or not _same_sender(nxt, last) or not _gap_ok(cur[5], nxt[5], gap_min):
                break
            out.append(nxt)
            cur = nxt
    return out


def _join(texts) -> str:
    return "\n".join(t for t in (scrub(x) for x in texts) if t)


# --- simpan --------------------------------------------------------------------

def _drop_kb(conn: sqlite3.Connection, kb_id: int) -> None:
    conn.execute("DELETE FROM kb_piket_fts WHERE rowid = ?", (kb_id,))
    conn.execute("DELETE FROM kb_vec WHERE id = ?", (kb_id,))
    conn.execute("DELETE FROM kb_piket WHERE id = ?", (kb_id,))


def _put_kb(conn: sqlite3.Connection, kb_id: int | None, *, jenis: str, chat_name: str,
            tanggal: str, question: str, answer: str) -> int:
    """Buat atau perbarui baris kb_piket (+ FTS; vektor dihitung ulang saat dicari)."""
    kat = KATEGORI if jenis == "balas" else KATEGORI_TEBAKAN
    if kb_id is not None:
        conn.execute("UPDATE kb_piket SET permasalahan = ?, tindak_lanjut = ? WHERE id = ?",
                     (question, answer, kb_id))
        conn.execute("DELETE FROM kb_piket_fts WHERE rowid = ?", (kb_id,))
        conn.execute("DELETE FROM kb_vec WHERE id = ?", (kb_id,))
    else:
        kb_id = conn.execute(
            "INSERT INTO kb_piket(sheet_id, tab, tanggal, kategori, permasalahan, tindak_lanjut) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (SHEET_ID, chat_name, tanggal, kat, question, answer)).lastrowid
    conn.execute("INSERT INTO kb_piket_fts(rowid, permasalahan, tindak_lanjut, kategori) "
                 "VALUES (?, ?, ?, ?)", (kb_id, question, answer, kat))
    return kb_id


def _record(conn, msg_id, *, head_id, q_msg_id, q_text, jenis, kb_id, chat_name, now, status):
    conn.execute(
        "INSERT OR REPLACE INTO kb_qa(msg_id, head_id, q_msg_id, q_text, jenis, kb_id, chat_name, "
        "created_at, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (msg_id, head_id, q_msg_id, q_text, jenis, kb_id, chat_name,
         now.strftime("%Y-%m-%dT%H:%M:%S"), status))


def _store_pair(conn, *, msg_id, head_id, q_msg_id, question, answer, jenis, chat_name,
                sender_name, from_me, quoted_author, sent_at, now, kb_id=None) -> str:
    reason = judge(conn, chat_name=chat_name, question=question, answer=answer,
                   quoted_author=quoted_author, sender_name=sender_name, from_me=from_me,
                   q_msg_id=q_msg_id)
    with conn:
        if reason is None:
            if jenis == "balas" and q_msg_id:
                # Pasangan pasti menggantikan tebakan untuk pertanyaan yang sama.
                for (old,) in conn.execute(
                        "SELECT DISTINCT kb_id FROM kb_qa WHERE q_msg_id = ? AND jenis = 'tebakan' "
                        "AND kb_id IS NOT NULL", (q_msg_id,)).fetchall():
                    _drop_kb(conn, old)
                conn.execute("UPDATE kb_qa SET kb_id = NULL, status = 'diganti_balas' "
                             "WHERE q_msg_id = ? AND jenis = 'tebakan'", (q_msg_id,))
            kb_id = _put_kb(conn, kb_id, jenis=jenis, chat_name=chat_name,
                            tanggal=(sent_at or now.strftime("%Y-%m-%d"))[:10],
                            question=question, answer=answer)
            # Semua gelembung pasangan ini menunjuk baris kb yang sama.
            conn.execute("UPDATE kb_qa SET kb_id = ?, status = CASE WHEN msg_id = head_id "
                         "THEN 'disimpan' ELSE 'lanjutan' END WHERE head_id = ?", (kb_id, head_id))
        status = reason or ("disimpan" if msg_id == head_id else "lanjutan")
        _record(conn, msg_id, head_id=head_id, q_msg_id=q_msg_id, q_text=question, jenis=jenis,
                kb_id=kb_id if reason is None else None, chat_name=chat_name, now=now,
                status=status)
    return status


def add(conn: sqlite3.Connection, *, msg_id: str, chat_id: str, chat_name: str,
        quoted_text: str, quoted_author: str | None, answer_text: str,
        sender_name: str | None, from_me: bool, sent_at: str | None, now: datetime) -> str:
    """Pasangan dari reply WA. Kembalikan "disimpan" atau alasan dibuang."""
    init(conn)
    if conn.execute("SELECT 1 FROM kb_qa WHERE msg_id = ?", (msg_id,)).fetchone():
        return "sudah_ada"
    q_msg_id, qtext = full_question(conn, chat_id, quoted_text)
    return _store_pair(conn, msg_id=msg_id, head_id=msg_id, q_msg_id=q_msg_id,
                       question=scrub(qtext), answer=scrub(answer_text), jenis="balas",
                       chat_name=chat_name, sender_name=sender_name, from_me=from_me,
                       quoted_author=quoted_author, sent_at=sent_at, now=now)


# Status pasangan yang boleh disambung gelembung berikutnya. Jawaban yang dibuang
# karena terlalu pendek tetap disambung: gelembung pertama sering cuma "Pak,".
_EXTENDABLE = ("disimpan", "lanjutan", "jawaban_pendek", "jawaban_bertanya")


def extend(conn: sqlite3.Connection, *, msg_id: str, chat_name: str, sender_name: str | None,
           from_me: bool, sent_at: str | None, now: datetime) -> str | None:
    """Gelembung tanpa reply yang menyambung jawaban sebelumnya dari pengirim yang
    sama: digabung ke pasangan itu. None kalau bukan sambungan."""
    init(conn)
    if conn.execute("SELECT 1 FROM kb_qa WHERE msg_id = ?", (msg_id,)).fetchone():
        return "sudah_ada"
    run = run_of(conn, msg_id)
    if len(run) < 2:
        return None
    ids = [r[1] for r in run[:-1]]
    marks = ",".join("?" * len(ids))
    heads = {r[0]: r for r in conn.execute(
        f"SELECT msg_id, head_id, q_msg_id, q_text, jenis, kb_id, status FROM kb_qa "
        f"WHERE msg_id IN ({marks})", ids)}
    # Pasangan paling baru di deretan ini yang masih bisa disambung.
    for r in reversed(run[:-1]):
        h = heads.get(r[1])
        if h is None:
            continue
        if h[6] not in _EXTENDABLE:
            return None
        head_id = h[1] or h[0]
        start = next((i for i, x in enumerate(run) if x[1] == head_id), None)
        if start is None:
            return None
        answer = _join(x[6] for x in run[start:])
        kb_id = conn.execute("SELECT kb_id FROM kb_qa WHERE head_id = ? AND kb_id IS NOT NULL "
                             "LIMIT 1", (head_id,)).fetchone()
        res = _store_pair(conn, msg_id=msg_id, head_id=head_id, q_msg_id=h[2],
                          question=h[3] or "", answer=answer, jenis=h[4], chat_name=chat_name,
                          sender_name=sender_name, from_me=from_me, quoted_author=None,
                          sent_at=sent_at, now=now, kb_id=kb_id[0] if kb_id else None)
        return res
    return None


def guess(conn: sqlite3.Connection, *, msg_id: str, chat_id: str, chat_name: str,
          sender_name: str | None, from_me: bool, sent_at: str | None, now: datetime,
          window_min: int = GUESS_WINDOW_MIN) -> str:
    """Pasangan tebakan untuk pesan TANPA reply: deretan gelembung penjawab
    dipasangkan dengan pertanyaan terbaru dari orang lain dalam `window_min`
    menit sebelumnya yang belum punya pasangan. Kembalikan "disimpan" atau alasan."""
    init(conn)
    if not sent_at or (not sender_name and not from_me):
        return "tanpa_pengirim"
    if conn.execute("SELECT 1 FROM kb_qa WHERE msg_id = ?", (msg_id,)).fetchone():
        return "sudah_ada"
    run = run_of(conn, msg_id)
    if not run:
        return "tidak_ada"
    answer = _join(r[6] for r in run)
    if asks_back(answer):
        return "jawaban_bertanya"
    first = run[0]
    since = (datetime.fromisoformat(sent_at) - timedelta(minutes=window_min)).strftime(
        "%Y-%m-%dT%H:%M:%S")
    rows = conn.execute(
        """SELECT m.msg_id FROM messages m
           WHERE m.chat_id = ? AND m.id < ? AND m.sent_at >= ?
             AND NOT EXISTS (SELECT 1 FROM kb_qa k WHERE k.q_msg_id = m.msg_id
                             AND k.status IN ('disimpan', 'lanjutan', 'diganti_balas'))
             AND NOT EXISTS (SELECT 1 FROM kb_qa k WHERE k.msg_id = m.msg_id)
           ORDER BY m.id DESC LIMIT 50""", (chat_id, first[0], since)).fetchall()
    # Sesudah akun ini (bot atau pemiliknya) menulis di grup, obrolan berikutnya
    # biasanya menanggapi tulisan itu, bukan menjawab pertanyaan sebelumnya.
    keluar = conn.execute("SELECT MAX(id) FROM messages WHERE chat_id = ? AND id < ? AND from_me = 1",
                          (chat_id, first[0])).fetchone()[0] or 0
    for (qid,) in rows:
        qrow = _row(conn, qid)
        if qrow[0] <= keluar:
            break
        if _same_sender(qrow, first) or not looks_like_question(qrow[6]):
            continue
        # Pertanyaan juga bisa terpecah ke beberapa gelembung.
        question = _join(r[6] for r in run_of(conn, qid, until_id=first[0]))
        return _store_pair(conn, msg_id=msg_id, head_id=first[1], q_msg_id=qid,
                           question=question, answer=answer, jenis="tebakan",
                           chat_name=chat_name, sender_name=sender_name, from_me=from_me,
                           quoted_author=None, sent_at=sent_at, now=now)
    return "tanpa_pertanyaan"


def context_question(conn: sqlite3.Connection, msg_id: str, *,
                     window_min: int = GUESS_WINDOW_MIN * 2, look_back: int = 40) -> str | None:
    """Pertanyaan untuk tag tanpa isi yang TIDAK memakai reply.

    Dicari mundur dalam window_min menit: pesan dari orang lain (bukan pengirim
    tag, bukan akun ini) yang terlihat seperti pertanyaan. Pesan yang terlihat
    seperti jawaban dilewati: yang sudah tercatat sebagai jawaban di kb_qa, atau
    yang tidak mirip pertanyaan. Gelembung beruntun penanya digabung.
    None kalau tidak ada pertanyaan yang jelas (lebih aman tidak menebak)."""
    tag = _row(conn, msg_id)
    if tag is None:
        return None
    rows = conn.execute(
        "SELECT id, msg_id, chat_id, sender_name, from_me, sent_at, text FROM messages "
        "WHERE chat_id = ? AND id < ? ORDER BY id DESC LIMIT ?",
        (tag[2], tag[0], look_back)).fetchall()
    answers = {r[0] for r in conn.execute(
        "SELECT msg_id FROM kb_qa WHERE status IN ('disimpan', 'lanjutan')")}
    for r in rows:
        if not _gap_ok(r[5], tag[5], window_min):
            break
        if r[4] or _same_sender(r, tag) or r[1] in answers:
            continue
        if looks_like_question(r[6]) and not _is_bot_text(conn, _chat_name(conn, r[1]) or "", r[6]):
            return _join(x[6] for x in run_of(conn, r[1], until_id=tag[0])) or None
    return None


def percakapan_berjalan(conn: sqlite3.Connection, *, msg_id: str, chat_name: str,
                        quoted_text: str | None, now: datetime,
                        window_min: int = GUESS_WINDOW_MIN * 2) -> set[int]:
    """Baris kb_piket yang berasal dari percakapan yang sedang ditanyakan: pasangan
    dari grup ini yang baru dibuat dalam window_min menit terakhir, dan semua
    pasangan untuk pesan yang di-reply oleh tag. Bukan kasus lama, jadi jangan
    dikutip balik ke grup."""
    init(conn)
    since = (now - timedelta(minutes=window_min)).strftime("%Y-%m-%dT%H:%M:%S")
    out = {r[0] for r in conn.execute(
        "SELECT kb_id FROM kb_qa WHERE chat_name = ? AND created_at >= ? AND kb_id IS NOT NULL",
        (chat_name, since))}
    tag = _row(conn, msg_id)
    if tag is not None and quoted_text:
        qid = full_question(conn, tag[2], quoted_text)[0]
        # Pasangan bisa menunjuk gelembung lain dari pertanyaan yang sama.
        for r in run_of(conn, qid, until_id=tag[0]) if qid else []:
            out |= {k[0] for k in conn.execute(
                "SELECT kb_id FROM kb_qa WHERE q_msg_id = ? AND kb_id IS NOT NULL", (r[1],))}
    return out


def _chat_name(conn: sqlite3.Connection, msg_id: str) -> str | None:
    row = conn.execute("SELECT chat_name FROM messages WHERE msg_id = ?", (msg_id,)).fetchone()
    return row[0] if row else None


def stats(conn: sqlite3.Connection) -> dict[str, int]:
    init(conn)
    return {f"{r[0]}:{r[1]}": r[2] for r in conn.execute(
        "SELECT jenis, status, COUNT(*) FROM kb_qa GROUP BY jenis, status ORDER BY 3 DESC")}
