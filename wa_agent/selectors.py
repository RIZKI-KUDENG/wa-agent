"""Semua selector DOM WA Web dikumpulkan di sini.

CATATAN PENTING
- WA Web mengganti struktur DOM-nya tanpa pemberitahuan. Kalau collector
  tiba-tiba tidak merekam apa pun, cek file ini dulu.
- Jalankan `python -m wa_agent doctor` untuk melihat selector mana yang masih
  cocok di halaman (hitungan elemen per selector).
- Tiap kunci berisi DAFTAR selector; yang pertama cocok dipakai. Tambahkan
  selector baru di depan, jangan hapus yang lama sampai yakin tidak dipakai.
- Selector berbasis atribut stabil (data-id, data-pre-plain-text, aria-label,
  role) lebih awet daripada nama class acak.
- Belum diverifikasi ke WA Web versi saat kamu menjalankannya (ditulis
  Des 2026 tanpa login). Wajib dicek dengan `doctor` sebelum dipakai.
"""

SELECTORS: dict[str, list[str]] = {
    # Panel daftar chat; ada berarti sudah login.
    "logged_in": ["#pane-side", "div[aria-label='Chat list']", "div[aria-label='Daftar chat']"],
    # QR login. data-ref berisi string QR (kalau masih ada di versi ini).
    "qr_canvas": ["div[data-ref] canvas", "canvas[aria-label*='Scan' i]", "canvas[aria-label*='Pindai' i]"],
    "qr_ref": ["div[data-ref]"],
    # Satu baris chat di daftar chat.
    "chat_row": ["#pane-side div[role='listitem']", "#pane-side div[role='row']"],
    # Judul chat di dalam baris.
    "chat_row_title": ["span[title]"],
    # Badge jumlah pesan belum dibaca di dalam baris.
    "unread_badge": [
        "span[aria-label*='unread' i]",
        "span[aria-label*='belum dibaca' i]",
    ],
    # Kotak pencarian chat (fallback kalau grup tidak terlihat di daftar).
    "search_box": [
        "div[contenteditable='true'][data-tab='3']",
        "#side div[contenteditable='true'][role='textbox']",
        "input[aria-label*='Cari' i]",
        "input[aria-label*='Search' i]",
        "div[contenteditable='true'][aria-label*='Cari' i]",
        "div[contenteditable='true'][aria-label*='Search' i]",
    ],
    # Kolom tulis pesan (hanya dipakai untuk pesan outbox yang sudah disetujui).
    "composer": [
        "#main footer div[contenteditable='true'][role='textbox']",
        "#main footer div[contenteditable='true']",
    ],
    # Panel percakapan yang sedang terbuka.
    "main": ["#main"],
    # Nama chat di header panel percakapan.
    "main_title": ["#main header span[title]", "#main header span[dir='auto']"],
    # Satu gelembung pesan. data-id formatnya:
    #   <fromMe>_<chatId>_<msgKey>[_<participant>]
    #   contoh grup: false_120363000000000000@g.us_3EB0ABCDEF_6281234567890@c.us
    "message": ["div[data-id]"],
    # Pembungkus teks; atributnya berisi "[10.15, 11/12/2026] Nama: ".
    "copyable": ["div.copyable-text[data-pre-plain-text]", "[data-pre-plain-text]"],
    # Teks pesan di dalam pembungkus.
    "text": ["span.selectable-text", "span[dir='ltr']", "span[dir='auto']"],
    # Penanda media (gambar, video, voice note, dokumen, stiker).
    "media": [
        "img[src^='blob:']",
        "video",
        "[data-icon='audio-play']",
        "[data-icon='ptt-status']",
        "[data-icon='audio-download']",
        "[data-icon='document']",
    ],
}

# Batas: pesan panjang dipotong WA dengan tombol "Baca selengkapnya"/"Read more".
# Collector tidak mengekliknya, jadi teks sangat panjang bisa terpotong.
