"""Parsing dan filter awal tanpa LLM. Semua fungsi murni, mudah diuji."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime

# Kata "basa-basi" yang kalau SELURUH pesan hanya berisi ini, pesan dibuang.
# Sengaja tidak memuat "sudah", "setuju", "betul": itu bisa jadi jawaban penting.
NOISE_WORDS = {
    "ok", "oke", "okay", "okey", "okk", "k", "sip", "siap", "mantap", "mantab",
    "noted", "note", "thanks", "thank", "you", "thx", "tq", "makasih", "makasi",
    "terima", "kasih", "trims", "iya", "ya", "y", "yes", "baik", "wkwk", "wk", "haha", "hehe", "hihi", "amin", "aamiin",
    "laksanakan", "copy", "roger", "good", "nice",
    "selamat", "pagi", "siang", "sore", "malam",
}
# Sapaan yang boleh menempel tanpa membuat pesan jadi "berisi".
HONORIFICS = {
    "pak", "bu", "bapak", "ibu", "bos", "boss", "mas", "mbak", "kak", "bang",
    "ndan", "komandan", "dan", "min", "gan", "all", "rekan", "rekan2", "semua",
    "teman", "teman2", "kawan", "pakde", "bude",
}

_PRE_RE = re.compile(r"^\[(?P<time>[^,\]]+),\s*(?P<date>[^\]]+)\]\s*(?P<name>.*?):\s*$", re.S)
_TIME_RE = re.compile(r"(?P<h>\d{1,2})[.:](?P<m>\d{2})(?:[.:]\d{2})?\s*(?P<ampm>[AaPp]\.?[Mm]\.?)?")
_DATE_RE = re.compile(r"(?P<a>\d{1,4})[/.\-](?P<b>\d{1,2})[/.\-](?P<c>\d{1,4})")
_REPEAT_RE = re.compile(r"(.)\1{2,}")


@dataclass
class ParsedId:
    from_me: bool
    chat_id: str
    msg_key: str | None
    participant: str | None


def parse_data_id(data_id: str) -> ParsedId | None:
    """Pecah atribut data-id WA. Format: <fromMe>_<chatId>_<msgKey>[_<participant>]."""
    parts = data_id.split("_")
    if len(parts) < 3 or parts[0] not in ("true", "false"):
        return None
    return ParsedId(
        from_me=parts[0] == "true",
        chat_id=parts[1],
        msg_key=parts[2] or None,
        participant=parts[3] if len(parts) > 3 and parts[3] else None,
    )


GROUP_SUFFIX = "@grup"  # chat_id buatan untuk format data-id baru (tanpa JID)
_KEY_RE = re.compile(r"[0-9A-Za-z]{8,80}")


def is_group_chat(chat_id: str) -> bool:
    return chat_id.endswith("@g.us") or chat_id.endswith(GROUP_SUFFIX)


def group_chat_id(chat_name: str) -> str:
    return f"{chat_name.strip().casefold()}{GROUP_SUFFIX}"


def identify(raw: dict) -> ParsedId | None:
    """Kenali pesan dari data mentah observer.

    WA Web lama: data-id = <fromMe>_<chatJid>_<key>[_<participant>].
    WA Web sekarang: data-id hanya <key>; tidak ada JID di DOM. Chat dikenali
    dari grup yang dibuka collector (chat_name, diset lewat setChat setelah
    header diverifikasi), is_group dari header, from_me dari ikon gelembung.
    """
    data_id = raw.get("data_id") or ""
    old = parse_data_id(data_id)
    if old:
        return old
    if not _KEY_RE.fullmatch(data_id):
        return None
    name = (raw.get("chat_name") or "").strip()
    if not name:
        return None
    chat_id = group_chat_id(name) if raw.get("is_group") else f"{name.casefold()}@chat"
    return ParsedId(from_me=bool(raw.get("from_me")), chat_id=chat_id,
                    msg_key=data_id, participant=None)


def msg_uid(pid: ParsedId, data_id: str) -> str:
    """Kunci unik pesan di DB. Format baru diberi awalan chat supaya tidak bentrok."""
    if pid.chat_id.endswith(GROUP_SUFFIX) or pid.chat_id.endswith("@chat"):
        return f"{pid.chat_id}/{pid.msg_key}"
    return data_id


def parse_pre_text(pre: str | None, date_order: str = "DMY") -> tuple[str | None, str | None]:
    """'[10.15, 11/12/2026] Budi: ' -> ('2026-12-11T10:15', 'Budi').

    Format tanggal/jam mengikuti bahasa HP, jadi parsing dibuat longgar.
    Kalau gagal, waktu = None (collector tetap menyimpan sent_at_raw).
    """
    if not pre:
        return None, None
    m = _PRE_RE.match(pre.strip())
    if not m:
        return None, None
    name = m.group("name").strip() or None
    tm = _TIME_RE.search(m.group("time"))
    dm = _DATE_RE.search(m.group("date"))
    if not tm or not dm:
        return None, name
    hour, minute = int(tm.group("h")), int(tm.group("m"))
    ampm = (tm.group("ampm") or "").lower().replace(".", "")
    if ampm == "pm" and hour < 12:
        hour += 12
    elif ampm == "am" and hour == 12:
        hour = 0
    a, b, c = dm.group("a"), dm.group("b"), dm.group("c")
    try:
        if len(a) == 4:  # YMD
            y, mo, d = int(a), int(b), int(c)
        elif date_order.upper() == "MDY":
            mo, d, y = int(a), int(b), int(c)
        else:
            d, mo, y = int(a), int(b), int(c)
        if y < 100:
            y += 2000
        return datetime(y, mo, d, hour, minute).strftime("%Y-%m-%dT%H:%M"), name
    except ValueError:
        return None, name


def normalize(text: str) -> str:
    """Huruf kecil, tanpa tanda baca/emoji, huruf berulang dipendekkan (okeee -> okee)."""
    t = unicodedata.normalize("NFKC", text).lower()
    t = "".join(ch if (ch.isalnum() or ch.isspace()) else " " for ch in t)
    t = _REPEAT_RE.sub(r"\1\1", t)
    return " ".join(t.split())


def _squash(word: str) -> str:
    return re.sub(r"(.)\1+", r"\1", word)


def is_noise(text: str, min_chars: int = 3, extra_noise: set[str] | None = None) -> bool:
    """True kalau pesan cuma basa-basi: 'ok', 'siap pak 🙏', '👍', 'wkwkwk'."""
    norm = normalize(text)
    if not norm:  # hanya emoji / tanda baca
        return True
    if len(norm.replace(" ", "")) < min_chars:
        return True
    noise = NOISE_WORDS | (extra_noise or set())
    noise_sq = {_squash(w) for w in noise}
    hon_sq = {_squash(w) for w in HONORIFICS}
    for w in norm.split():
        sq = _squash(w)
        if w in noise or w in HONORIFICS or sq in noise_sq or sq in hon_sq:
            continue
        if re.fullmatch(r"(wk|ha|he|hi|xi)+", sq):  # tawa
            continue
        return False
    return True


def text_hash(chat_id: str, text: str) -> str:
    return hashlib.sha256(f"{chat_id}\x00{normalize(text)}".encode()).hexdigest()


def classify(raw: dict, min_chars: int = 3, extra_noise: set[str] | None = None) -> str | None:
    """Alasan pesan dibuang, atau None kalau lolos.

    Alasan: bukan_grup, tanpa_teks (stiker/media tanpa caption/pesan sistem),
    basa_basi. Duplikat dicek terpisah di db.py karena butuh riwayat.
    """
    pid = identify(raw)
    if not pid:
        return "id_tidak_dikenal"
    if not is_group_chat(pid.chat_id):
        return "bukan_grup"
    text = (raw.get("text") or "").strip()
    if not text:
        return "tanpa_teks"
    if is_noise(text, min_chars, extra_noise):
        return "basa_basi"
    return None
