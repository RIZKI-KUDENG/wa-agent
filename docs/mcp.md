# Server MCP

Lewat MCP, agen AI bisa membaca pesan grup dan mengusulkan pesan. Pesan usulan
baru terkirim setelah kamu setujui.

## Tool

| Tool | Fungsi |
|---|---|
| `daftar_grup` | Grup allowlist, jumlah pesan, yang belum diringkas |
| `baca_pesan` | Pesan per grup atau rentang waktu, bisa hanya yang belum diringkas |
| `cari_pesan` | Cari kata atau frasa |
| `statistik` | Hitungan per grup dan yang dibuang filter |
| `tandai_diringkas` | Isi `summarized_at` (hanya DB, tidak menyentuh WA) |
| `cari_catatan_piket` | Cari kasus di basis pengetahuan (spreadsheet dan tanya-jawab grup) |
| `kirim_pesan` | Usulkan lalu setujui pesan ke grup allowlist |
| `status_pesan`, `batalkan_pesan` | Pantau atau batalkan usulan |
| `skema_db` | Daftar tabel wa.db, kolom, dan jumlah baris |
| `query_baca` | Satu query `SELECT`/`WITH` ke wa.db, hanya baca |

Isi pesan yang dibaca agen ikut terkirim ke penyedia model. Pertimbangkan ini
terhadap kebijakan organisasi dan aturan perlindungan data yang berlaku.

## Query baca ke wa.db

`query_baca(sql, batas)` membuat agen bisa langsung menjawab soal isi DB
(autoreply, outbox, pesan, basis pengetahuan) tanpa kamu mengecek manual di
server.

- Koneksinya terpisah, dibuka dengan `mode=ro` dan `PRAGMA query_only`.
  Authorizer SQLite hanya mengizinkan baca, jadi `INSERT`/`UPDATE`/`DELETE`,
  `ATTACH`, `PRAGMA` yang mengubah, dan `load_extension` ditolak. Satu
  statement per panggilan.
- Maksimal 500 baris (default 100) dan 5 detik.
- `outbox.token_hash` dan `kb_vec.vec` selalu keluar `NULL`. Blob lain hanya
  ditulis ukurannya.
- Waktu tersimpan sebagai teks ISO di zona `collector.timezone`, misal
  `2026-12-11T08:00:00`.

Contoh: `SELECT status, COUNT(*) FROM autoreply GROUP BY status`.

## Cara kirim bekerja

Butuh `[send] enabled = true`.

1. Agen memanggil `kirim_pesan(grup, teks)`. Pesan masuk outbox berstatus
   `menunggu` dan agen mendapat token.
2. Agen wajib menunjukkan teksnya ke kamu dan menunggu jawaban setuju. Baru
   setelah itu ia memanggil `kirim_pesan` lagi dengan token dan **teks yang sama
   persis**. Teks berbeda, token salah, atau lewat `token_ttl_minutes`: ditolak.
3. Collector mengecek outbox tiap ~20 detik. Sebelum mengetik, ia memastikan
   chat yang terbuka memang grup tujuan, kolom tulis kosong (supaya draf kamu
   tidak ikut terkirim), dan teks yang terketik sama. Setelah Enter, ia
   memastikan pesan muncul di chat.
4. Tidak ada kirim ulang otomatis. Kalau tidak terverifikasi, statusnya `gagal`
   dan kamu perlu cek manual di HP.

Batasnya: hanya grup allowlist yang sudah pernah dibuka collector,
`max_per_day` pesan per hari, dan jeda `min_gap_seconds`. Chat pribadi tidak
bisa dikirimi.

**Penting:** persetujuan yang sebenarnya ada di client. Set tool `kirim_pesan`
ke "selalu minta izin" atau "needs approval", jangan "always allow". Token
mencegah agen mengubah teks setelah kamu setuju, tapi tidak bisa mencegah agen
yang dibiarkan menyetujui sendiri.

## Claude Code di laptop

```bash
.venv/bin/pip install -e .
claude mcp add wa-agent -- /path/ke/wa-agent/.venv/bin/wa-agent -c /path/ke/wa-agent/config.toml mcp
```

Path relatif di config dihitung dari folder config, jadi aman walau server
dijalankan dari folder lain.

## Lewat SSH (Claude Code atau Claude Desktop)

```bash
claude mcp add wa-agent -- ssh vps sudo -u waagent /opt/wa-agent/venv/bin/wa-agent \
  -c /etc/wa-agent/config.toml mcp
```

Tidak perlu port terbuka. Untuk Claude Desktop, isi perintah yang sama di
`claude_desktop_config.json`.

## Custom connector di claude.ai

claude.ai menghubungi server dari internet, jadi butuh domain dan HTTPS.

1. Buat path rahasia, lalu isi `[mcp] path` dan `allowed_hosts = ["wa.domainmu.id"]`:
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
4. Di claude.ai buka Settings > Connectors > Add custom connector, isi URL
   `https://wa.domainmu.id/<path-rahasia>`, lalu atur izin `kirim_pesan` supaya
   selalu minta persetujuan.

URL lengkap itu setara password. Siapa pun yang tahu bisa membaca pesan dan
mengusulkan kiriman. Kalau bocor, ganti path lalu restart service. Log akses
sengaja dimatikan supaya path tidak tercatat.
