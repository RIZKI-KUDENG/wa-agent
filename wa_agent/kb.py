"""Basis pengetahuan dari Google Sheets catatan helpdesk (misal satu spreadsheet per bulan).

Tiap spreadsheet diunduh sebagai .xlsx lewat link export (sheet harus bisa
dibuka "siapa saja yang punya link", atau lewat service account), lalu tiap tab harian (nama tab = tanggal,
misal "05.01.2026") diubah jadi baris kasus dan diindeks dengan SQLite FTS5.
Pencarian BM25, ditambah embedding statis opsional (embed.py).

Nama dan nomor pelapor sengaja TIDAK disimpan.
"""
from __future__ import annotations

import io
import logging
import re
import sqlite3
import unicodedata
import urllib.error
import urllib.request
import zipfile
from datetime import datetime
from xml.etree import ElementTree as ET

log = logging.getLogger("wa_agent")

SCHEMA = """
CREATE TABLE IF NOT EXISTS kb_piket (
    id            INTEGER PRIMARY KEY,
    sheet_id      TEXT NOT NULL,
    tab           TEXT NOT NULL,
    tanggal       TEXT,             -- YYYY-MM-DD dari nama tab
    kode_pelabuhan TEXT,
    kategori      TEXT,
    sub_kategori  TEXT,
    prioritas     TEXT,             -- kolom STATUS (LOW/MEDIUM/HIGH)
    permasalahan  TEXT NOT NULL,
    tindak_lanjut TEXT,
    hasil         TEXT,
    catatan       TEXT,
    petugas       TEXT
);
CREATE INDEX IF NOT EXISTS ix_kb_sheet ON kb_piket(sheet_id);
CREATE VIRTUAL TABLE IF NOT EXISTS kb_piket_fts USING fts5(
    permasalahan, tindak_lanjut, kategori,
    tokenize = 'unicode61 remove_diacritics 2'
);
-- Vektor embedding permasalahan (float16, 256 dimensi), diisi saat dibutuhkan.
CREATE TABLE IF NOT EXISTS kb_vec (
    id  INTEGER PRIMARY KEY,
    vec BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS kb_sources (
    sheet_id  TEXT PRIMARY KEY,
    rows      INTEGER NOT NULL,
    synced_at TEXT NOT NULL,
    error     TEXT
);
"""

TS_FMT = "%Y-%m-%dT%H:%M:%S"
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
_ID_RE = re.compile(r"/spreadsheets/(?:u/\d+/)?d/([A-Za-z0-9_-]{20,})")
# "05.01.2026", "5-1-26", "05012026" (ddmmyyyy), atau "050126" (ddmmyy)
_TAB_DATE_RE = re.compile(r"^(\d{1,2})[.\-/ ](\d{1,2})[.\-/ ](\d{2}|\d{4})$")
_CELL_RE = re.compile(r"^([A-Z]+)(\d+)$")

# Kolom sheet -> kolom DB. Kolom lain (NAMA PELAPOR, WAKTU, SHIFT, ...) diabaikan.
COLUMNS = {
    "KODE PELABUHAN": "kode_pelabuhan",
    "KATEGORI": "kategori",
    "SUB KATEGORI": "sub_kategori",
    "STATUS": "prioritas",
    "PERMASALAHAN": "permasalahan",
    "TINDAK LANJUT": "tindak_lanjut",
    "HASIL": "hasil",
    "CATATAN": "catatan",
    "PETUGAS": "petugas",
}

# Kata umum yang tidak membantu pencarian.
STOPWORDS = {
    "yang", "dan", "di", "ke", "dari", "ini", "itu", "ada", "untuk", "dengan", "tidak",
    "bisa", "apa", "apakah", "gimana", "bagaimana", "kenapa", "mengapa", "kok", "nya",
    "pak", "bu", "mas", "mbak", "bang", "kak", "tolong", "mohon", "minta", "bantu",
    "dong", "ya", "yg", "dgn", "utk", "gak", "ga", "nggak", "tdk", "sudah", "udah",
    "belum", "kah", "lagi", "saya", "kami", "kita", "aku", "dia", "mereka", "juga",
    "atau", "pada", "jadi", "kalau", "kalo", "sama", "cara", "solusi", "kendala",
    "masalah", "info", "infonya", "terkait", "soal", "tentang", "halo", "hai", "the",
}


