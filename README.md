# wa-agent: agen WhatsApp Web untuk grup kerja

Menautkan satu akun WhatsApp lewat WA Web (Chromium headless + Playwright),
lalu bekerja hanya di grup yang kamu izinkan. Chat pribadi tidak pernah dibuka.

- **Collector**: merekam teks pesan grup ke SQLite dan membuang basa-basi
  (stiker, "ok", "siap 🙏").
- **Jawab otomatis**: kalau orang yang kamu tentukan men-tag akun ini, bot
  mencari kasus serupa di basis pengetahuanmu lalu membalas ke grup. Sumbernya
  bisa spreadsheet catatan helpdesk (Google Sheets atau .xlsx) dan tanya-jawab
  dari grup WA. Pencariannya gabungan BM25 (SQLite FTS5) dan embedding statis
  opsional, dengan cek relevansi supaya tidak asal jawab. Default-nya tidak
  butuh API key; merangkum dengan Claude API bisa diaktifkan.
- **Server MCP**: agen AI bisa membaca dan mencari pesan, mencari di basis
  pengetahuan, menjalankan query baca ke database, dan mengusulkan pesan.
  Pesan usulan baru terkirim setelah kamu setujui.
- **Ringan**: cukup VPS 1 GB RAM (plus swap), jalan sebagai service systemd di
  jam aktif yang kamu atur.

Selain balasan otomatis, tidak ada pesan yang terkirim tanpa persetujuanmu.
Detail tiap fitur ada di bagian bawah.

## Isi folder

| File | Fungsi |
|---|---|
| `wa_agent/selectors.py` | Semua selector DOM WA Web di satu tempat |
| `wa_agent/observer.js` | MutationObserver di halaman, kirim pesan ke Python |
| `wa_agent/filters.py` | Parsing `data-id`/waktu/pengirim + filter basa-basi |
| `wa_agent/db.py` | Skema SQLite, simpan + dedup, retensi |
| `wa_agent/browser.py` | Buka Chromium dengan profil permanen, login QR |
| `wa_agent/collector.py` | Loop pengumpul, kirim pesan outbox, perintah `doctor` |
| `wa_agent/outbox.py` | Antrean pesan keluar: usulan, persetujuan, batas kirim |
| `wa_agent/mcp_server.py` | MCP server (stdio dan HTTP untuk custom connector) |
| `wa_agent/autoreply.py` | Deteksi tag, susun jawaban otomatis, cek relevansi |
| `wa_agent/kb.py` | Basis pengetahuan dari spreadsheet: unduh, indeks FTS5, pencarian |
| `wa_agent/embed.py` | Embedding statis opsional (numpy + tokenizers, mmap) |
| `wa_agent/qa.py` | Pasangan tanya-jawab dari grup WA untuk basis pengetahuan |
| `wa_agent/kamus.py` | Kamus singkatan dan salah ketik untuk merapikan balasan |
| `config.example.toml` | Contoh konfigurasi |
| `systemd/` | Service collector, MCP HTTP, dan timer retensi harian |
| `tests/` | Uji tanpa WhatsApp: filter, SQLite, collector, autoreply, KB, MCP, observer.js |

## Setup di Ubuntu minimal (tanpa Docker)

