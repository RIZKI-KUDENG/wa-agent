import unittest
from datetime import datetime, timedelta

from wa_agent import db, outbox
from wa_agent.outbox import OutboxError

T0 = datetime(2026, 12, 11, 9, 0, 0)


class TestOutbox(unittest.TestCase):
    def setUp(self):
        self.c = db.connect(":memory:")

    def propose(self, text="Rapat jam 2 di ruang A", t=T0):
        return outbox.propose(self.c, "Grup A", text, t)

    def test_alur_normal(self):
        mid, tok, text = self.propose()
        outbox.approve(self.c, mid, tok, text, T0 + timedelta(minutes=1))
        row = outbox.claim_next(self.c, T0 + timedelta(minutes=2))
        self.assertEqual(row["id"], mid)
        self.assertEqual(outbox.get(self.c, mid)["status"], "mengirim")
        # sudah diklaim: tidak bisa diambil lagi (tidak ada kirim dobel)
        self.assertIsNone(outbox.claim_next(self.c, T0 + timedelta(minutes=2)))
        outbox.finish(self.c, mid, True, T0 + timedelta(minutes=2))
        self.assertEqual(outbox.get(self.c, mid)["status"], "terkirim")

    def test_belum_disetujui_tidak_dikirim(self):
        self.propose()
        self.assertIsNone(outbox.claim_next(self.c, T0))

    def test_token_salah(self):
        mid, _, text = self.propose()
        with self.assertRaisesRegex(OutboxError, "token salah"):
            outbox.approve(self.c, mid, "ngawur", text, T0)

    def test_teks_diubah(self):
        mid, tok, _ = self.propose()
        with self.assertRaisesRegex(OutboxError, "teks berbeda"):
            outbox.approve(self.c, mid, tok, "Rapat jam 3 di ruang A", T0)

    def test_token_kedaluwarsa(self):
        mid, tok, text = self.propose()
        with self.assertRaisesRegex(OutboxError, "kedaluwarsa"):
            outbox.approve(self.c, mid, tok, text, T0 + timedelta(minutes=11))
        self.assertEqual(outbox.get(self.c, mid)["status"], "kedaluwarsa")

    def test_tidak_bisa_setuju_dua_kali(self):
        mid, tok, text = self.propose()
        outbox.approve(self.c, mid, tok, text, T0)
        with self.assertRaisesRegex(OutboxError, "disetujui"):
            outbox.approve(self.c, mid, tok, text, T0)

    def test_batas_harian(self):
        for i in range(2):
            mid, tok, text = self.propose(f"pesan nomor {i}")
            outbox.approve(self.c, mid, tok, text, T0, max_per_day=2)
        mid, tok, text = self.propose("pesan ketiga")
        with self.assertRaisesRegex(OutboxError, "batas 2"):
            outbox.approve(self.c, mid, tok, text, T0, max_per_day=2)

    def test_jeda_minimal_dan_kedaluwarsa_kirim(self):
        a = self.propose("pesan satu")
        b = self.propose("pesan dua")
        outbox.approve(self.c, a[0], a[1], a[2], T0)
        outbox.approve(self.c, b[0], b[1], b[2], T0)
        r = outbox.claim_next(self.c, T0)
        outbox.finish(self.c, r["id"], True, T0)
        self.assertIsNone(outbox.claim_next(self.c, T0 + timedelta(seconds=30)))
        self.assertIsNotNone(outbox.claim_next(self.c, T0 + timedelta(seconds=61)))
        c = self.propose("pesan tiga")
        outbox.approve(self.c, c[0], c[1], c[2], T0)
        self.assertIsNone(outbox.claim_next(self.c, T0 + timedelta(minutes=40)))
        self.assertEqual(outbox.get(self.c, c[0])["status"], "kedaluwarsa")

    def test_batal_dan_validasi(self):
        mid, _, _ = self.propose()
        self.assertTrue(outbox.cancel(self.c, mid, T0))
        self.assertFalse(outbox.cancel(self.c, mid, T0))
        with self.assertRaises(OutboxError):
            outbox.propose(self.c, "Grup A", "   ", T0)
        with self.assertRaises(OutboxError):
            outbox.propose(self.c, "Grup A", "x" * 2001, T0)


if __name__ == "__main__":
    unittest.main()
