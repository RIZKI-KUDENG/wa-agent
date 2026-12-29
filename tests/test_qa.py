"""Tanya-jawab dari grup: reply, tebakan, gelembung beruntun, tag tanpa isi."""
import unittest
from datetime import datetime, timedelta
from unittest import mock

from wa_agent import autoreply, db, kb, outbox, qa

from .test_collector import make_cfg

NOW = datetime(2026, 12, 11, 15, 0, 0)
CHAT, CID = "Q&A INAPORTNET", "q&a inaportnet@grup"


class Base(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        self.n = 0

    def msg(self, sender, text, minute, from_me=False):
        self.n += 1
        mid = f"M{self.n}"
        self.conn.execute(
            "INSERT INTO messages(msg_id, chat_id, chat_name, sender_name, from_me, sent_at, "
            "text, text_hash, captured_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (mid, CID, CHAT, sender, int(from_me), f"2026-12-11T14:{minute:02d}:00", text,
             mid, "2026-12-11T15:00:00"))
        self.conn.commit()
        return mid

    def kw(self, mid, sender, from_me=False):
        sent = self.conn.execute("SELECT sent_at FROM messages WHERE msg_id=?", (mid,)).fetchone()[0]
        return dict(msg_id=mid, chat_name=CHAT, sender_name=sender, from_me=from_me,
                    sent_at=sent, now=NOW)

    def reply(self, sender, text, minute, quoted, from_me=False, author=None):
        mid = self.msg(sender, text, minute, from_me)
        return qa.add(self.conn, chat_id=CID, quoted_text=quoted, quoted_author=author,
                      answer_text=text, **self.kw(mid, sender, from_me))

    def plain(self, sender, text, minute, from_me=False):
        mid = self.msg(sender, text, minute, from_me)
        k = self.kw(mid, sender, from_me)
        res = qa.extend(self.conn, **k)
        return res if res is not None else qa.guess(self.conn, chat_id=CID, **k)

    def kb_rows(self):
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM kb_piket WHERE sheet_id = ? ORDER BY id", (qa.SHEET_ID,))]


class TestScrub(unittest.TestCase):
    def test_nama_nomor_dihapus(self):
        t = qa.scrub("@Rizki Arya Selamat malam\nSPOG error hubungi +62 878-8088-7757 atau a@b.co")
        self.assertNotIn("Rizki", t)
        self.assertNotIn("878", t)
        self.assertNotIn("a@b.co", t)
        self.assertIn("SPOG error", t)


