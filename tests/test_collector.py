"""Logika Collector tanpa browser: penyimpanan per grup dan pengaman kotak cari."""
import asyncio
import unittest
from datetime import datetime

from wa_agent import collector as col
from wa_agent import config


def raw(key, text, chat="Grup A", is_group=True, from_me=False):
    # Format data-id WA Web sekarang: hanya kunci pesan, tanpa JID.
    return {"data_id": key, "text": text, "pre_text": "[10.15, 11/12/2026] Budi: ",
            "chat_name": chat, "is_group": is_group, "from_me": from_me, "has_media": False}


def make_cfg():
    c = config.Config.__new__(config.Config)
    c.__dict__.update(dict(
        profile_dir="", headless=True, user_agent="", qr_path="", db_path=":memory:",
        retention_days=14, groups=["Grup A", "Grup B"], poll_minutes=15, jitter_minutes=0,
        full_visit_hours=6, max_scroll_up=3, active_start=None, active_end=None,
        timezone="Asia/Jakarta", min_chars=3, dup_window_hours=24, date_order="DMY",
        extra_noise_words=set(), kb_sheets=[], kb_service_account_file="", kb_embedding_dir="", kb_qa_groups=[], autoreply_enabled=False,
    ))
    return c


class Base(unittest.TestCase):
    def setUp(self):
        self.c = col.Collector(make_cfg())
        # Jam dibekukan: pesan uji bertanggal 11/12/2026 dan retensinya 14 hari.
        self.c.now = lambda: datetime(2026, 12, 11, 12, 0, 0)

    def tearDown(self):
        self.c.conn.close()

    def rows(self):
        return self.c.conn.execute(
            "SELECT chat_id, chat_name FROM messages ORDER BY id").fetchall()


class TestStore(Base):
    def test_simpan_per_grup(self):
        self.c.on_batch([raw("AC1631AD40623521448E", "Rapat jam 2 di ruang A"),
                         raw("AC1631AD40623521448E", "Laporan grup B", chat="Grup B")])
        # Kunci pesan sama di dua grup tidak bentrok.
        self.assertEqual([tuple(r) for r in self.rows()],
                         [("grup a@grup", "Grup A"), ("grup b@grup", "Grup B")])
        self.assertEqual(self.c.visit_new, {"grup a@grup/AC1631AD40623521448E",
                                            "grup b@grup/AC1631AD40623521448E"})

    def test_bukan_grup_dan_di_luar_allowlist(self):
        self.c.on_batch([raw("AAAA11112222", "Pesan pribadi", is_group=False),
                         raw("BBBB11112222", "Grup lain", chat="Grup Lain"),
                         raw("CCCC11112222", "Tanpa grup aktif", chat=None)])
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.c.counts,
                         {"bukan_grup": 1, "di_luar_allowlist": 1, "id_tidak_dikenal": 1})

    def test_uids_untuk_cek_pesan_lama(self):
        self.c.on_batch([raw("AC1631AD40623521448E", "Rapat jam 2 di ruang A")])
        ids = self.c.uids(["AC1631AD40623521448E", "FFFF00001111"], "Grup A")
        self.assertEqual(col.db.known_ids(self.c.conn, ids), {ids[0]})

    def test_dari_saya_tersimpan(self):
        self.c.on_batch([raw("DDDD11112222", "Baik, saya kirim sore ini", from_me=True)])
        self.assertEqual(self.c.conn.execute("SELECT from_me FROM messages").fetchone()[0], 1)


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


class TestCycle(Base):
    def run_cycle(self, unread, force=False):
        visited = []

        class Page:
            async def evaluate(self, js):
                assert "unreadChats" in js
                return unread

        async def visit(page, g):
            visited.append(g)

        async def nopause(lo, hi):
            pass

        self.c.visit, self.c.pause = visit, nopause
        with self.assertLogs("wa_agent", "INFO") as logs:
            asyncio.run(self.c.cycle(Page(), force=force))
        return sorted(visited), "\n".join(logs.output)

    def test_belum_pernah_dikunjungi(self):
        visited, logs = self.run_cycle([])
        self.assertEqual(visited, ["Grup A", "Grup B"])
        self.assertIn("2 jatuh tempo", logs)

    def test_badge_dari_judul_mana_pun_di_baris(self):
        now = self.c.now()
        col.db.mark_visited(self.c.conn, "Grup A", now)
        col.db.mark_visited(self.c.conn, "Grup B", now)
        visited, logs = self.run_cycle(["Budi: tolong cek", "grup b"])
        self.assertEqual(visited, ["Grup B"])
        self.assertIn("1 grup ber-badge, 0 jatuh tempo", logs)

    def test_paksa(self):
        now = self.c.now()
        col.db.mark_visited(self.c.conn, "Grup A", now)
        col.db.mark_visited(self.c.conn, "Grup B", now)
        visited, logs = self.run_cycle([], force=True)
        self.assertEqual(visited, ["Grup A", "Grup B"])
        self.assertIn("(paksa)", logs)


class TestWatch(Base):
    def setUp(self):
        super().setUp()
        self.t = 1000.0
        self.c.clock = lambda: self.t
        self.visited = []

        async def visit(page, g):
            self.c.last_attempt[g] = self.c.clock()
            self.visited.append(g)

        async def nopause(lo, hi):
            pass

        self.c.visit, self.c.pause = visit, nopause
        self.c.cfg.min_visit_gap_seconds = 60

    def watch(self, unread):
        class Page:
            async def evaluate(self, js):
                return unread

        asyncio.run(self.c.watch_badges(Page()))

    def test_badge_langsung_dikunjungi_dengan_jeda(self):
        self.watch(["Grup A"])
        self.assertEqual(self.visited, ["Grup A"])
        self.t += 30  # badge masih ada (misal gagal buka): jangan dibuka lagi dulu
        self.watch(["Grup A"])
        self.assertEqual(self.visited, ["Grup A"])
        self.t += 31
        self.watch(["Grup A", "Grup Lain"])
        self.assertEqual(self.visited, ["Grup A", "Grup A"])

    def test_tanpa_badge_tidak_dibuka(self):
        self.watch(["Keluarga", "Teman"])
        self.assertEqual(self.visited, [])
