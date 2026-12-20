# wa-agent

Agen WhatsApp Web yang merekam pesan grup dan menjawab pertanyaan dari basis
pengetahuanmu sendiri (RAG), tanpa API key. Satu akun WhatsApp ditautkan lewat
WA Web (Chromium headless + Playwright), lalu agen hanya bekerja di grup yang
kamu izinkan.

Contoh pemakaian:

- **Customer service.** Pelanggan bertanya atau mengeluh di grup support. CS
  cukup Balas pesan itu sambil men-tag akun bot, lalu bot menjawab dari catatan
  kasus lama dan tanya-jawab sebelumnya.
- **Helpdesk internal.** Tim piket atau IT menjawab kendala aplikasi yang
  berulang dari catatan tindak lanjut di spreadsheet.
- **Komunitas atau kelas.** FAQ yang terus ditanyakan ulang dijawab dari
  riwayat tanya-jawab grup.
- **Arsip dan ringkasan.** Agen AI lewat MCP membaca, mencari, dan merangkum
  isi grup.

Saat ini agen hanya bekerja di **grup**. Chat pribadi tidak pernah dibuka, jadi
bot belum bisa menjawab pelanggan yang menghubungi lewat chat pribadi.

> **Peringatan.** Otomasi WA Web tidak didukung resmi oleh WhatsApp dan bisa
> melanggar ketentuan layanannya. Akun yang dipakai berisiko dibatasi atau
> diblokir. Pakai nomor yang siap menanggung risiko itu, dan ingat bahwa isi
> grup adalah data orang lain.

## Fitur

- **Collector.** Merekam teks pesan grup ke SQLite dan membuang basa-basi
  (stiker, "ok", "siap 🙏"). Grup dibuka hampir realtime saat ada badge belum
  dibaca, plus putaran berkala.
- **Jawab otomatis (RAG).** Kalau orang yang kamu tentukan (misal tim CS)
  men-tag akun ini, bot mencari kasus serupa di basis pengetahuan lalu membalas
  ke grup. Sumbernya spreadsheet tanya-jawab atau catatan kasus (Google Sheets
  atau .xlsx) dan tanya-jawab dari grup WA. Pencarian memakai BM25 (SQLite FTS5) dan embedding statis opsional, dengan cek
  relevansi supaya tidak asal jawab. Default-nya tanpa API key.
- **Server MCP.** Agen AI (Claude Code, Claude Desktop, claude.ai) bisa membaca
  dan mencari pesan, mencari di basis pengetahuan, menjalankan query baca ke
  database, dan mengusulkan pesan. Usulan baru terkirim setelah kamu setujui.
- **Ringan.** Cukup VPS 1 GB RAM plus swap, jalan sebagai service systemd di jam
  aktif yang kamu atur.

Selain balasan otomatis, tidak ada pesan yang terkirim tanpa persetujuanmu.

## Mulai cepat (laptop)

Butuh Python 3.11+.

```bash
git clone https://github.com/<akunmu>/wa-agent && cd wa-agent
python3 -m venv .venv
.venv/bin/pip install -e ".[qr,embed]"
.venv/bin/playwright install chromium

cp config.example.toml config.toml
# ubah path di [browser] dan [storage] ke folder lokal, misal "data/profile"
# dan "data/wa.db", lalu isi [collector] groups dengan nama grup persis

.venv/bin/wa-agent -c config.toml login --headed   # pindai QR dari HP
.venv/bin/wa-agent -c config.toml doctor           # cek selector WA Web
.venv/bin/wa-agent -c config.toml collect --sekali # kunjungi tiap grup sekali
.venv/bin/wa-agent -c config.toml stats
```

Path relatif di config dihitung dari folder config. Untuk jalan terus di
server, ikuti [docs/deploy-vps.md](docs/deploy-vps.md).

## Perintah

Semua perintah: `wa-agent -c config.toml <perintah>`.