def init(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


def sheet_id(url_or_id: str) -> str:
    s = url_or_id.strip()
    m = _ID_RE.search(s)
    if m:
        return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9_-]{20,}", s):
        return s
    raise ValueError(f"bukan link/ID Google Sheets: {s[:60]}")


def download_xlsx(sid: str, timeout: float = 60) -> bytes:
    url = f"https://docs.google.com/spreadsheets/d/{sid}/export?format=xlsx"
    req = urllib.request.Request(url, headers={"User-Agent": "wa-agent-kb/1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise PermissionError("sheet privat; ubah share ke 'siapa saja yang punya link'") from e
        raise
    if not data.startswith(b"PK"):
        raise PermissionError("bukan file xlsx (sheet privat atau link salah)")
    return data


XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.readonly"


class ServiceAccount:
    """Akses Drive dengan service account Google (sheet cukup dishare ke email SA
    sebagai Viewer, tidak perlu publik). Token di-cache sampai hampir kedaluwarsa."""

    def __init__(self, path: str):
        import json
        with open(path) as f:
            info = json.load(f)
        self.email = info["client_email"]
        self.key = info["private_key"]
        self.token_uri = info.get("token_uri", "https://oauth2.googleapis.com/token")
        self._token: str | None = None
        self._exp = 0.0

    def token(self) -> str:
        import json
        import time
        import urllib.parse

        import jwt  # PyJWT[crypto]

        now = time.time()
        if self._token and now < self._exp - 60:
            return self._token
        assertion = jwt.encode(
            {"iss": self.email, "scope": DRIVE_SCOPE, "aud": self.token_uri,
             "iat": int(now), "exp": int(now) + 3600},
            self.key, algorithm="RS256")
        body = urllib.parse.urlencode({
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            "assertion": assertion}).encode()
        with urllib.request.urlopen(urllib.request.Request(self.token_uri, data=body),
                                    timeout=30) as r:
            d = json.load(r)
        self._token, self._exp = d["access_token"], now + float(d.get("expires_in", 3600))
        return self._token

    def _get(self, url: str, timeout: float) -> bytes:
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {self.token()}"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                raise PermissionError(
                    f"service account {self.email} belum diberi akses Viewer ke sheet ini") from e
            raise

    def download_xlsx(self, sid: str, timeout: float = 60) -> bytes:
        import json
        import urllib.parse
        base = f"https://www.googleapis.com/drive/v3/files/{sid}"
        meta = json.loads(self._get(base + "?fields=mimeType&supportsAllDrives=true", timeout))
        if meta.get("mimeType") == "application/vnd.google-apps.spreadsheet":
            url = base + "/export?mimeType=" + urllib.parse.quote(XLSX_MIME)
        else:  # file .xlsx yang diunggah ke Drive
            url = base + "?alt=media&supportsAllDrives=true"
        data = self._get(url, timeout)
        if not data.startswith(b"PK"):
            raise ValueError("isi file bukan xlsx")
        return data


def fetcher(service_account_file: str | None):
    """Fungsi unduh untuk sync(): lewat service account kalau diset, kalau tidak link publik."""
    if service_account_file:
        return ServiceAccount(service_account_file).download_xlsx
    return download_xlsx


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _text(el: ET.Element | None) -> str:
    if el is None:
        return ""
    return "".join(t.text or "" for t in el.iter(f"{{{NS['m']}}}t"))


def _num(v: str) -> str:
    try:
        f = float(v)
    except ValueError:
        return v
    return str(int(f)) if f.is_integer() else f"{f:g}"


def parse_xlsx(data: bytes) -> list[tuple[str, list[list[str]]]]:
    """Kembalikan [(nama_tab, baris)], tiap baris = list teks sel (kolom kosong = "")."""
    out = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = set(z.namelist())
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            shared = [_text(si) for si in root.findall("m:si", NS)]
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        target = {r.get("Id"): r.get("Target") for r in rels}
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        for sh in wb.find("m:sheets", NS):
            path = target.get(sh.get(REL_NS), "")
            path = path.lstrip("/")
            if not path.startswith("xl/"):
                path = "xl/" + path
            if path not in names:
                continue
            root = ET.fromstring(z.read(path))
            rows = []
            for row in root.iter(f"{{{NS['m']}}}row"):
                cells: dict[int, str] = {}
                for c in row.findall("m:c", NS):
                    m = _CELL_RE.match(c.get("r", ""))
                    if not m:
                        continue
                    t = c.get("t")
                    v = c.find("m:v", NS)
                    if t == "s" and v is not None:
                        val = shared[int(v.text)]
                    elif t == "inlineStr":
                        val = _text(c.find("m:is", NS))
                    elif v is not None and v.text is not None:
                        val = v.text if t in ("str", "e", "b") else _num(v.text)
                    else:
                        val = ""
                    cells[_col_index(m.group(1))] = val.strip()
                if cells:
                    width = max(cells) + 1
                    rows.append([cells.get(i, "") for i in range(width)])
            out.append((sh.get("name", ""), rows))
    return out


def tab_date(name: str) -> str | None:
    name = name.strip()
    if re.fullmatch(r"\d{8}", name):
        parts = (name[:2], name[2:4], name[4:])
    elif re.fullmatch(r"\d{6}", name):
        parts = (name[:2], name[2:4], name[4:])
    else:
        m = _TAB_DATE_RE.match(name)
        if not m:
            return None
        parts = m.groups()
    d, mo, y = (int(x) for x in parts)
    if y < 100:
        y += 2000
    try:
        return datetime(y, mo, d).strftime("%Y-%m-%d")
    except ValueError:
        return None


def records(tabs: list[tuple[str, list[list[str]]]]) -> list[dict]:
    """Baris kasus dari tab harian. Tab rekap (mis. "FULL DATA JANUARI") dilewati
    kalau ada tab harian, supaya tidak dobel."""
    dated = [t for t in tabs if tab_date(t[0])]
    use = dated or tabs
    out = []
    for name, rows in use:
        header_idx = None
        for i, r in enumerate(rows[:10]):
            if any(c.strip().upper() == "PERMASALAHAN" for c in r):
                header_idx = i
                break
        if header_idx is None:
            continue
        cols = {}
        for j, h in enumerate(rows[header_idx]):
            key = COLUMNS.get(" ".join(h.upper().split()))
            if key and key not in cols:
                cols[key] = j
        for r in rows[header_idx + 1:]:
            rec = {k: (r[j].strip() if j < len(r) else "") for k, j in cols.items()}
            if len(rec.get("permasalahan", "")) < 3:
                continue
            rec["tab"] = name
            rec["tanggal"] = tab_date(name)
            out.append(rec)
    return out


def replace_sheet(conn: sqlite3.Connection, sid: str, recs: list[dict], now: datetime) -> int:
    fields = ["kode_pelabuhan", "kategori", "sub_kategori", "prioritas", "permasalahan",
              "tindak_lanjut", "hasil", "catatan", "petugas"]
    with conn:
        old = [r[0] for r in conn.execute("SELECT id FROM kb_piket WHERE sheet_id = ?", (sid,))]
        if old:
            conn.executemany("DELETE FROM kb_piket_fts WHERE rowid = ?", [(i,) for i in old])
            conn.executemany("DELETE FROM kb_vec WHERE id = ?", [(i,) for i in old])
            conn.execute("DELETE FROM kb_piket WHERE sheet_id = ?", (sid,))
        for rec in recs:
            vals = [rec.get(f) or None for f in fields]
            cur = conn.execute(
                f"INSERT INTO kb_piket(sheet_id, tab, tanggal, {', '.join(fields)}) "
                f"VALUES (?, ?, ?, {', '.join('?' * len(fields))})",
                [sid, rec["tab"], rec["tanggal"], *vals],
            )
            conn.execute(
                "INSERT INTO kb_piket_fts(rowid, permasalahan, tindak_lanjut, kategori) "
                "VALUES (?, ?, ?, ?)",
                (cur.lastrowid, rec.get("permasalahan", ""), rec.get("tindak_lanjut", ""),
                 " ".join(filter(None, [rec.get("kategori"), rec.get("sub_kategori")]))),
            )
        conn.execute(
            "INSERT INTO kb_sources(sheet_id, rows, synced_at, error) VALUES (?, ?, ?, NULL) "
            "ON CONFLICT(sheet_id) DO UPDATE SET rows=excluded.rows, "
            "synced_at=excluded.synced_at, error=NULL",
            (sid, len(recs), now.strftime(TS_FMT)),
        )
    return len(recs)


def sync(conn: sqlite3.Connection, sheets: list[str], now: datetime,
         fetch=download_xlsx) -> dict[str, str]:
    """Unduh dan indeks ulang semua sheet. Sheet yang gagal tetap memakai data lama."""
    init(conn)
    result = {}
    for s in sheets:
        try:
            sid = sheet_id(s)
        except ValueError as e:
            result[s[:40]] = f"gagal: {e}"
            continue
        try:
            n = replace_sheet(conn, sid, records(parse_xlsx(fetch(sid))), now)
            result[sid] = f"{n} kasus"
        except Exception as e:  # satu sheet gagal tidak menghentikan yang lain
            msg = f"{type(e).__name__}: {e}"[:200]
            with conn:
                conn.execute(
                    "INSERT INTO kb_sources(sheet_id, rows, synced_at, error) VALUES (?, 0, ?, ?) "
                    "ON CONFLICT(sheet_id) DO UPDATE SET error=excluded.error",
                    (sid, now.strftime(TS_FMT), msg))
            result[sid] = f"gagal: {msg}"
    return result


def last_sync(conn: sqlite3.Connection) -> datetime | None:
    init(conn)
    row = conn.execute("SELECT MIN(synced_at) FROM kb_sources").fetchone()
    return datetime.strptime(row[0], TS_FMT) if row and row[0] else None


# Padanan kata yang sering dipakai bergantian di catatan piket (ditambahkan ke
# pertanyaan, bukan mengganti).
SYNONYMS = {
    "dobel": "double", "ganda": "double", "tagihan": "billing", "bill": "billing",
    "bayar": "lunas", "transfer": "bayar", "masuk": "login", "sandi": "password",
    "batal": "pembatalan", "batalkan": "pembatalan", "batalin": "pembatalan",
}


def expand(query: str) -> str:
    words = re.findall(r"[^\W_]+", query.casefold())
    extra = [SYNONYMS[w] for w in words if w in SYNONYMS and SYNONYMS[w] not in words]
    return query + (" " + " ".join(extra) if extra else "")


def terms(text: str) -> list[str]:
    t = unicodedata.normalize("NFKC", text).casefold()
    t = re.sub(r"@\S+", " ", t)  # mention bukan bagian pertanyaan
    words = re.findall(r"[^\W_]+", t)
    seen, out = set(), []
    for w in words:
        if len(w) < 3 or w in STOPWORDS or w.isdigit() or w in seen:
            continue
        seen.add(w)
        out.append(w)
    return out[:20]


# Kemiripan makna minimal supaya kasus dianggap relevan (dikalibrasi pada data
# piket: pertanyaan nyambung >= 0.55, obrolan biasa <= 0.45).
MIN_COS = 0.55
RRF_K = 60
_matrix: dict[str, tuple] = {}


def ensure_vectors(conn: sqlite3.Connection, emb) -> int:
    """Hitung vektor untuk kasus yang belum punya. Kembalikan jumlah yang dihitung."""
    rows = conn.execute(
        "SELECT k.id, k.permasalahan FROM kb_piket k LEFT JOIN kb_vec v ON v.id = k.id "
        "WHERE v.id IS NULL").fetchall()
    if not rows:
        return 0
    with conn:
        for i in range(0, len(rows), 512):
            part = rows[i:i + 512]
            vecs = emb.encode([r[1] for r in part]).astype("float16")
            conn.executemany("INSERT OR REPLACE INTO kb_vec(id, vec) VALUES (?, ?)",
                             [(r[0], v.tobytes()) for r, v in zip(part, vecs)])
    return len(rows)


def _vectors(conn: sqlite3.Connection, emb):
    """Matriks semua vektor (di-cache per proses sampai isi kb_vec berubah)."""
    np = emb.np
    ensure_vectors(conn, emb)
    key_db = conn.execute("PRAGMA database_list").fetchone()[2] or str(id(conn))
    sig = conn.execute("SELECT COUNT(*), MAX(id), SUM(id) FROM kb_vec").fetchone()
    hit = _matrix.get(key_db)
    if hit and hit[0] == tuple(sig):
        return hit[1], hit[2]
    rows = conn.execute("SELECT id, vec FROM kb_vec ORDER BY id").fetchall()
    ids = np.array([r[0] for r in rows], dtype=np.int64)
    mat = (np.frombuffer(b"".join(r[1] for r in rows), dtype=np.float16)
           .reshape(len(rows), -1).astype(np.float32)) if rows else np.zeros((0, 256), np.float32)
    _matrix[key_db] = (tuple(sig), ids, mat)
    return ids, mat


def search(conn: sqlite3.Connection, query: str, limit: int = 12, emb=None,
           boleh=None) -> list[dict]:
    """Kasus paling mirip, kasus yang isinya sama digabung (kolom `jumlah`).

    BM25 (kata, permasalahan diberi bobot paling besar); kalau `emb` diberikan,
    digabung dengan kemiripan makna (embedding) lewat reciprocal rank fusion.
    `boleh(baris)` (opsional) menyaring baris sebelum dihitung ke `limit`.
    Tiap hasil membawa `cocok` (jumlah kata pertanyaan yang muncul) dan `cos`.
    """
    query = expand(query)
    words = terms(query)
    pool = limit * 5
    bm: list[int] = []
    if words:
        match = " OR ".join(f"{w}*" for w in words)
        bm = [r[0] for r in conn.execute(
            """SELECT rowid FROM kb_piket_fts WHERE kb_piket_fts MATCH ?
               ORDER BY bm25(kb_piket_fts, 3.0, 1.5, 0.5) LIMIT ?""", (match, pool))]
    cos: dict[int, float] = {}
    dense: list[int] = []
    if emb is not None and query.strip():
        ids, mat = _vectors(conn, emb)
        if len(ids):
            q = emb.encode([re.sub(r"@\S+", " ", query)])[0]
            sc = mat @ q
            top = emb.np.argsort(-sc)[:pool]
            dense = [int(ids[i]) for i in top]
            cos = {int(ids[i]): float(sc[i]) for i in top}
    if not bm and not dense:
        return []
    score: dict[int, float] = {}
    for lst in (bm, dense):
        for rank, i in enumerate(lst):
            score[i] = score.get(i, 0.0) + 1.0 / (RRF_K + rank)
    order = sorted(score, key=lambda i: -score[i])
    marks = ",".join("?" * len(order))
    byid = {r["id"]: r for r in conn.execute(f"SELECT * FROM kb_piket WHERE id IN ({marks})", order)}
    if emb is not None and order:
        # Skor makna juga untuk hasil BM25 yang tidak masuk daftar embedding.
        missing = [i for i in order if i not in cos]
        if missing:
            q = emb.encode([re.sub(r"@\S+", " ", query)])[0]
            vecs = emb.encode([byid[i]["permasalahan"] for i in missing if i in byid])
            for i, v in zip([i for i in missing if i in byid], vecs):
                cos[i] = float(v @ q)
    out: dict[tuple[str, str], dict] = {}
    for i in order:
        r = byid.get(i)
        if r is None or (boleh is not None and not boleh(r)):
            continue
        key = (" ".join((r["permasalahan"] or "").casefold().split()),
               " ".join((r["tindak_lanjut"] or "").casefold().split()))
        if key in out:
            out[key]["jumlah"] += 1
            continue
        if len(out) >= limit:
            continue
        toks = set(re.findall(r"[^\W_]+", " ".join(filter(None, [
            r["permasalahan"], r["tindak_lanjut"], r["kategori"], r["sub_kategori"]])).casefold()))
        cocok = sum(1 for w in words if any(t.startswith(w) for t in toks))
        out[key] = dict(r) | {"jumlah": 1, "cocok": cocok, "kata": len(words),
                              "cos": round(cos.get(i, 0.0), 3)}
    return list(out.values())


def stats(conn: sqlite3.Connection) -> list[dict]:
    init(conn)
    return [dict(r) for r in conn.execute(
        "SELECT s.sheet_id, s.rows, s.synced_at, s.error, MIN(k.tanggal) dari, MAX(k.tanggal) sampai "
        "FROM kb_sources s LEFT JOIN kb_piket k ON k.sheet_id = s.sheet_id "
        "GROUP BY s.sheet_id ORDER BY dari")]
