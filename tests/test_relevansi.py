"""Autoreply hanya menjawab dengan kasus yang benar-benar cocok dengan maksud pertanyaan.

Data uji diambil dari catatan piket nyata (13 Des: pertanyaan salah tunjuk pandu
di grup Q&A dijawab dengan kasus pandu yang tidak nyambung). Tanpa WhatsApp dan
tanpa API: pencarian BM25 saja, penilaian Claude di-mock.
"""
import unittest
from unittest import mock

from wa_agent import autoreply, db, kb, qa

from .test_collector import make_cfg

KASUS = [
    # (tanggal, permasalahan, tindak_lanjut) -- pengecoh soal pandu
    ("2026-09-16", "PKK menunjuk pandu pengajuan sudah spog tanpa diajukan SPK Pandu oleh BUP",
     "penguna jasa mengajukan SPOG tanpa pandu yang seharusnya mengunaka pandu"),
    ("2026-11-07", "penunjuk pandu dan spk pandu diajukan hanya keberangkatan / tidak",
     "dapat disesuaikan oleh kegiatan lapangan"),
    ("2026-12-04", "spk pandu tidak bisa dibuat", "keberangkatan belum menunjuk pandu"),
    ("2026-11-03", "kenapa harus tetap isi data pandu padahal tidak wajib pandu",
     "diarahkan untuk isi tanggal datang dan keberangkatannya saja"),
    ("2026-10-26", "ingin clearance out tanpa pandu tapi wilayah wajib pandu",
     "dikonfirmasikan untuk mengikuti kebijakan ksop setempat"),
    ("2026-05-30", "kendala spog harus mengajukan pandu",
     "koordinasikan dengan petugas terkait wilayah wajib pandu"),
    # yang relevan: membatalkan/mengubah
    ("2026-03-06", "cara membatalkan spk pandu", "spk pandu bisa dikoordinasikan degan BUP"),
    ("2026-11-30", "cara membatalkan pkk", "batalkan melalui akuan terakhir"),
    ("2026-09-01", "ingin membatalkan PKK yang sudah sampai SPOG",
     "dilakukan pengarahan untuk mengajukan pembatalan dari proses paling akhir"),
    ("2026-07-05", "menginput nota pandu ada kesalahan input untuk lokasi awal",
     "koordinasikan dengan bsimsnya pak minta bantu untuk batalkan PPK"),
    ("2026-03-22", "salah pilih nama kapal saat pengajuan PKK", "batalkan dan ajukan ulang"),
    # kasus lain yang dulu sudah dijawab benar
    ("2026-01-10", "double billing", "bayarkan salah satu saja"),
    ("2026-04-03", "double billing dengan nominal yang sama", "bayarkan salah satu"),
    ("2026-01-09", "billing belum muncul", "resend billing"),
    ("2026-01-11", "billing belum muncul", "resend billing"),
    ("2026-07-19", "Billing tidak muncul", "Dilakukan resend"),
    ("2026-12-08", "pada pengajuan SPOG terlampir manifest lama, jika ingin merubah manifest tsb "
                   "pada pengajuan SPOG ada dimananya yaa?", "dikoordinasikan dengan tim"),
    ("2026-11-24", "error saat pengajuan spog",
     "ajuan sudah memiliki spog, jika terapap pindah harus mengajukan kapal pindah terlebih dahulu"),
]

PANDU = ("Guys, kalau ada case dimana dia salah menunjuk pandu dan ingin mengubahnya pandu "
         "tersebut, berarti dia harus membatalkan proses layanannya sampai PKK? atau bagaimana "
         "baiknya?\nFyi ini prosesnya udh sampai disetujui PPK")
MANIFEST = ("Mau bertanya pada pengajuan SPOG terlampirkan manifest lama pada saat kedatangan kapal "
            "tersebut, jika ingin merubah manifest tersebut pada pengajuan perpanjangan spog "
            "upload manifestnya dimana ya")