class TestReply(Base):
    def test_reply_jadi_pasangan(self):
        q = "Mau tanya, pengajuan SPOG masih pakai manifest lama gimana gantinya?"
        self.msg("Andi", q, 1)
        self.assertEqual(self.reply("Budi", "Upload ulang manifest di menu dokumen PKK lalu ajukan lagi",
                                    3, q[:40]), "disimpan")
        r = self.kb_rows()[0]
        self.assertEqual(r["permasalahan"], q)  # kutipan terpotong -> teks lengkap
        self.assertEqual(r["kategori"], qa.KATEGORI)
        self.assertTrue(self.conn.execute(
            "SELECT 1 FROM kb_piket_fts WHERE kb_piket_fts MATCH 'manifest'").fetchone())

    def test_basa_basi_dan_tag_dibuang(self):
        q = "Mau tanya, pengajuan SPOG masih pakai manifest lama gimana?"
        self.msg("Andi", q, 1)
        self.assertEqual(self.reply("Budi", "ok makasih pak", 2, q), "jawaban_pendek")
        self.assertEqual(self.reply("Rizki Arya", "@kudeng bantu jawab dong", 3, q),
                         "jawaban_pendek")
        self.assertEqual(self.reply("Budi", "maksudnya manifest yang mana ya pak?", 4, q),
                         "jawaban_bertanya")
        self.assertEqual(self.kb_rows(), [])

    def test_jawaban_bot_dibuang(self):
        q = "Mau tanya, pengajuan SPOG masih pakai manifest lama gimana?"
        bot = "Kasus seperti ini pernah masuk di catatan piket. Tanggal 08/12 ada SPOG manifest lama."
        outbox.enqueue_auto(self.conn, CHAT, bot, NOW)
        self.msg("Andi", q, 1)
        self.assertEqual(self.plain("kudeng", bot, 2, from_me=True), "jawaban_bot")
        # Reply ke jawaban bot juga tidak dipakai.
        self.assertEqual(self.reply("Andi", "sudah dicoba tapi tetap error di menu upload", 3,
                                    bot[:50]), "jawaban_bot")

    def test_jawaban_bot_dari_mesin_lain_dibuang(self):
        self.msg("Andi", "Mau tanya, pengajuan SPOG masih pakai manifest lama gimana?", 1)
        bot = ("Kasus seperti ini sudah beberapa kali masuk di catatan piket. Tanggal 08/12 "
               "ada manifest lama, dan solusinya upload ulang.")
        self.assertEqual(self.plain("kudeng", bot, 2, from_me=True), "jawaban_bot")

    def test_gelembung_beruntun_digabung(self):
        q = "Mau tanya, pengajuan SPOG masih pakai manifest lama gimana?"
        self.msg("Andi", q, 1)
        self.assertEqual(self.reply("Budi", "Pak,", 2, q), "jawaban_pendek")
        self.assertEqual(self.plain("Budi", "upload ulang manifest di menu dokumen", 3), "lanjutan")
        self.assertEqual(self.plain("Budi", "lalu klik ajukan perpanjangan SPOG", 4), "lanjutan")
        rows = self.kb_rows()
        self.assertEqual(len(rows), 1)
        self.assertIn("upload ulang manifest", rows[0]["tindak_lanjut"])
        self.assertIn("ajukan perpanjangan", rows[0]["tindak_lanjut"])
        self.assertTrue(self.conn.execute(
            "SELECT 1 FROM kb_piket_fts WHERE kb_piket_fts MATCH 'perpanjangan'").fetchone())


class TestTebakan(Base):
    def test_tanpa_reply_dipasangkan_belum_pasti(self):
        self.msg("Andi", "Pak, kenapa billing PNBP muncul double?", 1)
        self.msg("Andi", "nomor PKK sama", 2)
        self.assertEqual(self.plain("Budi", "Hapus billing yang belum dibayar lewat menu billing",
                                    10), "disimpan")
        r = self.kb_rows()[0]
        self.assertEqual(r["kategori"], qa.KATEGORI_TEBAKAN)
        self.assertIn("double", r["permasalahan"])
        self.assertIn("nomor PKK sama", r["permasalahan"])  # pertanyaan beruntun digabung

    def test_di_luar_30_menit_tidak_dipasangkan(self):
        self.msg("Andi", "Pak, kenapa billing PNBP muncul double?", 1)
        self.assertEqual(self.plain("Budi", "Hapus billing yang belum dibayar lewat menu billing",
                                    45), "tanpa_pertanyaan")

    def test_reply_menggantikan_tebakan(self):
        q = "Pak, kenapa billing PNBP muncul double?"
        self.msg("Andi", q, 1)
        self.plain("Budi", "Coba logout lalu login ulang aplikasi billing", 2)
        self.assertEqual(self.reply("Citra", "Hapus billing yang belum dibayar lewat menu billing",
                                    5, q), "disimpan")
        rows = self.kb_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kategori"], qa.KATEGORI)


DWT = "ini kok dwt udah diisi 11000 pas di save isinya 0"
DWT_AGEN = ("Selamat malam pak izin, saya agen PT Contoh, ada kendala mau ajukan kedatangan kapal "
            "KM CONTOH 1, saat mau isi dwt, waktu diedit dia tetap diangka 0, itu kenapa ya pak")