```bash
sudo apt update && sudo apt install -y python3-venv
sudo useradd --system --create-home --home-dir /var/lib/wa-agent --shell /usr/sbin/nologin waagent
sudo chmod 700 /var/lib/wa-agent
sudo mkdir -p /opt/wa-agent /etc/wa-agent
sudo cp -r wa_agent pyproject.toml requirements.txt /opt/wa-agent/
sudo python3 -m venv /opt/wa-agent/venv
sudo /opt/wa-agent/venv/bin/pip install /opt/wa-agent   # memasang perintah wa-agent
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

Untuk uji, `wa collect --sekali` mengunjungi semua grup allowlist satu kali
lalu keluar.

`doctor` tidak membuka chat apa pun, kecuali dengan `--buka "Nama Grup"`
(hanya grup allowlist) untuk mengecek selector pesan dan kolom tulis. Isi
pesan tidak dicetak, hanya bentuk `data-id`, format waktu, dan panjang teks. Ia mencetak berapa elemen yang cocok per
selector dan apakah grup di allowlist terlihat di daftar chat. Baris `--`
artinya selector itu tidak cocok; perbaiki di `selectors.py`.

Lalu isi `collector.groups` di `/etc/wa-agent/config.toml` dengan nama grup
persis seperti di WA. Grup di luar daftar tidak pernah dibuka. Chat pribadi
tidak pernah disimpan, walau namanya sama dengan grup di allowlist.

WA Web sekarang tidak menaruh ID grup atau nomor di DOM (`data-id` hanya
berisi kunci pesan). Karena itu pesan hanya direkam setelah collector
sendiri membuka grup dan memverifikasi header: nama grup cocok dan ada
tautan "info grup". Selama pindah chat, perekaman dimatikan dulu, jadi
pesan tidak salah masuk grup. Arah pesan (dari kamu atau orang lain)
dibaca dari ikon ekor gelembung (`tail-out`/`tail-in`).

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

- WA Web hanya merender pesan dari chat yang sedang dibuka, jadi grup harus
  dibuka untuk dibaca. Ada dua jalur:
  - **Hampir realtime** (`watch_seconds = 10`): tiap ~10 detik collector
    melihat daftar chat (tanpa membuka apa pun). Begitu grup allowlist punya
    badge belum dibaca, grup itu dibuka setelah jeda acak 2-8 detik. Jeda
    minimal antar kunjungan ke grup yang sama 60 detik
    (`min_visit_gap_seconds`). Pesan biasanya masuk DB dalam 10-60 detik.
  - **Putaran berkala** (`poll_minutes`): tiap 15 menit (plus acak), dan tiap
    grup dikunjungi minimal tiap 6 jam walau tanpa badge, untuk menangkap
    pesan yang sudah kamu baca duluan di HP.
  Saat grup dibuka, collector scroll turun lalu naik sampai bertemu pesan
  yang sudah tersimpan.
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
  port terbuka. Port 80/443 hanya dibuka kalau memakai custom connector.
- Aktifkan `unattended-upgrades` untuk patch keamanan.
- DB dan profil hanya bisa dibaca user `waagent` (mode 600/700). SQLite
  memakai `secure_delete`, jadi pesan yang kena retensi ditimpa, bukan
  sekadar ditandai hapus.
- Retensi default 14 hari. Perkecil kalau ringkasan sudah berjalan.
- Isi grup instansi adalah data orang lain. Simpan seperlunya, jangan
  dikirim ke layanan lain di luar job ringkasan, dan pertimbangkan memberi
  tahu admin grup.

## MCP: agen membaca dan mengusulkan pesan

Tool yang tersedia:

| Tool | Fungsi |
|---|---|
| `daftar_grup` | Grup allowlist, jumlah pesan, yang belum diringkas |
| `baca_pesan` | Pesan per grup/rentang waktu, bisa hanya yang belum diringkas |
| `cari_pesan` | Cari kata/frasa |
| `statistik` | Hitungan per grup dan yang dibuang filter |
| `tandai_diringkas` | Isi `summarized_at` (hanya DB, tidak menyentuh WA) |
| `kirim_pesan` | Usulkan lalu setujui pesan ke grup allowlist |
| `status_pesan`, `batalkan_pesan` | Pantau atau batalkan usulan |
| `skema_db` | Daftar tabel wa.db, kolom, dan jumlah baris |
| `query_baca` | Satu query `SELECT`/`WITH` bebas ke wa.db, hanya baca |

### Query baca ke wa.db

`query_baca(sql, batas)` supaya agen bisa langsung menjawab soal isi DB
(autoreply, outbox, messages, catatan piket) tanpa kamu cek manual di VPS.

- Koneksi terpisah, dibuka `mode=ro` + `PRAGMA query_only`. Authorizer SQLite
  hanya mengizinkan baca: `INSERT`/`UPDATE`/`DELETE`, `ATTACH`, `PRAGMA` yang
  mengubah, dan `load_extension` ditolak. Satu statement per panggilan.
- Maksimal 500 baris (default 100) dan 5 detik; lewat dari itu query dihentikan.
- `outbox.token_hash` dan `kb_vec.vec` selalu keluar `NULL`, blob lain hanya
  ditulis ukurannya.
- Waktu tersimpan sebagai teks ISO WIB, misal `2026-12-11T08:00:00`.

Contoh: `SELECT status, COUNT(*) FROM autoreply GROUP BY status` atau
`SELECT id, chat_name, status, error FROM outbox ORDER BY id DESC LIMIT 20`.

Isi pesan tetap ikut terkirim ke penyedia model saat agen membacanya, sama
seperti `baca_pesan`.

### Cara kirim bekerja

1. Agen memanggil `kirim_pesan(grup, teks)`. Pesan masuk outbox berstatus
   `menunggu` dan agen mendapat token.
2. Agen wajib menunjukkan teksnya ke kamu dan menunggu jawaban setuju.
   Setelah itu baru ia memanggil `kirim_pesan` lagi dengan token **dan teks
   yang sama persis**. Teks beda, token salah, atau lewat 10 menit: ditolak.
3. Collector mengecek outbox tiap ~20 detik. Sebelum mengetik, ia memastikan
   chat yang terbuka benar grup tujuan (nama di header dan penanda grup), kolom tulis
   kosong (draf kamu tidak ikut terkirim), dan teks yang terketik sama.
   Setelah Enter, ia memastikan pesan muncul di chat.
4. Tidak ada kirim ulang otomatis. Kalau tidak terverifikasi, status `gagal`
   dan kamu cek manual di HP.

Batas: hanya grup allowlist yang sudah pernah dibuka collector, maksimal
10 pesan per hari, jeda minimal 60 detik (atur di `[send]`). Chat pribadi
tidak bisa dikirimi.

**Penting:** persetujuan yang sebenarnya ada di client. Set tool
`kirim_pesan` ke "selalu minta izin" atau "needs approval", jangan "always
allow". Token di langkah 2 mencegah agen mengubah teks setelah kamu setuju,
tapi tidak bisa mencegah agen yang dibiarkan menyetujui sendiri.

### Pakai di laptop (Claude Code)

Pasang project sebagai paket supaya perintah `wa-agent` bisa dipanggil dari
folder mana pun, lalu daftarkan (ganti path sesuai lokasi project):

```bash
.venv/bin/pip install -e .
claude mcp add wa-agent -- /path/ke/wa-agent/.venv/bin/wa-agent -c /path/ke/wa-agent/config.toml mcp
```

Path relatif di config (`data/wa.db`) dihitung dari folder config, jadi
aman walau Claude Code menjalankan server dari folder lain.

### Pakai lewat SSH (Claude Code / Claude Desktop)

```bash
claude mcp add wa-agent -- ssh vps sudo -u waagent /opt/wa-agent/venv/bin/wa-agent \
  -c /etc/wa-agent/config.toml mcp