def isi(conn):
    kb.init(conn)
    for tgl, p, t in KASUS:
        rid = conn.execute(
            "INSERT INTO kb_piket(sheet_id, tab, tanggal, kategori, permasalahan, tindak_lanjut) "
            "VALUES ('uji', ?, ?, 'KONSULTASI', ?, ?)", (tgl, tgl, p, t)).lastrowid
        conn.execute("INSERT INTO kb_piket_fts(rowid, permasalahan, tindak_lanjut, kategori) "
                     "VALUES (?, ?, ?, 'KONSULTASI')", (rid, p, t))
    conn.commit()


def cfg(rerank="mati"):
    c = make_cfg()
    c.autoreply_mode = "template"
    c.autoreply_top_k = 12
    c.autoreply_rerank = rerank
    return c


class TestAksi(unittest.TestCase):
    def test_kata_koreksi(self):
        for t in ["mau mengubah pandu", "merubah manifest", "pembatalan PPK", "batalin pkk",
                  "salah input", "kesalahan input", "ganti agen", "dihapus", "minta revisi"]:
            self.assertTrue(autoreply._aksi(t), t)
        for t in ["masalah billing", "PKK menunjuk pandu", "billing belum muncul", "double billing"]:
            self.assertFalse(autoreply._aksi(t), t)


class TestPandu(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        isi(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_kasus_pandu_tidak_nyambung_tidak_dipakai(self):
        txt = autoreply.answer(cfg(), self.conn, PANDU)
        self.assertIsNotNone(txt)
        self.assertNotIn("16/09", txt)  # PKK menunjuk pandu tanpa SPK
        self.assertNotIn("07/11", txt)  # pandu hanya keberangkatan
        self.assertRegex(txt, r"membatalkan|batalkan|pembatalan")
        # Tanpa penilai AI kecocokannya belum kuat: kalimatnya tidak boleh yakin.
        self.assertTrue(txt.startswith("Ada kasus yang mungkin mirip"), txt)
        self.assertNotIn("sudah beberapa kali", txt)
        # Jawaban bot tetap dikenali supaya tidak masuk basis pengetahuan.
        self.assertTrue(qa._BOT_RE.match(qa._key(txt)))

    def test_penilai_claude_menentukan(self):
        def nilai(c, q, rows):
            ps = [r["permasalahan"] for r in rows]
            # kandidat ke penilai: semua yang lolos saringan dasar, termasuk pengecoh
            self.assertTrue(any("menunjuk pandu pengajuan" in p for p in ps))
            return [ps.index("cara membatalkan pkk")]
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "x"}), \
                mock.patch.object(autoreply, "nilai_claude", side_effect=nilai):
            txt = autoreply.answer(cfg("auto"), self.conn, PANDU)
        self.assertEqual(txt, "Kasus seperti ini pernah masuk di catatan piket. Tanggal 30/11 ada "
                              "cara membatalkan pkk, dan solusinya batalkan melalui akuan terakhir.")

    def test_penilai_claude_tidak_ada_yang_cocok(self):
        with mock.patch.object(autoreply, "nilai_claude", return_value=[]):
            self.assertIsNone(autoreply.answer(cfg("claude"), self.conn, PANDU))

    def test_penilai_gagal_pakai_saringan(self):
        with mock.patch.object(autoreply, "nilai_claude", side_effect=RuntimeError("timeout")):
            txt = autoreply.answer(cfg("claude"), self.conn, PANDU)
        self.assertNotIn("16/09", txt)

    def test_tidak_ada_kasus_koreksi_jadi_diam(self):
        # Hanya pengecoh yang ada: lebih baik tidak menjawab.
        self.conn.execute("DELETE FROM kb_piket WHERE permasalahan LIKE '%batal%' "
                          "OR permasalahan LIKE '%salah%'")
        self.conn.execute("DELETE FROM kb_piket_fts WHERE rowid NOT IN (SELECT id FROM kb_piket)")
        self.assertIsNone(autoreply.answer(cfg(), self.conn, PANDU))


