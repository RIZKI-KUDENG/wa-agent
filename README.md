# wa-agent: pengumpul grup WA kerja (baca saja)

Membuka WA Web asli di Chromium headless, merekam teks pesan dari grup yang
kamu izinkan, menyaring basa-basi, lalu menyimpannya ke SQLite. Ringkasan LLM
dan bot Telegram adalah langkah berikutnya; kolom `summarized_at` sudah
disiapkan untuk itu.

**Tidak ada fungsi kirim pesan.** Interaksi dengan halaman hanya klik baris
chat, kotak cari, scroll, dan tombol Escape.

Kenapa Python: Playwright Python sudah matang, `sqlite3` dan `tomllib` ada di
stdlib (dependensi cuma Playwright), dan job ringkasan LLM nanti juga paling
gampang ditulis di Python.

## Isi folder

| File | Fungsi |
|---|---|
| `wa_agent/selectors.py` | Semua selector DOM WA Web di satu tempat |
| `wa_agent/observer.js` | MutationObserver di halaman, kirim pesan ke Python |
| `wa_agent/filters.py` | Parsing `data-id`/waktu/pengirim + filter basa-basi |
| `wa_agent/db.py` | Skema SQLite, simpan + dedup, retensi |
| `wa_agent/browser.py` | Buka Chromium dengan profil permanen, login QR |
| `wa_agent/collector.py` | Loop pengumpul dan perintah `doctor` |
| `config.example.toml` | Contoh konfigurasi |
| `systemd/` | Service collector + timer retensi harian |
| `tests/` | Uji filter, SQLite, collector, dan observer.js (tanpa WhatsApp) |

## Setup di Ubuntu minimal (tanpa Docker)

```bash
sudo apt update && sudo apt install -y python3-venv
sudo useradd --system --create-home --home-dir /var/lib/wa-agent --shell /usr/sbin/nologin waagent
sudo chmod 700 /var/lib/wa-agent
sudo mkdir -p /opt/wa-agent /etc/wa-agent
sudo cp -r wa_agent requirements.txt /opt/wa-agent/
sudo python3 -m venv /opt/wa-agent/venv
sudo /opt/wa-agent/venv/bin/pip install -r /opt/wa-agent/requirements.txt
# hanya chromium-headless-shell, plus library sistem yang dibutuhkan
sudo PLAYWRIGHT_BROWSERS_PATH=/opt/wa-agent/browsers \
  /opt/wa-agent/venv/bin/playwright install --with-deps --only-shell chromium
sudo cp config.example.toml /etc/wa-agent/config.toml
sudo chown root:waagent /etc/wa-agent/config.toml && sudo chmod 640 /etc/wa-agent/config.toml
```

Kalau RAM VPS 1 GB, tambahkan swap 1 GB. WA Web di headless shell biasanya
makan 400 sampai 700 MB.

Alias biar perintah di bawah lebih pendek:

```bash
wa() { sudo -u waagent env PLAYWRIGHT_BROWSERS_PATH=/opt/wa-agent/browsers \
  /opt/wa-agent/venv/bin/python -m wa_agent -c /etc/wa-agent/config.toml "$@"; }
# jalankan dari /opt/wa-agent:  cd /opt/wa-agent && wa stats
```

## Login QR pertama kali

Pastikan service belum jalan (profil browser hanya bisa dipakai satu proses).

```bash
cd /opt/wa-agent && wa login
```

- Kalau atribut QR masih tersedia di WA Web, QR tercetak langsung di terminal.
- Kalau tidak, QR disimpan sebagai PNG dan diperbarui tiap beberapa detik.
  Ambil dari laptop: `ssh vps "sudo cat /var/lib/wa-agent/qr.png" > qr.png`,
  lalu buka dan pindai cepat (QR WA berganti sekitar 20 detik sekali).
- Di HP: WhatsApp > Perangkat tertaut > Tautkan perangkat.

Setelah berhasil, PNG QR dihapus otomatis. Sesi tersimpan di
`/var/lib/wa-agent/profile`.

## Cek selector dan isi allowlist

```bash
cd /opt/wa-agent && wa doctor
```

`doctor` tidak membuka chat apa pun. Ia mencetak berapa elemen yang cocok per
selector dan apakah grup di allowlist terlihat di daftar chat. Baris `--`
artinya selector itu tidak cocok; perbaiki di `selectors.py`.