```

Tidak perlu port terbuka. Untuk Claude Desktop, isi perintah yang sama di
`claude_desktop_config.json`.

### Custom connector di claude.ai

claude.ai menghubungi server dari internet, jadi butuh domain dan HTTPS.

1. Buat path rahasia, isi `[mcp] path` dan `allowed_hosts = ["wa.domainmu.id"]`:
   ```bash
   python3 -c "import secrets; print('/' + secrets.token_urlsafe(32))"
   ```
2. Jalankan service MCP (hanya mendengar di 127.0.0.1:8765):
   ```bash
   sudo cp systemd/wa-agent-mcp.service /etc/systemd/system/
   sudo systemctl daemon-reload && sudo systemctl enable --now wa-agent-mcp
   ```
3. Pasang Caddy untuk HTTPS otomatis. Isi `/etc/caddy/Caddyfile`:
   ```
   wa.domainmu.id {
       reverse_proxy 127.0.0.1:8765
   }
   ```
   Lalu `sudo ufw allow 80,443/tcp && sudo systemctl reload caddy`.
4. Di claude.ai: Settings > Connectors > Add custom connector, URL
   `https://wa.domainmu.id/<path-rahasia>`. Lalu atur izin tool
   `kirim_pesan` supaya selalu minta persetujuan.