class TestYangDuluBenar(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        isi(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_billing_belum_muncul(self):
        txt = autoreply.answer(cfg(), self.conn, "billing belum muncul")
        self.assertTrue(txt.startswith("Kasus seperti ini sudah beberapa kali masuk"), txt)
        self.assertIn("resend", txt)

    def test_tagihan_dobel(self):
        txt = autoreply.answer(cfg(), self.conn, "tagihan dobel gimana?")
        self.assertTrue(txt.startswith("Kasus seperti ini"), txt)
        self.assertIn("double billing", txt)
        self.assertIn("salah satu", txt)

    def test_manifest_spog(self):
        txt = autoreply.answer(cfg(), self.conn, MANIFEST)
        self.assertIn("manifest", txt)
        self.assertNotIn("24/11", txt)  # error saat pengajuan spog: tidak nyambung


if __name__ == "__main__":
    unittest.main()


def baris(p, t, cocok, kata, cos, tgl="2026-01-01"):
    return {"id": abs(hash(p)) % 10**6, "sheet_id": "uji", "tanggal": tgl, "kategori": "KONSULTASI",
            "permasalahan": p, "tindak_lanjut": t, "cocok": cocok, "kata": kata, "cos": cos,
            "jumlah": 1}


class TestEmbedding(unittest.TestCase):
    """Ambang embedding dari config, tanpa API key (skor cos dibuat-buat)."""

    def setUp(self):
        self.conn = db.connect(":memory:")
        kb.init(self.conn)

    def tearDown(self):
        self.conn.close()

    def jawab(self, c, q, rows, emb=True):
        with mock.patch("wa_agent.embed.get", return_value=object() if emb else None), \
                mock.patch.object(autoreply.kb, "search", return_value=rows):
            return autoreply.answer(c, self.conn, q)

    def test_pandu_pengecoh_mirip_makna_tetap_dibuang(self):
        # Embedding statis menganggap kasus pandu lain sangat mirip; saringan kata
        # soal ubah/batal tetap membuangnya.
        rows = [baris("PKK menunjuk pandu pengajuan sudah spog tanpa diajukan SPK Pandu oleh BUP",
                      "penguna jasa mengajukan SPOG tanpa pandu", 3, 20, 0.82, "2026-09-16"),
                baris("cara membatalkan pkk", "batalkan melalui akuan terakhir", 2, 20, 0.61,
                      "2026-11-30")]
        txt = self.jawab(cfg(), PANDU, rows)
        self.assertNotIn("16/09", txt)
        self.assertIn("30/11", txt)

    def test_wajib_cos_membuang_yang_maknanya_jauh(self):
        rows = [baris("billing sudah bayar tapi belum lunas", "cek lunas ke inaportnet", 2, 3, 0.31),
                baris("billing belum muncul", "resend billing", 3, 3, 0.9, "2026-01-09")]
        # Pertanyaan tanpa gejala, supaya yang diuji ambang cos saja.
        Q = "billing belum beres"
        c = cfg()
        c.autoreply_wajib_cos = 0.0
        self.assertIn("lunas", self.jawab(c, Q, rows))
        c.autoreply_wajib_cos = 0.5
        txt = self.jawab(c, Q, rows)
        self.assertNotIn("lunas", txt)
        self.assertIn("resend", txt)
        c.autoreply_wajib_cos = 0.95
        self.assertIsNone(self.jawab(c, Q, rows))

    def test_wajib_cos_diabaikan_tanpa_embedding(self):
        rows = [baris("billing belum muncul", "resend billing", 3, 3, 0.0)]
        c = cfg()
        c.autoreply_wajib_cos = 0.5
        self.assertIn("resend", self.jawab(c, "billing belum muncul", rows, emb=False))

    def test_min_cos(self):
        rows = [baris("tagihan ganda", "bayarkan salah satu", 0, 2, 0.6)]
        c = cfg()
        self.assertIn("salah satu", self.jawab(c, "dobel bayar", rows))
        c.autoreply_min_cos = 0.7
        self.assertIsNone(self.jawab(c, "dobel bayar", rows))

    def test_default_terkalibrasi(self):
        # Dikalibrasi pada data piket asli (embedding statis): obrolan dan kasus
        # nyasar berbagi kata tapi skor cos-nya < 0.6; jawaban benar umumnya >= 0.6.
        c = cfg()
        self.assertEqual(c.autoreply_wajib_cos, 0.6)
        self.assertEqual(c.autoreply_kuat_cos, 0.7)
        self.assertEqual(autoreply.KUAT_COS, 0.7)

    def test_default_wajib_cos_membuang_kasus_nyasar(self):
        # Berbagi 2 kata (lolos saringan kata) tapi maknanya jauh: diam.
        rows = [baris("kendala akses inaportnet", "dapat dicoba kembali", 2, 2, 0.58)]
        self.assertIsNone(self.jawab(cfg(), "akses portos kendala", rows))
        rows = [baris("billing tidak muncul", "dilakukan resend", 2, 2, 0.85, "2026-08-11")]
        self.assertIn("resend", self.jawab(cfg(), "billing belum muncul", rows))

    def test_default_kuat_cos_pembuka_ragu_di_bawah_070(self):
        # cos 0.65 (dulu dianggap yakin) sekarang "mungkin mirip".
        rows = [baris("tagihan ganda", "bayarkan salah satu", 0, 2, 0.65)]
        self.assertTrue(self.jawab(cfg(), "dobel bayar", rows).startswith("Ada kasus yang mungkin"))
        rows = [baris("tagihan ganda", "bayarkan salah satu", 0, 2, 0.72)]
        self.assertTrue(self.jawab(cfg(), "dobel bayar", rows).startswith("Kasus seperti ini"))

    def test_kuat_cos_mengatur_pembuka(self):
        rows = [baris("tagihan ganda", "bayarkan salah satu", 0, 2, 0.6)]
        c = cfg()
        self.assertTrue(self.jawab(c, "dobel bayar", rows).startswith("Ada kasus yang mungkin"))
        c.autoreply_kuat_cos = 0.55
        self.assertTrue(self.jawab(c, "dobel bayar", rows).startswith("Kasus seperti ini"))


class TestCelah(unittest.TestCase):
    """Celah yang ditemukan saat review: 'salah satu', gejala beda, objek beda."""

    def setUp(self):
        self.conn = db.connect(":memory:")
        isi(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_salah_bukan_niat_mengubah(self):
        for t in ["bayar salah satu boleh?", "nominal billing salah", "nominal billing salah ya",
                  "salah sistem kah"]:
            self.assertFalse(autoreply._aksi(t), t)
        for t in ["salah input", "salah menunjuk pandu", "kesalahan input lokasi"]:
            self.assertTrue(autoreply._aksi(t), t)

    def test_double_billing_salah_satu_tetap_dijawab(self):
        txt = autoreply.answer(cfg(), self.conn, "double billing, bayar salah satu boleh?")
        self.assertIsNotNone(txt)
        self.assertIn("double billing", txt)

    def test_gejala_beda_tidak_dipakai(self):
        # Kasus pandu yang ada tidak menyebut "muncul": lebih baik diam.
        self.assertIsNone(autoreply.answer(cfg(), self.conn, "pandu tidak muncul di SPOG"))

    def test_gejala_sama_tetap_dijawab(self):
        self.assertIn("resend", autoreply.answer(cfg(), self.conn, "billing tidak muncul"))
        self.assertIn("24/11", autoreply.answer(cfg(), self.conn, "spog error terus"))

    def test_objek_ubah_harus_sama(self):
        # Kasus "kesalahan input nota pandu" hanya berbagi kata "input"/"lokasi".
        self.assertIsNone(autoreply.answer(cfg(), self.conn, "salah input lokasi billing"))

    def test_objek_sama_tetap_dijawab(self):
        txt = autoreply.answer(cfg(), self.conn, "mau ganti nama kapal di pkk")
        self.assertIn("22/03", txt)
