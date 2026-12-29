# Jawab otomatis dari basis pengetahuan

Kalau pengirim di `[autoreply] senders` men-tag akun ini (`mention`) di grup
allowlist, collector mencari kasus serupa di basis pengetahuan lalu membalas
langsung ke grup **tanpa persetujuan**. Tag dari orang lain diabaikan.
`kirim_pesan` lewat MCP tetap dua langkah.

Syarat: `[send] enabled = true` dan `[autoreply] enabled = true`.

## Sumber 1: spreadsheet catatan helpdesk

Isi `[kb] sheets` dengan link atau ID Google Sheets (boleh lebih dari satu,
misal satu per bulan). Formatnya:

- Baris judul kolom ada di 10 baris pertama tiap tab, dan harus memuat kolom
  `PERMASALAHAN`.
- Kolom yang dibaca (huruf besar/kecil bebas):

  | Kolom | Dipakai untuk |
  |---|---|
  | `PERMASALAHAN` | **Wajib.** Pertanyaan atau kendala |
  | `TINDAK LANJUT` | Jawaban atau solusi |
  | `KATEGORI`, `SUB KATEGORI` | Pengelompokan |
  | `STATUS` | Prioritas (LOW/MEDIUM/HIGH) |
  | `HASIL`, `CATATAN`, `PETUGAS`, `KODE PELABUHAN` | Info tambahan |

  Kolom lain (nama pelapor, nomor, waktu, dan sebagainya) diabaikan dan tidak
  disimpan.
- Kalau ada tab bernama tanggal (`05.01.2026`, `5-1-26`, ...), hanya tab itu
  yang dibaca dan tab rekap dilewati supaya tidak dobel. Kalau tidak ada, semua
  tab dibaca.

Akses sheet tanpa membuatnya publik: buat service account di Google Cloud
(aktifkan Google Drive API), share tiap sheet ke email service account sebagai
Viewer, simpan kunci JSON-nya di server (chmod 600, milik `waagent`), lalu isi
`[kb] service_account_file`. Tanpa service account, sheet harus bisa dibuka
lewat link. Pilihan ketiga: unduh .xlsx manual lalu
`wa-agent kb-impor <link/ID> file.xlsx`, dan set `refresh_hours = 0`.

Sheet diunduh ulang tiap `refresh_hours` oleh collector, atau langsung dengan
`wa-agent kb-sync`.

## Sumber 2: tanya-jawab dari grup WA

Grup di `[kb] qa_groups` (harus juga ada di `collector.groups`) menjadi sumber
tambahan, tanpa AI:

- **Balas (reply).** Pesan yang dikutip menjadi pertanyaan, balasannya menjadi
  jawaban.
- **Tanpa Balas.** Jawaban dipasangkan dengan pertanyaan terbaru dari orang lain
  dalam 30 menit sebelumnya, dengan kategori "Diskusi grup (belum pasti)".
  Pasangan ini bisa dicari lewat MCP, tapi **tidak dipakai bot** karena sering
  cuma obrolan. Diganti otomatis kalau belakangan ada yang menjawab lewat Balas.
  Kalau tetap mau dipakai saat tidak ada hasil lain: `pakai_tebakan = true`.
- Gelembung beruntun dari orang yang sama (jeda paling lama 5 menit) digabung.
- Yang dibuang: basa-basi, jawaban terlalu pendek atau berupa pertanyaan balik,
  pertanyaan yang diteruskan, tag permintaan seperti "@akun bantu jawab dong",
  balasan ke pesan akun ini, dan semua jawaban bot. Nama, nomor, email, dan
  @mention dihapus.
- Bot tidak mengutip percakapan yang sedang berjalan: pasangan dari grup yang
  sama dalam 60 menit terakhir, dan pasangan untuk pesan yang di-reply oleh tag.

Aturan di atas dicek lagi setiap kali bot mencari jawaban, jadi pasangan lama yang
terlanjur tersimpan ikut tersaring tanpa perlu dihapus.

Pasangan disimpan di `kb_piket` (`sheet_id = 'wa-qa'`), jadi tidak ikut
terhapus retensi pesan.

Tag tanpa isi ("@akun bantu jawab dong"): kalau tag itu me-reply sebuah pesan,
pertanyaannya diambil dari pesan tersebut. Kalau tidak, bot mencari mundur 60
menit pesan dari orang lain yang mirip pertanyaan. Kalau tidak ada yang jelas,
bot minta ditag ulang sambil memakai Balas.

## Mode jawaban

- `mode = "template"` (default, gratis): membalas dengan kasus yang lolos cek
  relevansi apa adanya.
- `mode = "claude"`: kasus dirangkum dengan Claude API. Butuh
  `ANTHROPIC_API_KEY`:

  ```bash
  echo 'ANTHROPIC_API_KEY=sk-ant-...' | sudo tee /etc/wa-agent/secrets.env >/dev/null
  sudo chmod 600 /etc/wa-agent/secrets.env
  ```