URL lengkap itu setara password: siapa pun yang tahu bisa membaca pesan dan
mengusulkan kiriman. Jangan dibagikan. Ganti path (dan restart service)
kalau bocor. Log akses sengaja dimatikan supaya path tidak tercatat.

Isi pesan grup yang dibaca agen ikut terkirim ke penyedia model (Anthropic).
Pertimbangkan ini terhadap kebijakan instansi dan UU PDP.

## Jawab otomatis dari catatan piket (autoreply)

Kalau pengirim di `[autoreply] senders` men-tag akun ini di grup allowlist,
collector mencari kasus serupa di Google Sheets "FORM PIKET" (`[kb] sheets`),
lalu membalas langsung ke grup **tanpa persetujuan**. Mode `template` (default,
gratis) membalas dengan kasus yang lolos cek relevansi (di bawah) apa adanya; mode `claude`
merangkumnya dengan Claude API. Catatan piket juga bisa dicari lewat MCP
(`cari_catatan_piket`). Pesan lain dan tag dari orang lain diabaikan. `kirim_pesan`
lewat MCP tetap dua langkah.

- Indeks: SQLite FTS5 (BM25) di `wa.db`, tanpa model lokal. Hanya tab harian
  (nama tab = tanggal) yang diambil; nama dan nomor pelapor tidak disimpan.
  Sheet diunduh ulang tiap `refresh_hours` oleh collector.
- Akses sheet tanpa membuat publik: buat service account di Google Cloud
  (aktifkan Google Drive API), share tiap sheet ke email service account
  sebagai Viewer, simpan kunci JSON-nya di server, lalu isi
  `[kb] service_account_file`. Tanpa itu sheet harus dishare lewat link.
- `wa-agent kb-impor <link/ID> file.xlsx` mengimpor file unduhan manual.
- Butuh `[send] enabled = true`. Mode `claude` juga butuh `ANTHROPIC_API_KEY`:

```bash
echo 'ANTHROPIC_API_KEY=sk-ant-...' | sudo tee /etc/wa-agent/secrets.env >/dev/null
sudo chmod 600 /etc/wa-agent/secrets.env
```

Pencarian berdasarkan makna (opsional): isi `[kb] embedding_dir` dengan folder
model embedding statis `hotchpotch/bekko-static-embedding-v1` (INT8, 256
dimensi, sekitar 55 MB). Tabel embedding-nya diekspor sekali dari ONNX supaya
server hanya butuh numpy + tokenizers (tanpa onnxruntime), dan dibuka dengan
mmap (tambahan RAM sekitar 65 MB):

```bash
pip install onnx huggingface_hub   # di laptop, bukan di server
python - <<'PY'
import numpy as np, onnx
from onnx import numpy_helper
from huggingface_hub import hf_hub_download
repo = "hotchpotch/bekko-static-embedding-v1"
m = onnx.load(hf_hub_download(repo, "onnx/model_int8_dim256.onnx"))
d = {i.name: numpy_helper.to_array(i) for i in m.graph.initializer}
np.save("emb_int8.npy", d["embedding_int8"])
np.save("emb_scale.npy", d["row_scales"].astype(np.float32).ravel())
import shutil; shutil.copy(hf_hub_download(repo, "tokenizer.json"), "tokenizer.json")
PY
```

Hasil pencarian digabung dengan reciprocal rank fusion; kasus yang dipertimbangkan
hanya yang cocok minimal 2 kata atau kemiripan makna >= 0.55.

Cek relevansi sebelum menjawab (tanpa API key):

- Saringan kata: kalau pertanyaannya soal mengubah/membatalkan/salah input,
  kasusnya juga harus soal itu dan berbagi objek (pandu, PKK, PPK, billing, ...).
  "salah satu" atau "nominal salah" tidak dianggap niat mengubah.