Lalu isi `collector.groups` di `/etc/wa-agent/config.toml` dengan nama grup
persis seperti di WA. Grup di luar daftar tidak pernah dibuka. Chat pribadi
tidak pernah disimpan (dicek dari ID `@g.us`).

Saat grup pertama kali dibuka, collector mencatat `chat_id` grup itu
(tabel `chat_groups`). Setelah itu pesan dicocokkan ke allowlist lewat
`chat_id`, bukan lewat judul header, jadi pesan tidak salah masuk grup
walau header telat berganti saat pindah chat.

## Jalankan sebagai service

```bash
sudo cp systemd/*.service systemd/*.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now wa-agent.service wa-agent-purge.timer
journalctl -u wa-agent -f      # log hanya berisi hitungan, bukan isi pesan
cd /opt/wa-agent && wa stats   # pesan per grup + yang dibuang
```

Kalau sesi WA terputus, service berhenti dengan exit 2 dan tidak restart
sendiri. Jalankan `wa login` lagi, lalu `sudo systemctl start wa-agent`.
Kalau `collector.groups` kosong, service berhenti dengan exit 3 (juga tanpa
restart).

## Cara kerja dan batasannya

- WA Web hanya merender pesan dari chat yang sedang dibuka. Karena itu tiap
  15 menit (plus acak) collector membuka grup allowlist yang punya badge
  belum dibaca, scroll turun, lalu scroll naik sampai bertemu pesan yang sudah
  tersimpan. Tiap grup juga dikunjungi minimal tiap 6 jam walau tanpa badge.
- **Membuka grup = menandai dibaca.** Centang biru di grup tetap terkirim
  walau laporan dibaca dimatikan. Kalau yang ditautkan WA kerjamu sendiri,
  badge belum dibaca di HP ikut hilang.
- Filter membuang stiker, media tanpa caption, pesan sistem, basa-basi
  ("ok", "siap pak 🙏", "wkwk"), dan teks sama di grup yang sama dalam 24 jam.
  Yang dibuang hanya dihitung, isinya tidak disimpan. "sudah", "setuju",
  "betul" sengaja tidak dibuang karena bisa jadi jawaban penting.
- Pesan sangat panjang bisa terpotong di "Baca selengkapnya".
- Waktu kirim diambil dari atribut `data-pre-plain-text`; formatnya ikut
  bahasa HP. Kalau gagal dibaca, `sent_at` kosong tapi `sent_at_raw` tetap ada.
- Kotak cari hanya diketik setelah dicek bahwa elemen dan fokus keyboard
  berada di luar panel chat dan kolom tulis pesan. Setelah dipakai, isinya
  dikosongkan lagi supaya daftar chat tidak tersaring.
- Selector WA Web bisa berubah kapan saja. Jalankan `doctor` kalau `stats`
  berhenti bertambah.

## Keamanan VPS dan data (UU PDP)

- Folder `profile/` setara password WA. Jangan disalin, jangan di-backup ke
  tempat bersama. Untuk mencabut akses: HP > Perangkat tertaut > keluarkan.
- SSH pakai key saja (`PasswordAuthentication no`), matikan login root,
  `ufw default deny incoming` lalu izinkan SSH saja. Collector tidak butuh
  port terbuka.
- Aktifkan `unattended-upgrades` untuk patch keamanan.
- DB dan profil hanya bisa dibaca user `waagent` (mode 600/700). SQLite
  memakai `secure_delete`, jadi pesan yang kena retensi ditimpa, bukan
  sekadar ditandai hapus.
- Retensi default 14 hari. Perkecil kalau ringkasan sudah berjalan.
- Isi grup instansi adalah data orang lain. Simpan seperlunya, jangan
  dikirim ke layanan lain di luar job ringkasan, dan pertimbangkan memberi
  tahu admin grup.

## Uji tanpa WhatsApp

```bash
python3 -m unittest discover -s tests -t .       # filter, parsing, SQLite, collector
npm i jsdom && node tests/test_observer.mjs      # observer.js di DOM tiruan
```

## Langkah berikutnya

Job ringkasan: ambil `SELECT ... FROM messages WHERE summarized_at IS NULL`,
kelompokkan per grup, rangkum dengan LLM, kirim ke Telegram, lalu isi
`summarized_at`.
