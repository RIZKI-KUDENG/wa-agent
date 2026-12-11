"""Logika Collector tanpa browser: routing chat_id dan pengaman kotak cari."""
import asyncio
import unittest

from wa_agent import collector as col
from wa_agent import config

A = "120363000000000001@g.us"
B = "120363000000000002@g.us"


def raw(gid, key, text, header="Grup A"):
    return {"data_id": f"false_{gid}_{key}_6281@c.us", "text": text,
            "pre_text": "[10.15, 11/12/2026] Budi: ", "chat_name": header, "has_media": False}


def make_cfg():
    c = config.Config.__new__(config.Config)
    c.__dict__.update(dict(
        profile_dir="", headless=True, user_agent="", qr_path="", db_path=":memory:",
        retention_days=14, groups=["Grup A", "Grup B"], poll_minutes=15, jitter_minutes=0,
        full_visit_hours=6, max_scroll_up=3, active_start=None, active_end=None,
        timezone="Asia/Jakarta", min_chars=3, dup_window_hours=24, date_order="DMY",
        extra_noise_words=set(),
    ))
    return c


class Base(unittest.TestCase):
    def setUp(self):
        self.c = col.Collector(make_cfg())

    def tearDown(self):
        self.c.conn.close()

    def rows(self):
        return self.c.conn.execute(
            "SELECT chat_id, chat_name FROM messages ORDER BY id").fetchall()


class TestRouting(Base):
    def test_header_telat_tidak_salah_nama(self):
        # Sedang membuka Grup B, header masih "Grup A": pesan B ditahan dulu.
        self.c.visiting = "Grup B"
        self.c.on_batch([raw(B, "B1", "Laporan grup B", header="Grup A")])
        self.assertEqual(self.rows(), [])
        self.c.learn_chat_id([raw(B, "B1", "")["data_id"]], "Grup B")
        self.assertEqual([tuple(r) for r in self.rows()], [(B, "Grup B")])

    def test_chat_id_tak_dikenal_dibuang(self):
        self.c.visiting = "Grup A"
        self.c.on_batch([raw(B, "B1", "Pesan nyasar dari grup lain")])
        self.c.visiting = None
        self.c.flush_pending()
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.c.counts, {"di_luar_allowlist": 1})

    def test_peta_tersimpan_dan_dipakai_lagi(self):
        self.c.learn_chat_id([raw(A, "A0", "")["data_id"]], "Grup A")
        self.assertEqual(col.db.chat_groups(self.c.conn), {A: "Grup A"})
        # Di luar kunjungan, pesan dari chat_id yang sudah dikenal langsung disimpan.
        self.c.on_batch([raw(A, "A1", "Rapat jam 2 ya", header="Apa saja")])
        self.assertEqual([tuple(r) for r in self.rows()], [(A, "Grup A")])

    def test_mayoritas_chat_id(self):
        ids = [raw(B, f"B{i}", "")["data_id"] for i in range(3)] + [raw(A, "A9", "")["data_id"]]
        self.c.learn_chat_id(ids, "Grup B")
        self.assertEqual(self.c.chat_map, {B: "Grup B"})

    def test_ganti_chat_id_grup(self):
        self.c.learn_chat_id([raw(A, "A0", "")["data_id"]], "Grup A")
        self.c.learn_chat_id([raw(B, "B0", "")["data_id"]], "Grup A")
        self.assertEqual(self.c.chat_map, {B: "Grup A"})


class FakeKeyboard:
    def __init__(self):
        self.log = []

    async def press(self, k):
        self.log.append(("press", k))

    async def type(self, t, delay=0):
        self.log.append(("type", t))


class FakeBox:
    def __init__(self, outside):
        self.outside = outside
        self.clicked = False

    async def evaluate(self, js):
        return self.outside

    async def click(self):
        self.clicked = True


class FakePage:
    def __init__(self, box_outside, focus_outside):
        self.keyboard = FakeKeyboard()
        self.box = FakeBox(box_outside)
        self.focus_outside = focus_outside

    async def evaluate(self, js):
        assert "focusOutsideChat" in js
        return self.focus_outside


class TestSearchGuard(Base):
    def run_focus(self, box_outside, focus_outside):
        page = FakePage(box_outside, focus_outside)

        async def fake_first(p, key):
            return p.box

        orig = col.first_match
        col.first_match = fake_first
        try:
            ok = asyncio.run(self.c.focus_search(page))
        finally:
            col.first_match = orig
        return ok, page

    def test_aman(self):
        ok, page = self.run_focus(True, True)
        self.assertTrue(ok)
        self.assertTrue(page.box.clicked)

    def test_selector_menunjuk_panel_chat(self):
        ok, page = self.run_focus(False, True)
        self.assertFalse(ok)
        self.assertFalse(page.box.clicked)

    def test_fokus_pindah_ke_panel_chat(self):
        ok, page = self.run_focus(True, False)
        self.assertFalse(ok)
        self.assertNotIn("type", [a for a, _ in page.keyboard.log])

    def test_clear_search_hanya_kalau_dipakai(self):
        page = FakePage(True, True)
        asyncio.run(self.c.clear_search(page))
        self.assertEqual(page.keyboard.log, [])


if __name__ == "__main__":
    unittest.main()
