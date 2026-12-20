# Keamanan dan data pribadi

## Sesi WhatsApp

- Folder profil browser (`[browser] profile_dir`) setara password WA. Jangan
  disalin dan jangan di-backup ke tempat bersama.
- Untuk mencabut akses: HP > WhatsApp > Perangkat tertaut > keluarkan perangkat.

## Server

- SSH hanya dengan key (`PasswordAuthentication no`) dan matikan login root.
- `ufw default deny incoming`, lalu izinkan SSH saja. Collector tidak butuh
  port terbuka. Buka 80/443 hanya kalau memakai custom connector claude.ai.
- Aktifkan `unattended-upgrades` untuk patch keamanan.
- DB dan profil hanya bisa dibaca user `waagent` (mode 600/700).
- File rahasia (`secrets.env`, kunci service account, `[mcp] path`) jangan
  pernah di-commit. `config.toml` sudah ada di `.gitignore`.

## Data

- Isi grup adalah data orang lain. Simpan seperlunya dan ikuti aturan
  perlindungan data yang berlaku di tempatmu (di Indonesia: UU PDP).
- Retensi default 14 hari (`[storage] retention_days`), dijalankan harian oleh
  `wa-agent-purge.timer`. SQLite memakai `secure_delete`, jadi pesan yang
  dihapus ditimpa, bukan sekadar ditandai.
- Isi pesan yang dibaca agen lewat MCP, atau dirangkum dengan mode `claude`,
  ikut terkirim ke penyedia model.
- Basis pengetahuan tidak menyimpan nama dan nomor pelapor. Tanya-jawab dari
  grup dibersihkan dari nama, nomor, email, dan @mention.
- Pertimbangkan untuk memberi tahu admin grup bahwa ada agen yang merekam.
