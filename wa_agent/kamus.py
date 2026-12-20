"""Kamus perbaikan singkatan dan salah ketik untuk balasan narasi (tanpa AI).

Hanya dipakai saat menyusun teks balasan; data asli di kb_piket tidak diubah.
Diambil dari kata yang muncul di data contoh proyek ini; sesuaikan dengan datamu. Tambahkan
entri baru di sini (huruf kecil) kalau ada salah ketik yang sering muncul.
"""
from __future__ import annotations

import re

KATA = {
    # singkatan chat
    "tsb": "tersebut", "yg": "yang", "dgn": "dengan", "dg": "dengan", "dngan": "dengan",
    "utk": "untuk", "sdh": "sudah", "udh": "sudah", "udah": "sudah", "siudah": "sudah",
    "blm": "belum", "blum": "belum", "blom": "belum", "belom": "belum", "bellum": "belum",
    "tdk": "tidak", "tikdak": "tidak", "gak": "tidak", "ga": "tidak", "gk": "tidak",
    "krn": "karena", "karna": "karena", "krna": "karena", "tp": "tapi", "tpi": "tapi",
    "jd": "jadi", "bs": "bisa", "bsa": "bisa", "aja": "saja", "dpt": "dapat", "dapt": "dapat",
    "tgl": "tanggal", "lg": "lagi", "lgi": "lagi", "tlg": "tolong", "mhn": "mohon",
    "sblm": "sebelum", "stlh": "setelah", "msh": "masih", "masi": "masih", "jg": "juga",
    "dlm": "dalam", "dr": "dari", "pd": "pada", "spt": "seperti", "kasi": "kasih",
    "dll": "dan lain-lain", "dsb": "dan sebagainya", "hlpdesk": "helpdesk",
    # salah ketik
    "terapap": "terapan", "yaa": "ya", "screnshoot": "screenshot", "screnshot": "screenshot",
    "diseuaikan": "disesuaikan", "disesuaikakn": "disesuaikan", "disesuiakan": "disesuaikan",
    "disesuakan": "disesuaikan", "diseuaikakn": "disesuaikan", "sesuiakan": "sesuaikan",
    "diarahka": "diarahkan", "diarahkah": "diarahkan", "pengecekkan": "pengecekan",
    "pegecekan": "pengecekan", "ditebitkan": "diterbitkan", "penermitan": "penerbitan",
    "keberangakan": "keberangkatan", "megajukan": "mengajukan", "mnegajukan": "mengajukan",
    "mengajuakn": "mengajukan", "mengajuan": "mengajukan", "verisikasi": "verifikasi",
    "koordinsikan": "koordinasikan", "koordnasikan": "koordinasikan",
    "koorddinasikan": "koordinasikan", "koordinasikaan": "koordinasikan",
    "dikoordinasiakn": "dikoordinasikan", "perusahan": "perusahaan", "peruhaan": "perusahaan",
    "perpanajng": "perpanjang", "pepanjang": "perpanjang", "peroses": "proses",
    "kedatanga": "kedatangan", "kedatabngan": "kedatangan", "kedarangan": "kedatangan",
    "tekendala": "terkendala", "terkendalan": "terkendala", "petugs": "petugas",
    "pengisaian": "pengisian", "ganngguan": "gangguan", "gangguang": "gangguan",
    "ianportnet": "inaportnet", "ianpofrtnet": "inaportnet", "inaportne": "inaportnet",
    "slesai": "selesai", "selsesai": "selesai", "penagajuan": "pengajuan",
    "penganjuan": "pengajuan", "pegajuan": "pengajuan", "pengajusn": "pengajuan",
    "penajuan": "pengajuan", "bendra": "bendera", "llunas": "lunas", "panambahan": "penambahan",
    "penbahan": "penambahan", "demaga": "dermaga", "konfrimasi": "konfirmasi",
    "koonfirmasi": "konfirmasi", "dikondirmasi": "dikonfirmasi", "notfikasi": "notifikasi",
    "notifiaksi": "notifikasi", "ingput": "input", "tagiha": "tagihan", "billig": "billing",
    "perlau": "perlu", "terlau": "terlalu", "telalu": "terlalu", "memilik": "memiliki",
    "gunkan": "gunakan", "diginakan": "digunakan", "pelbuhan": "pelabuhan",
    "brubah": "berubah", "peribahan": "perubahan", "distujui": "disetujui",
    "menuntjuk": "menunjuk", "kidefikasi": "kodefikasi", "ajulan": "ajuan",
    "peguna": "pengguna", "penguna": "pengguna", "kesalaha": "kesalahan", "infolan": "infokan",
    "reseend": "resend", "billling": "billing", "tai": "tapi", "lampirakna": "lampirkan",
    "infokn": "infokan", "sudahh": "sudah", "lunass": "lunas", "endorsment": "endorsement",
}

_WORD = re.compile(r"[A-Za-z]+")


def perbaiki(teks: str) -> str:
    """Ganti singkatan/salah ketik per kata. Kata berhuruf besar semua (PMKU, SPB)
    tidak disentuh; huruf besar di awal kata dipertahankan."""
    def ganti(m: re.Match) -> str:
        w = m.group(0)
        if len(w) > 1 and w.isupper():
            return w
        baru = KATA.get(w.casefold())
        if baru is None:
            return w
        return baru[0].upper() + baru[1:] if w[0].isupper() else baru
    return _WORD.sub(ganti, teks or "")