BOT = ("Kasus seperti ini pernah masuk di diskusi grup. Tanggal 11/12 pernah ditanyakan di grup "
       "soal dwt, dan jawabannya: klik edit.")


class TestKasusDwt(Base):
    """29 Des: bot mengutip candaan sebagai jawaban, dari pertanyaan yang baru saja
    masuk. Nama orang, kapal, dan perusahaan disamarkan."""

    def setUp(self):
        super().setUp()
        self.c = make_cfg()
        self.c.autoreply_mention = ["@Akun Bot"]
        self.c.autoreply_top_k = 12
        self.c.autoreply_rerank = "mati"
        self.c.send_max_chars = 2000

    def simpan(self, q, a, jenis="tebakan", q_msg_id=None, menit_lalu=0, tanggal="2026-12-11"):
        """Pasangan yang sudah tersimpan oleh versi lama (melewati saringan sekarang)."""
        with self.conn:
            kb_id = qa._put_kb(self.conn, None, jenis=jenis, chat_name=CHAT, tanggal=tanggal,
                               question=q, answer=a)
            qa._record(self.conn, f"A{kb_id}", head_id=f"A{kb_id}", q_msg_id=q_msg_id, q_text=q,
                       jenis=jenis, kb_id=kb_id, chat_name=CHAT,
                       now=NOW - timedelta(minutes=menit_lalu), status="disimpan")
        return kb_id

    def tag(self, quoted=None):
        """Jalankan handle() untuk tag "bantu jawab"; kembalikan (status, teks outbox)."""
        mid = self.msg("Rizki Arya", "@Akun Bot bantu jawab", 40)
        trig = autoreply.Trigger(mid, CHAT, "@Akun Bot bantu jawab", quoted)
        with mock.patch.object(db, "connect", return_value=_TanpaTutup(self.conn)):
            st = autoreply.handle(self.c, trig, NOW)
        row = self.conn.execute("SELECT text FROM outbox ORDER BY id DESC LIMIT 1").fetchone()
        return st, row[0] if row else None

    def test_putar_ulang_percakapan(self):
        self.msg("Citra", DWT, 30)
        self.msg("Citra", "udah ku bantu isiin juga sama aj", 31)
        self.assertEqual(self.plain("Andi", DWT_AGEN, 31), "jawaban_bertanya")
        self.plain("Andi", "@Akun Bot kureng, udah gw kasih full catetan setahun padahal", 32)
        self.assertEqual(self.tag(DWT), ("tidak_cocok", None))

    def test_entri_lama_di_db_tidak_dipakai(self):
        self.msg("Citra", DWT, 30)
        # Tersimpan oleh versi lama berhari-hari sebelumnya, bukan baru saja.
        self.simpan(DWT, "kureng, udah gw kasih full catetan setahun padahal", menit_lalu=9999)
        self.simpan(DWT, DWT_AGEN, jenis="balas", menit_lalu=9999)
        self.simpan("Yang mirip cuma DWT kosong, coba edit dan save sekali lagi",
                    "wkwk belum ada kan gw bilang", jenis="balas", menit_lalu=9999)
        self.assertEqual(self.tag(DWT), ("tidak_cocok", None))

    def test_catatan_piket_tetap_dijawab(self):
        self.msg("Citra", DWT, 30)
        self.simpan(DWT, "kureng, udah gw kasih full catetan setahun padahal")
        p, t = "dwt sudah diisi pas di save jadi kosong", "refresh ajuan lalu edit dan simpan ulang"
        i = self.conn.execute(
            "INSERT INTO kb_piket(sheet_id, tab, tanggal, kategori, permasalahan, tindak_lanjut) "
            "VALUES ('piket', 'x', '2026-06-26', 'KONSULTASI', ?, ?)", (p, t)).lastrowid
        self.conn.execute("INSERT INTO kb_piket_fts(rowid, permasalahan, tindak_lanjut, kategori) "
                          "VALUES (?, ?, ?, 'KONSULTASI')", (i, p, t))
        self.conn.commit()
        st, txt = self.tag(DWT)
        self.assertEqual(st, "dijawab")
        self.assertIn("refresh ajuan", txt)
        self.assertNotIn("kureng", txt)

    def test_percakapan_berjalan_tidak_dikutip(self):
        q = self.msg("Citra", DWT, 30)
        jawab = "Klik edit di data kapal lalu simpan ulang dwt"
        # Dibalas orang di percakapan yang sama: jangan dikutip balik.
        baru = self.simpan(DWT, jawab, jenis="balas", menit_lalu=5)
        self.assertEqual(self.tag(DWT), ("tidak_cocok", None))
        # Tag baru datang berjam-jam kemudian, tapi me-reply pertanyaan yang sama.
        self.conn.execute("UPDATE kb_qa SET created_at = '2026-12-11T05:00:00', q_msg_id = ? "
                          "WHERE kb_id = ?", (q, baru))
        self.assertEqual(self.tag(DWT), ("tidak_cocok", None))

    def test_kasus_grup_lama_lewat_balas_tetap_dipakai(self):
        self.msg("Citra", DWT, 30)
        self.simpan("kenapa dwt udah diisi tapi pas di save jadi 0 lagi ya?",
                    "Klik edit di data kapal lalu simpan ulang dwt", jenis="balas",
                    menit_lalu=9999, tanggal="2026-12-01")
        st, txt = self.tag(DWT)
        self.assertEqual(st, "dijawab")
        self.assertIn("simpan ulang dwt", txt)

    def test_tebakan_bisa_dinyalakan(self):
        self.msg("Citra", DWT, 30)
        self.simpan("kenapa dwt udah diisi tapi pas di save jadi 0 lagi ya?",
                    "Klik edit di data kapal lalu simpan ulang dwt", menit_lalu=9999)
        self.assertEqual(self.tag(DWT)[0], "tidak_cocok")
        self.c.autoreply_pakai_tebakan = True
        self.assertIn("belum pasti", self.tag(DWT)[1])

    def test_pesan_keluar_bukan_pertanyaan(self):
        self.msg("Citra", DWT, 30)
        manual = "Yang mirip cuma DWT kosong. Kalau masih error, coba edit dan save sekali lagi"
        self.msg("Akun Bot", manual, 35, from_me=True)
        self.assertEqual(self.plain("Andi", "nah kan belum ada wk catatannya", 36),
                         "tanpa_pertanyaan")
        self.assertEqual(self.reply("Andi", "nah kan belum ada wk catatannya", 37, manual[:40]),
                         "pesan_keluar")
        # Pesan aslinya sudah kena retensi: dikenali dari penulis kutipan.
        self.assertEqual(self.reply("Andi", "nah kan belum ada wk catatannya", 38,
                                    "Coba refresh ajuannya kalau masih gagal", author="Anda"),
                         "pesan_keluar")
        self.assertEqual(self.kb_rows(), [])

    def test_jawaban_lewat_balas_layak(self):
        def baris(q, a, jenis=qa.KATEGORI):
            return {"sheet_id": qa.SHEET_ID, "kategori": jenis, "permasalahan": q, "tindak_lanjut": a}
        self.assertTrue(qa.layak_dikutip(baris(
            "Klo begini apakah dia bayar rambu lagi?", "Tinggal bayar ini. Udah diterbitin va nya")))
        for q, a in [("bang jangan bandel", "Dikit doang kok, tuh yang nakal"),
                     ("kenapa salah tunjuk pandu ya?", "Kasih nomornya dulu"),
                     ("ini memang lagi down ya?", "nah yang ini gmna\nbalesnya apa tapi"),
                     (BOT, "nah kan belum ada wk catatannya")]:
            self.assertFalse(qa.layak_dikutip(baris(q, a)), q)


