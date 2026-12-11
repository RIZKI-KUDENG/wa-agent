"""Alur kirim collector dengan halaman WA palsu (tanpa browser)."""
import asyncio
import unittest

from wa_agent import collector as col
from wa_agent import outbox
from tests.test_collector import make_cfg



class FakeWA:
    def __init__(self, draft="", echo=True):
        self.composer = draft
        self.sent: list[str] = []
        self.echo = echo  # False: pesan terkirim tidak muncul di layar
        self.keyboard = self

    async def press(self, key):
        if key == "Shift+Enter":
            self.composer += "\n"
        elif key == "Enter":
            self.sent.append(self.composer)
            self.composer = ""
        elif key == "Backspace":
            self.composer = ""

    async def insert_text(self, t):
        self.composer += t

    async def evaluate(self, js, arg=None):
        if "inComposer" in js or "focusInComposer" in js:
            return True
        if "textOf" in js:
            return self.composer
        if "lastOutgoingText" in js:
            return self.sent[-1] if self.sent and self.echo else None
        if "setChat" in js:
            return arg
        if "focusOutsideChat" in js:
            return True
        raise AssertionError(js)

    async def click(self):
        pass


class TestSend(unittest.TestCase):
    def setUp(self):
        cfg = make_cfg()
        cfg.send_enabled = True
        cfg.send_approved_ttl_minutes = 30
        cfg.send_min_gap_seconds = 0
        self.c = col.Collector(cfg)
        self.opens_ok = True  # False: header bukan grup tujuan / bukan chat grup

        async def open_chat(page, name):
            return self.opens_ok

        async def scan(page):
            return ["K0000000001", "K0000000002"]

        async def nopause(lo, hi):
            pass

        self.c.open_chat, self.c.scan, self.c.pause = open_chat, scan, nopause
        self.orig_first, self.orig_sleep = col.first_match, col.asyncio.sleep

        async def fake_first(page, key):
            return page

        async def fast_sleep(s):
            pass

        col.first_match = fake_first
        col.asyncio.sleep = fast_sleep

    def tearDown(self):
        col.first_match = self.orig_first
        col.asyncio.sleep = self.orig_sleep
        self.c.conn.close()

    def approved(self, text):
        mid, tok, clean = outbox.propose(self.c.conn, "Grup A", text, self.c.now())
        outbox.approve(self.c.conn, mid, tok, clean, self.c.now())
        return mid

    def run_once(self, page):
        asyncio.run(self.c.process_outbox(page))

    def test_terkirim_multi_baris(self):
        mid = self.approved("Baik pak.\nLaporan saya kirim sore ini 🙏")
        page = FakeWA()
        self.run_once(page)
        self.assertEqual(page.sent, ["Baik pak.\nLaporan saya kirim sore ini 🙏"])
        self.assertEqual(outbox.get(self.c.conn, mid)["status"], "terkirim")
        # tidak ada yang dikirim lagi di putaran berikutnya
        self.run_once(page)
        self.assertEqual(len(page.sent), 1)

    def test_ada_draf_tidak_dikirim(self):
        mid = self.approved("Pesan resmi")
        page = FakeWA(draft="draf pribadi")
        self.run_once(page)
        self.assertEqual(page.sent, [])
        self.assertEqual(page.composer, "draf pribadi")
        self.assertIn("draf", outbox.get(self.c.conn, mid)["error"])

    def test_chat_salah_tidak_dikirim(self):
        mid = self.approved("Pesan untuk grup A")
        self.opens_ok = False
        page = FakeWA()
        self.run_once(page)
        self.assertEqual(page.sent, [])
        self.assertEqual(outbox.get(self.c.conn, mid)["status"], "gagal")

    def test_tidak_terverifikasi_tidak_diulang(self):
        mid = self.approved("Pesan penting")
        page = FakeWA(echo=False)
        self.run_once(page)
        self.run_once(page)
        self.assertEqual(len(page.sent), 1)
        row = outbox.get(self.c.conn, mid)
        self.assertEqual(row["status"], "gagal")
        self.assertIn("tidak dikirim ulang", row["error"])

    def test_fitur_mati(self):
        self.approved("Pesan")
        self.c.cfg.send_enabled = False
        page = FakeWA()
        self.run_once(page)
        self.assertEqual(page.sent, [])


if __name__ == "__main__":
    unittest.main()


class TestDrain(TestSend):
    def test_kosongkan_antrean_dengan_jeda(self):
        a = self.approved("Pesan satu")
        b = self.approved("Pesan dua")
        page = FakeWA()
        asyncio.run(self.c.drain_outbox(page))
        # min_gap_seconds = 0 di setUp: dua-duanya langsung terkirim
        self.assertEqual(page.sent, ["Pesan satu", "Pesan dua"])
        self.assertEqual(outbox.get(self.c.conn, a)["status"], "terkirim")
        self.assertEqual(outbox.get(self.c.conn, b)["status"], "terkirim")

    def test_jeda_antar_kirim_tetap_berlaku(self):
        self.c.cfg.send_min_gap_seconds = 60
        self.approved("Pesan satu")
        b = self.approved("Pesan dua")
        page = FakeWA()
        asyncio.run(self.c.drain_outbox(page))
        self.assertEqual(page.sent, ["Pesan satu"])
        self.assertEqual(outbox.get(self.c.conn, b)["status"], "disetujui")
