"""Tanya-jawab dari grup: reply, tebakan, gelembung beruntun, tag tanpa isi."""
import unittest
from datetime import datetime

from wa_agent import autoreply, db, kb, outbox, qa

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