- Saringan gejala: kalau pertanyaan menyebut gejala (muncul, error/gagal, hilang,
  dobel, lunas, lambat, nyangkut), kasusnya harus menyebut gejala yang sama.
- Ambang embedding di `[autoreply]` (hanya kalau `[kb] embedding_dir` diisi):
  `min_cos` (0.55) = makna saja cukup jadi kandidat; `wajib_cos` (0.6; 0 = mati) =
  kasus dengan cos di bawahnya selalu dibuang walau berbagi kata;
  `kuat_cos` (0.7) = batas pembuka yang yakin. Nilai default dikalibrasi dengan
  embedding statis bekko pada ~70 pertanyaan berlabel (lihat catatan di
  `config.example.toml`). Lihat skor cos tiap kasus dengan
  `wa-agent kb-cari "pertanyaan"`, lalu atur `wajib_cos` sedikit di atas skor
  kasus yang nyasar dan di bawah skor kasus yang benar.
- Opsional `rerank = "claude"`: Claude ikut menilai kandidat (butuh
  `ANTHROPIC_API_KEY`). Default `"mati"`. Kalau penilaian gagal, saringan di atas dipakai.
- Tidak ada kasus yang cocok: `no_match = "diam"` (default) tidak membalas, status
  `tidak_cocok` di tabel autoreply. `no_match = "balas"` membalas "belum
  menemukan kasus serupa".
- Kalimat pembuka hanya yakin ("Kasus seperti ini sudah beberapa kali masuk")
  kalau semua kasusnya cocok kuat; selain itu "Ada kasus yang mungkin mirip...,
  mohon dicek lagi".

Uji tanpa mengirim apa pun:

```bash
wa-agent kb-sync
wa-agent kb-cari "double billing"
wa-agent jawab "@kudeng billing sudah bayar tapi belum lunas"
```

Batas: `max_per_day` jawaban per hari (terpisah dari jatah kirim manual), tag
lebih tua dari `max_age_minutes` tidak dijawab, dan collector hanya aktif di
`active_hours`.

### Tanya-jawab dari grup (kb.qa_groups)

Grup di `kb.qa_groups` (mis. `["Q&A INAPORTNET"]`, harus juga ada di
`collector.groups`) jadi sumber tambahan, tanpa AI:

- **Balas (reply)**: pesan yang dikutip = pertanyaan, balasannya = jawaban.
- **Tanpa Balas**: jawaban dipasangkan dengan pertanyaan terbaru dari orang lain
  dalam 30 menit sebelumnya, kategori "Diskusi grup (belum pasti)". Dipakai
  autoreply hanya kalau tidak ada hasil yang lebih yakin; diganti otomatis kalau
  belakangan ada yang menjawab lewat Balas.
- Jawaban/pertanyaan yang terpecah ke beberapa gelembung beruntun dari orang yang
  sama (jeda <= 5 menit) digabung.
- Dibuang: basa-basi, jawaban terlalu pendek atau berupa pertanyaan balik, tag
  seperti "@kudeng bantu jawab dong", dan semua jawaban bot. Nama, nomor, email,
  dan @mention dihapus. Pasangan disimpan di `kb_piket` (`sheet_id = 'wa-qa'`),
  jadi tidak ikut terhapus retensi pesan. Status per pesan: tabel `kb_qa`.

Tag tanpa isi ("@kudeng bantu jawab dong"): kalau tag-nya me-reply pesan,
pertanyaannya diambil dari pesan itu. Kalau tidak, dicari mundur 60 menit pesan
dari orang lain yang mirip pertanyaan (pesan yang terlihat seperti jawaban
dilewati). Kalau tidak ada yang jelas, bot minta ditag ulang sambil Balas.

## Uji tanpa WhatsApp

```bash
python3 -m unittest discover -s tests -t .       # filter, SQLite, collector, outbox, MCP
npm i jsdom && node tests/test_observer.mjs      # observer.js di DOM tiruan
```
