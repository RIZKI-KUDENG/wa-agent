"""Alur kirim collector dengan halaman WA palsu (tanpa browser)."""
import asyncio
import unittest

from wa_agent import collector as col
from wa_agent import outbox
from tests.test_collector import make_cfg

A = "120363000000000001@g.us"
B = "120363000000000002@g.us"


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
        self.c.chat_map = {A: "Grup A"}
        self.open_id = A

        async def open_chat(page, name):
            return True

        async def scan(page):
            return [f"false_{self.open_id}_K{i}_6281@c.us" for i in range(3)]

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
        self.open_id = B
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