class _TanpaTutup:
    """Koneksi yang mengabaikan close(), supaya handle() memakai DB uji yang sama."""

    def __init__(self, conn):
        self._c = conn

    def __getattr__(self, name):
        return getattr(self._c, name)

    def close(self):
        pass


class TestTemplate(unittest.TestCase):
    def test_tebakan_hanya_kalau_tidak_ada_yang_yakin(self):
        piket = {"sheet_id": "x", "tanggal": "2026-12-08", "kategori": "SPOG",
                 "permasalahan": "manifest lama di SPOG", "tindak_lanjut": "upload ulang manifest",
                 "cocok": 2, "kata": 2, "cos": 0.7, "jumlah": 1}
        tebak = {"sheet_id": qa.SHEET_ID, "tanggal": "2026-12-11", "kategori": qa.KATEGORI_TEBAKAN,
                 "permasalahan": "manifest SPOG lama", "tindak_lanjut": "hubungi admin pelabuhan",
                 "cocok": 2, "kata": 2, "cos": 0.8, "jumlah": 1}
        t = autoreply.template_reply([tebak, piket])
        self.assertNotIn("hubungi admin", t)
        t = autoreply.template_reply([tebak])
        self.assertIn("belum pasti", t)
        self.assertIn("diskusi grup", t)


