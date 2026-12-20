# Deploy ke VPS

Panduan untuk Ubuntu/Debian minimal tanpa Docker. Collector tidak butuh port
terbuka. Port 80/443 hanya perlu kalau kamu memakai custom connector claude.ai
(lihat [mcp.md](mcp.md)).

## Instalasi

```bash
sudo apt update && sudo apt install -y python3-venv
sudo useradd --system --create-home --home-dir /var/lib/wa-agent --shell /usr/sbin/nologin waagent
sudo chmod 700 /var/lib/wa-agent
sudo mkdir -p /opt/wa-agent /etc/wa-agent
sudo cp -r wa_agent pyproject.toml /opt/wa-agent/
sudo python3 -m venv /opt/wa-agent/venv
# extras opsional: qr (QR di terminal), embed (pencarian berdasarkan makna)
sudo /opt/wa-agent/venv/bin/pip install "/opt/wa-agent[qr,embed]"
# hanya chromium-headless-shell, plus library sistem yang dibutuhkan
sudo PLAYWRIGHT_BROWSERS_PATH=/opt/wa-agent/browsers \
  /opt/wa-agent/venv/bin/playwright install --with-deps --only-shell chromium
sudo cp config.example.toml /etc/wa-agent/config.toml
sudo chown root:waagent /etc/wa-agent/config.toml && sudo chmod 640 /etc/wa-agent/config.toml
```

Kalau RAM VPS 1 GB, tambahkan swap 1 GB. WA Web di headless shell biasanya
memakai 400 sampai 700 MB.

Fungsi singkat supaya perintah di bawah lebih pendek:

```bash
wa() { sudo -u waagent env PLAYWRIGHT_BROWSERS_PATH=/opt/wa-agent/browsers \
  /opt/wa-agent/venv/bin/wa-agent -c /etc/wa-agent/config.toml "$@"; }
```

## Login QR pertama kali

Pastikan service belum jalan, karena profil browser hanya bisa dipakai satu
proses.

```bash
wa login
```

- Kalau atribut QR masih tersedia di WA Web, QR langsung tercetak di terminal
  (butuh extra `qr`).
- Kalau tidak, QR disimpan sebagai PNG dan diperbarui tiap beberapa detik.
  Ambil dari laptop dengan `ssh vps "sudo cat /var/lib/wa-agent/qr.png" > qr.png`,
  lalu buka dan pindai cepat. QR WA berganti sekitar tiap 20 detik.
- Di HP: WhatsApp > Perangkat tertaut > Tautkan perangkat.

Setelah berhasil, PNG QR dihapus otomatis. Sesi tersimpan di
`/var/lib/wa-agent/profile`.

## Cek selector dan isi allowlist

```bash
wa doctor
```

`doctor` mencetak berapa elemen yang cocok untuk tiap selector dan apakah grup
allowlist terlihat di daftar chat. Baris `--` berarti selector itu tidak cocok,
jadi perbaiki di `wa_agent/selectors.py`. Dengan `--buka "Nama Grup"` (hanya
grup allowlist), `doctor` juga mengecek selector pesan dan kolom tulis. Isi
pesan tidak dicetak, hanya bentuk `data-id`, format waktu, dan panjang teks.

Isi `collector.groups` di `/etc/wa-agent/config.toml` dengan nama grup persis
seperti di WA, lalu uji satu putaran:

```bash
wa collect --sekali
wa stats
```

## Jalankan sebagai service

```bash
sudo cp systemd/*.service systemd/*.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now wa-agent.service wa-agent-purge.timer
journalctl -u wa-agent -f      # log hanya berisi hitungan, bukan isi pesan
```

`wa-agent-mcp.service` hanya perlu kalau memakai custom connector claude.ai.
Kunci API (kalau memakai mode Claude) disimpan di `/etc/wa-agent/secrets.env`,
lihat [autoreply.md](autoreply.md).

Kode keluar service:

| Kode | Arti | Yang perlu dilakukan |
|---|---|---|
| 2 | Sesi WA terputus | `wa login` lagi, lalu `sudo systemctl start wa-agent` |
| 3 | `collector.groups` kosong | Isi daftar grup, lalu start lagi |

Keduanya sengaja tidak di-restart otomatis.

## Update ke versi baru

```bash
# 1. Pastikan tidak ada pesan yang sedang dikirim (restart memutus pengiriman).
#    Hasilnya harus kosong:
sudo -u waagent /opt/wa-agent/venv/bin/python -c "import sqlite3; print(sqlite3.connect('/var/lib/wa-agent/wa.db').execute(\"SELECT id, status FROM outbox WHERE status IN ('disetujui','mengirim')\").fetchall())"
# 2. Salin kode baru dan pasang ulang
sudo cp -r wa_agent pyproject.toml /opt/wa-agent/
sudo /opt/wa-agent/venv/bin/pip install "/opt/wa-agent[qr,embed]"
# 3. Bandingkan config.example.toml dengan config kamu, tambahkan opsi baru
# 4. Restart
sudo systemctl restart wa-agent wa-agent-mcp
```

Service memuat paket yang terpasang di venv, bukan folder `/opt/wa-agent/wa_agent`,
jadi langkah `pip install` wajib setiap update.