## Pencarian

Default-nya SQLite FTS5 (BM25) di `wa.db`, tanpa model apa pun.

Pencarian berdasarkan makna bersifat opsional. Isi `[kb] embedding_dir` dengan
folder berisi `tokenizer.json`, `emb_int8.npy`, dan `emb_scale.npy` dari model
embedding statis `hotchpotch/bekko-static-embedding-v1` (INT8, 256 dimensi,
sekitar 55 MB). Butuh extra `embed`. Tabelnya diekspor sekali dari ONNX supaya
server cukup memakai numpy + tokenizers, dan dibuka dengan mmap (tambahan RAM
sekitar 65 MB). Jalankan di laptop:

```bash
pip install onnx huggingface_hub numpy
python - <<'PY'
import numpy as np, onnx, shutil
from onnx import numpy_helper
from huggingface_hub import hf_hub_download
repo = "hotchpotch/bekko-static-embedding-v1"
m = onnx.load(hf_hub_download(repo, "onnx/model_int8_dim256.onnx"))
d = {i.name: numpy_helper.to_array(i) for i in m.graph.initializer}
np.save("emb_int8.npy", d["embedding_int8"])
np.save("emb_scale.npy", d["row_scales"].astype(np.float32).ravel())
shutil.copy(hf_hub_download(repo, "tokenizer.json"), "tokenizer.json")
PY
```

Hasil BM25 dan embedding digabung dengan reciprocal rank fusion. Kasus yang
dipertimbangkan hanya yang cocok minimal 2 kata atau kemiripan maknanya
`>= min_cos`.

## Cek relevansi

Semua tanpa API key:

- **Saringan kata.** Kalau pertanyaannya soal mengubah, membatalkan, atau salah
  input, kasusnya juga harus soal itu dan menyebut objek yang sama.
- **Saringan gejala.** Kalau pertanyaan menyebut gejala (muncul, error, gagal,
  hilang, dobel, lunas, lambat, nyangkut), kasusnya harus menyebut gejala yang
  sama.
- **Ambang embedding** (hanya kalau `embedding_dir` diisi):
  - `min_cos`: makna saja sudah cukup untuk jadi kandidat.
  - `wajib_cos` (0 = mati): kasus dengan skor di bawahnya selalu dibuang walau
    berbagi kata.
  - `kuat_cos`: batas untuk kalimat pembuka yang yakin.
- **Rerank opsional.** `rerank = "claude"` membuat Claude ikut menilai kandidat
  (butuh API key). Kalau penilaiannya gagal, saringan di atas tetap dipakai.
- **Tidak ada yang cocok.** `no_match = "diam"` (default) tidak membalas dan
  mencatat status `tidak_cocok` di tabel `autoreply`. `no_match = "balas"`
  membalas "belum menemukan kasus serupa".

Kalimat pembuka hanya yakin kalau semua kasusnya cocok kuat. Selain itu bot
menulis bahwa kasusnya mungkin mirip dan minta dicek lagi.

### Kalibrasi ambang

Nilai default di `config.example.toml` hasil kalibrasi pada satu kumpulan data
nyata, jadi belum tentu pas untuk datamu. Cara mengatur ulang:

1. Kumpulkan beberapa puluh pertanyaan nyata, plus obrolan yang seharusnya tidak
   dijawab.
2. Jalankan `wa-agent kb-cari "pertanyaan"` untuk melihat skor cos tiap kasus.
3. Set `wajib_cos` sedikit di atas skor kasus yang nyasar dan di bawah skor
   kasus yang benar. Kalau bot terlalu sering diam, turunkan.

## Menyesuaikan ke domainmu

Beberapa bagian masih berisi kata dari domain asal proyek ini. Ganti sesuai
datamu:

- `wa_agent/autoreply.py`:
  - `_ENTITAS` dan `_ENTITAS_SINONIM`: kata objek untuk saringan kata (nama
    dokumen atau layanan yang sering ditanyakan).
  - `_GEJALA`: kata gejala.
  - `SYSTEM` dan `NILAI_SYSTEM`: prompt untuk mode `claude` dan rerank.
  - `TIDAK_ADA`, `ASK_REPLY`, dan teks pembuka lain: kalimat balasan bot.
- `wa_agent/kamus.py`: kamus singkatan dan salah ketik untuk merapikan balasan.
- `wa_agent/kb.py`: `COLUMNS`, kalau judul kolom spreadsheet-mu berbeda.

## Uji tanpa mengirim

```bash
wa-agent kb-sync
wa-agent kb-cari "contoh kendala"
wa-agent jawab "@akunmu contoh pertanyaan"
```

Batasnya: `max_per_day` jawaban per hari (terpisah dari jatah kirim manual), tag
yang lebih tua dari `max_age_minutes` tidak dijawab, dan collector hanya aktif
di `active_hours`.
