# Cara kerja collector

## Membuka grup

WA Web hanya merender pesan dari chat yang sedang dibuka, jadi grup harus
dibuka supaya bisa dibaca. Ada dua jalur:

- **Hampir realtime** (`watch_seconds`, default 10). Tiap beberapa detik
  collector melihat daftar chat tanpa membuka apa pun. Begitu grup allowlist
  punya badge belum dibaca, grup itu dibuka setelah jeda acak 2 sampai 8 detik.
  Kunjungan ke grup yang sama berjarak minimal `min_visit_gap_seconds`. Pesan
  biasanya masuk DB dalam 10 sampai 60 detik.
- **Putaran berkala** (`poll_minutes` plus acak). Tiap grup juga dikunjungi
  minimal tiap `full_visit_hours` walau tanpa badge, untuk menangkap pesan yang
  sudah kamu baca duluan di HP.

Saat grup dibuka, collector scroll turun lalu naik sampai bertemu pesan yang
sudah tersimpan (paling banyak `max_scroll_up` kali).

Di luar `active_hours`, collector diam.

## Memastikan grup yang benar

WA Web tidak menaruh ID grup atau nomor di DOM (`data-id` hanya berisi kunci
pesan). Karena itu pesan hanya direkam setelah collector sendiri membuka grup
dan memverifikasi header: nama grup cocok dan ada tautan "info grup". Selama
pindah chat, perekaman dimatikan dulu supaya pesan tidak salah masuk grup.
Chat pribadi tidak pernah disimpan, walau namanya sama dengan grup di
allowlist.

Arah pesan (dari kamu atau orang lain) dibaca dari ikon ekor gelembung
(`tail-out`/`tail-in`).

Kotak cari hanya diketik setelah dicek bahwa elemen dan fokus keyboard berada di
luar panel chat dan kolom tulis pesan. Setelah dipakai, isinya dikosongkan lagi
supaya daftar chat tidak tersaring.

## Filter

Yang dibuang: stiker, media tanpa caption, pesan sistem, basa-basi ("ok", "siap
pak 🙏", "wkwk"), dan teks yang sama di grup yang sama dalam `dup_window_hours`.
Pesan yang dibuang hanya dihitung, isinya tidak disimpan. Kata seperti "sudah",
"setuju", dan "betul" sengaja tidak dibuang karena bisa jadi jawaban penting.
Tambahkan kata basa-basi sendiri di `[filter] extra_noise_words`.

## Batasan

- **Membuka grup berarti menandai dibaca.** Centang biru tetap terkirim walau
  laporan dibaca dimatikan. Kalau yang ditautkan adalah WA yang juga kamu pakai
  di HP, badge belum dibaca di HP ikut hilang.
- Pesan yang sangat panjang bisa terpotong di "Baca selengkapnya".
- Waktu kirim diambil dari atribut `data-pre-plain-text`, yang formatnya ikut
  bahasa HP (atur `[filter] date_order`). Kalau gagal dibaca, `sent_at` kosong
  tapi `sent_at_raw` tetap tersimpan.
- Selector WA Web bisa berubah kapan saja. Semuanya ada di
  `wa_agent/selectors.py`. Jalankan `doctor` kalau `stats` berhenti bertambah.