| Perintah | Fungsi |
|---|---|
| `login [--headed]` | Tampilkan QR dan tautkan perangkat |
| `collect [--sekali] [--max-hours N]` | Jalankan collector (`--sekali`: satu putaran lalu keluar) |
| `doctor [--buka "Grup"]` | Cek selector DOM. Tanpa `--buka` tidak membuka chat apa pun |
| `stats` | Jumlah pesan per grup dan yang dibuang filter |
| `purge` | Hapus pesan yang lebih tua dari `retention_days` |
| `kb-sync` | Unduh dan indeks ulang spreadsheet di `[kb] sheets` |
| `kb-impor <link/ID> file.xlsx` | Impor file .xlsx yang diunduh manual |
| `kb-cari "teks" [-n N]` | Uji pencarian basis pengetahuan, lengkap dengan skor |
| `jawab "teks"` | Uji jawaban otomatis tanpa mengirim apa pun |
| `mcp [--http]` | Server MCP (stdio, atau HTTP untuk custom connector) |

`collect` dan `doctor` memakai profil browser yang sama dengan service. Hentikan
service dulu sebelum menjalankannya.

## Konfigurasi

Salin `config.example.toml`. Tiap opsi sudah diberi komentar di sana.

| Bagian | Isi |
|---|---|
| `[browser]` | Folder profil (sesi WA), headless, user agent, lokasi PNG QR |
| `[storage]` | Lokasi database dan lama simpan pesan |
| `[collector]` | **Wajib:** daftar grup. Juga jadwal kunjungan dan jam aktif |
| `[filter]` | Aturan buang basa-basi dan duplikat |
| `[send]` | Kirim pesan (mati secara default), batas per hari dan jeda |
| `[mcp]` | Host, port, path rahasia untuk mode HTTP |
| `[kb]` | Sumber basis pengetahuan, embedding, grup tanya-jawab |
| `[autoreply]` | Siapa yang memicu, teks tag, mode, ambang relevansi |

## Dokumentasi

- [Deploy ke VPS](docs/deploy-vps.md): instalasi, login QR, systemd, update
- [Server MCP](docs/mcp.md): tool, alur kirim pesan, Claude Code, claude.ai
- [Jawab otomatis](docs/autoreply.md): format spreadsheet, embedding, cek relevansi, menyesuaikan ke domainmu
- [Cara kerja collector](docs/cara-kerja.md): cara grup dibuka, filter, batasan WA Web
- [Keamanan dan data pribadi](docs/keamanan.md)
- [Troubleshooting](docs/troubleshooting.md)

## Struktur kode

| File | Fungsi |
|---|---|
| `wa_agent/__main__.py` | CLI |
| `wa_agent/browser.py` | Chromium dengan profil permanen, login QR |
| `wa_agent/selectors.py` | Semua selector DOM WA Web di satu tempat |
| `wa_agent/observer.js` | MutationObserver di halaman, kirim pesan ke Python |
| `wa_agent/collector.py` | Loop collector, kirim pesan outbox, `doctor` |
| `wa_agent/filters.py` | Parsing `data-id`, waktu, pengirim, filter basa-basi |
| `wa_agent/db.py` | Skema SQLite, dedup, retensi |
| `wa_agent/outbox.py` | Antrean pesan keluar: usulan, persetujuan, batas kirim |
| `wa_agent/mcp_server.py` | Server MCP (stdio dan HTTP) |
| `wa_agent/autoreply.py` | Deteksi tag, susun jawaban, cek relevansi |
| `wa_agent/kb.py` | Basis pengetahuan dari spreadsheet: unduh, indeks FTS5, cari |
| `wa_agent/embed.py` | Embedding statis opsional (numpy + tokenizers, mmap) |
| `wa_agent/qa.py` | Pasangan tanya-jawab dari grup WA |
| `wa_agent/kamus.py` | Kamus singkatan dan salah ketik untuk merapikan balasan |
| `systemd/` | Service collector, MCP HTTP, dan timer retensi harian |

## Uji

Tidak butuh WhatsApp:

```bash
.venv/bin/python -m unittest discover -s tests -t .
npm i jsdom && node tests/test_observer.mjs      # observer.js di DOM tiruan
```

Setelah mengubah selector atau collector, cek juga di WA sungguhan dengan
`collect --sekali` dan `doctor --buka "Nama Grup"`.

## Lisensi

[MIT](LICENSE).