class TestTagTanpaIsi(Base):
    def cfg(self):
        from wa_agent import config
        c = config.Config.__new__(config.Config)
        c.__dict__.update(autoreply_mention=["@kudeng"])
        return c

    def test_pakai_reply(self):
        q = "Mau tanya, pengajuan SPOG masih pakai manifest lama gimana?"
        self.msg("Andi", q, 1)
        mid = self.msg("Rizki Arya", "@kudeng bantu jawab dong", 2)
        trig = autoreply.Trigger(mid, CHAT, "@kudeng bantu jawab dong", q[:30])
        self.assertEqual(autoreply.resolve_question(self.cfg(), self.conn, trig), q)

    def test_tanpa_reply_ambil_pertanyaan_sebelumnya(self):
        self.msg("Andi", "Pak, kenapa billing PNBP muncul double?", 1)
        self.msg("Andi", "nomor PKK sama", 2)
        self.msg("Budi", "wkwk", 3)
        mid = self.msg("Rizki Arya", "@kudeng bantu jawab dong", 4)
        trig = autoreply.Trigger(mid, CHAT, "@kudeng bantu jawab dong")
        got = autoreply.resolve_question(self.cfg(), self.conn, trig)
        self.assertIn("double", got)
        self.assertIn("nomor PKK sama", got)

    def test_lewati_jawaban_orang_lain(self):
        self.msg("Andi", "Pak, kenapa billing PNBP muncul double?", 1)
        self.msg("Budi", "Hapus billing yang belum dibayar lewat menu billing", 2)
        mid = self.msg("Rizki Arya", "@kudeng bantu jawab dong", 4)
        trig = autoreply.Trigger(mid, CHAT, "@kudeng bantu jawab dong")
        self.assertIn("double", autoreply.resolve_question(self.cfg(), self.conn, trig))

    def test_tidak_ada_pertanyaan_jelas(self):
        self.msg("Budi", "siap pak laksanakan", 1)
        self.msg("Citra", "nanti sore rapat di lantai dua", 2)
        mid = self.msg("Rizki Arya", "@kudeng bantu jawab dong", 4)
        trig = autoreply.Trigger(mid, CHAT, "@kudeng bantu jawab dong")
        self.assertIsNone(autoreply.resolve_question(self.cfg(), self.conn, trig))

    def test_tag_berisi_tetap_dipakai(self):
        mid = self.msg("Rizki Arya", "@kudeng billing double gimana", 4)
        trig = autoreply.Trigger(mid, CHAT, "@kudeng billing double gimana")
        self.assertEqual(autoreply.resolve_question(self.cfg(), self.conn, trig), "billing double gimana")


if __name__ == "__main__":
    unittest.main()
