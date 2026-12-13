"""Pemicu autoreply: hanya pengirim tertentu, hanya kalau akun ini di-tag."""
import unittest
from datetime import datetime
from unittest import mock

from wa_agent import autoreply, db, outbox

from .test_collector import make_cfg

NOW = datetime(2026, 12, 11, 10, 0, 0)


def cfg():
    c = make_cfg()
    c.autoreply_enabled = True
    c.autoreply_senders = ["Rizki Arya"]
    c.autoreply_mention = ["@kudeng"]
    c.autoreply_groups = []
    c.autoreply_max_age_minutes = 30
    c.autoreply_max_per_day = 2
    c.send_max_chars = 2000
    c.autoreply_mode = "claude"
    return c


def trig(**kw):
    a = dict(chat_name="Grup A", sender_name="Rizki Arya", from_me=False,
             text="@kudeng double billing gimana?", sent_at="2026-12-11T09:55")
    a.update(kw)
    return autoreply.is_trigger(cfg(), now=NOW, **a)


class TestTrigger(unittest.TestCase):
    def test_tag_dari_rizki(self):
        self.assertTrue(trig())
        self.assertTrue(trig(sender_name="~ rizki  arya", text="tolong @Kudeng cek"))

    def test_bukan_pemicu(self):
        self.assertFalse(trig(sender_name="Budi"))             # orang lain
        self.assertFalse(trig(text="double billing gimana?"))  # tidak di-tag
        self.assertFalse(trig(text="@budi double billing"))    # tag orang lain
        self.assertFalse(trig(from_me=True))
        self.assertFalse(trig(chat_name="Grup Lain"))          # di luar allowlist
        self.assertFalse(trig(sent_at="2026-12-11T08:00"))     # pesan lama
        self.assertFalse(trig(sent_at=None))

    def test_mati_kalau_disabled(self):
        c = cfg()
        c.autoreply_enabled = False
        self.assertFalse(autoreply.is_trigger(
            c, chat_name="Grup A", sender_name="Rizki Arya", from_me=False,
            text="@kudeng x", sent_at="2026-12-11T09:55", now=NOW))

    def test_pertanyaan_tanpa_tag(self):
        self.assertEqual(autoreply.question_of(cfg(), "@Kudeng  double billing?"), "double billing?")


class TestHandle(unittest.TestCase):
    def setUp(self):
        import os
        import tempfile
        self.dir = tempfile.TemporaryDirectory()
        self.c = cfg()
        self.c.db_path = os.path.join(self.dir.name, "wa.db")
        self.env = mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "test"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.dir.cleanup()

    def test_masuk_outbox_disetujui_sekali_saja(self):
        t = autoreply.Trigger("grup a@grup/ABC123456789", "Grup A", "@kudeng double billing?")
        with mock.patch.object(autoreply, "answer", return_value="Bayar salah satu saja."):
            self.assertEqual(autoreply.handle(self.c, t, NOW), "dijawab")
            self.assertEqual(autoreply.handle(self.c, t, NOW), "sudah_diproses")
        conn = db.connect(self.c.db_path)
        rows = conn.execute("SELECT * FROM outbox").fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["status"], rows[0]["sumber"]), ("disetujui", "auto"))
        # jawaban otomatis tidak memakan jatah kirim manual
        self.assertEqual(outbox.count_today(conn, NOW), 0)
        self.assertIsNotNone(outbox.claim_next(conn, NOW))

    def test_batas_harian(self):
        with mock.patch.object(autoreply, "ask_claude", return_value="ok jawab"):
            res = [autoreply.handle(self.c, autoreply.Trigger(f"id{i}", "Grup A", "@kudeng x"), NOW)
                   for i in range(3)]
        self.assertEqual(res, ["dijawab", "dijawab", "dilewati"])

    def test_tidak_cocok_diam(self):
        t = autoreply.Trigger("grup a@grup/X1", "Grup A", "@kudeng cuaca buruk kapal tertahan")
        with mock.patch.object(autoreply, "answer", return_value=None):
            self.assertEqual(autoreply.handle(self.c, t, NOW), "tidak_cocok")
        conn = db.connect(self.c.db_path)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM outbox").fetchone()[0], 0)
        self.assertEqual(conn.execute("SELECT status FROM autoreply").fetchone()[0], "tidak_cocok")

    def test_tidak_cocok_balas(self):
        self.c.autoreply_no_match = "balas"
        t = autoreply.Trigger("grup a@grup/X2", "Grup A", "@kudeng cuaca buruk kapal tertahan")
        with mock.patch.object(autoreply, "answer", return_value=None):
            self.assertEqual(autoreply.handle(self.c, t, NOW), "dijawab")
        conn = db.connect(self.c.db_path)
        self.assertIn("belum menemukan", conn.execute("SELECT text FROM outbox").fetchone()[0])

    def test_tanpa_api_key(self):
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(autoreply.handle(self.c, autoreply.Trigger("x", "Grup A", "@kudeng x"), NOW),
                             "gagal")


if __name__ == "__main__":
    unittest.main()


class TestTemplate(unittest.TestCase):
    def test_narasi(self):
        rows = [
            {"tanggal": "2026-06-06", "permasalahan": "Endorsment PMKU Error", "tindak_lanjut": "diarahkan",
             "jumlah": 1, "cocok": 2, "kata": 2, "cos": 0.8},
            {"tanggal": "2026-06-30", "permasalahan": "error endorse pmku", "tindak_lanjut": "NIB disesuaikan",
             "jumlah": 56, "cocok": 2, "kata": 2, "cos": 0.8},
            {"tanggal": "2026-01-05", "permasalahan": "error endorse pmku", "tindak_lanjut": "NIB disesuaikakn",
             "jumlah": 8, "cocok": 2, "kata": 2, "cos": 0.8},
            {"tanggal": "2026-05-02", "permasalahan": "PMKU error saat daftar", "tindak_lanjut": "Refresh NIB di OSS.",
             "jumlah": 1, "cocok": 2, "kata": 2, "cos": 0.7},
            {"tanggal": "2026-03-01", "permasalahan": "cuaca buruk", "tindak_lanjut": "x",
             "jumlah": 1, "cocok": 1, "kata": 2, "cos": 0.2},
        ]
        txt = autoreply.template_reply(rows)
        self.assertEqual(txt, (
            "Kasus seperti ini sudah beberapa kali masuk di catatan piket. "
            "Tanggal 30/06 ada error endorse pmku (tercatat 56 kali), dan solusinya NIB disesuaikan. "
            "Tanggal 02/05 juga ada kasus PMKU error saat daftar, tindak lanjutnya refresh NIB di OSS."))
        self.assertNotIn("→", txt)
        self.assertNotIn("\n", txt)

    def test_tidak_ada_atau_umum(self):
        self.assertIn("belum menemukan kasus serupa", autoreply.template_reply([]))
        generik = [{"tanggal": "2026-03-01", "permasalahan": "Reset akun", "tindak_lanjut": "dikonfirmasi kembali",
                    "jumlah": 1, "cocok": 2, "kata": 2}]
        self.assertIn("tidak dicatat rinci", autoreply.template_reply(generik))
