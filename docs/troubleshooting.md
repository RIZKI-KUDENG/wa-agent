# Troubleshooting

| Gejala | Penyebab umum | Solusi |
|---|---|---|
| Service berhenti dengan exit 2 | Sesi WA terputus atau perangkat dikeluarkan | `wa-agent login`, lalu start service lagi |
| Service berhenti dengan exit 3 | `collector.groups` kosong | Isi daftar grup |
| `collect` atau `doctor` gagal membuka browser | Profil sedang dipakai service | `sudo systemctl stop wa-agent` dulu |
| `stats` tidak bertambah | Selector WA Web berubah | `wa-agent doctor`, lalu perbaiki `wa_agent/selectors.py` |
| Grup tidak pernah dibuka | Nama di `collector.groups` tidak persis sama | Salin nama dari WA Web, termasuk emoji dan spasi |
| QR tidak muncul di terminal | Extra `qr` belum terpasang, atau atribut QR tidak tersedia | Ambil PNG di `[browser] qr_path` |
| Tag tidak dijawab | Teks tag beda dengan `mention`, atau pengirim tidak ada di `senders` | Log collector mencatat tag yang tidak cocok. Tag ke akun sendiri tampil sebagai nama profil akun |
| Bot menjawab dengan kasus yang tidak nyambung | Ambang terlalu longgar | Naikkan `wajib_cos`, cek skor dengan `kb-cari` |
| Bot terlalu sering diam | Ambang terlalu ketat atau data kurang | Turunkan `wajib_cos`, lihat status `tidak_cocok` di tabel `autoreply` |
| Pesan outbox berstatus `gagal` | Pengiriman tidak bisa diverifikasi | Cek manual di HP. Tidak ada kirim ulang otomatis |
| Perubahan kode tidak berpengaruh di VPS | Service memuat paket di venv | `pip install` ulang, lihat [deploy-vps.md](deploy-vps.md#update-ke-versi-baru) |
| Waktu di `journalctl` beda dengan DB | journald memakai UTC, DB memakai `collector.timezone` | Set zona waktu server, misal `sudo timedatectl set-timezone Asia/Jakarta` |
