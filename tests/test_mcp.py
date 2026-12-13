import asyncio
import os
import tempfile
import unittest
from datetime import datetime

from wa_agent import db, mcp_server, outbox
from tests.test_collector import make_cfg

A = "120363000000000001@g.us"


class TestTools(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = make_cfg()
        self.cfg.db_path = os.path.join(self.tmp.name, "wa.db")
        self.cfg.send_enabled = True
        self.cfg.send_max_per_day = 10
        self.cfg.send_token_ttl_minutes = 10
        self.cfg.send_max_chars = 2000
        c = db.connect(self.cfg.db_path)
        now = datetime(2026, 12, 11, 12, 0)
        for k, t in [("M1", "Rapat jam 2 di ruang A"), ("M2", "Invoice 000215 belum dibayar")]:
            db.store(c, {"data_id": f"false_{A}_{k}_6281@c.us", "text": t,
                         "pre_text": "[10.15, 11/12/2026] Budi: ", "chat_name": "Grup A"},
                     now, allowed_chats={"grup a"})
        db.set_chat_group(c, A, "Grup A")
        c.close()
        self.t = mcp_server.Tools(self.cfg)

    def tearDown(self):
        self.tmp.cleanup()

    def test_baca_dan_cari(self):
        msgs = self.t.baca_pesan("grup a")
        self.assertEqual([m["teks"] for m in msgs][0], "Rapat jam 2 di ruang A")
        self.assertEqual(len(self.t.cari_pesan("invoice")), 1)
        self.assertEqual(self.t.cari_pesan("100%"), [])
        with self.assertRaisesRegex(ValueError, "allowlist"):
            self.t.baca_pesan("Grup Rahasia")
        with self.assertRaisesRegex(ValueError, "ISO"):
            self.t.baca_pesan(sejak="kemarin")

    def test_tandai_diringkas(self):
        ids = [m["id"] for m in self.t.baca_pesan(hanya_belum_diringkas=True)]
        self.assertEqual(self.t.tandai_diringkas(ids), {"ditandai": 2})
        self.assertEqual(self.t.baca_pesan(hanya_belum_diringkas=True), [])
        g = {x["grup"]: x for x in self.t.daftar_grup()}
        self.assertEqual(g["Grup A"]["belum_diringkas"], 0)
        self.assertTrue(g["Grup A"]["bisa_dikirimi"])
        self.assertFalse(g["Grup B"]["bisa_dikirimi"])

    def test_kirim_dua_langkah(self):
        u = self.t.kirim_pesan("Grup A", "Siap, saya cek invoicenya")
        self.assertEqual(u["status"], "menunggu_persetujuan")
        with self.assertRaisesRegex(outbox.OutboxError, "teks berbeda"):
            self.t.kirim_pesan("Grup A", "Teks lain", u["id_usulan"], u["token"])
        r = self.t.kirim_pesan("Grup A", u["teks"], u["id_usulan"], u["token"])
        self.assertEqual(r["status"], "disetujui")
        self.assertEqual(self.t.status_pesan(u["id_usulan"])["status"], "disetujui")

    def test_beri_tahu_kalau_collector_mati(self):
        u = self.t.kirim_pesan("Grup A", "pesan satu")
        r = self.t.kirim_pesan("Grup A", u["teks"], u["id_usulan"], u["token"])
        self.assertFalse(r["collector_aktif"])
        self.assertIn("TIDAK sedang jalan", r["catatan"])
        self.assertFalse(self.t.status_pesan(u["id_usulan"])["collector_aktif"])
        # collector hidup: tanda hidup baru
        c = db.connect(self.cfg.db_path)
        db.beat(c, self.t.now())
        c.close()
        u = self.t.kirim_pesan("Grup A", "pesan dua")
        r = self.t.kirim_pesan("Grup A", u["teks"], u["id_usulan"], u["token"])
        self.assertTrue(r["collector_aktif"])
        self.assertTrue(self.t.status_pesan(u["id_usulan"])["collector_aktif"])

    def test_kirim_ditolak(self):
        with self.assertRaisesRegex(ValueError, "belum pernah dibuka"):
            self.t.kirim_pesan("Grup B", "halo semua")
        u = self.t.kirim_pesan("Grup A", "pesan untuk grup A")
        c = db.connect(self.cfg.db_path)
        db.set_chat_group(c, "120363000000000002@g.us", "Grup B")
        c.close()
        with self.assertRaisesRegex(ValueError, "tidak ditemukan untuk grup"):
            self.t.kirim_pesan("Grup B", "pesan untuk grup A", u["id_usulan"], u["token"])
        self.cfg.send_enabled = False
        with self.assertRaisesRegex(ValueError, "dimatikan"):
            self.t.kirim_pesan("Grup A", "halo")


    def test_query_baca(self):
        r = self.t.query_baca("SELECT chat_name, COUNT(*) n FROM messages GROUP BY chat_name")
        self.assertEqual(r["kolom"], ["chat_name", "n"])
        self.assertEqual(r["baris"], [["Grup A", 2]])
        self.assertFalse(r["terpotong"])
        r = self.t.query_baca("-- komentar\nWITH x AS (SELECT id FROM messages) SELECT * FROM x", batas=1)
        self.assertEqual(r["jumlah_baris"], 1)
        self.assertTrue(r["terpotong"])

    def test_query_baca_sembunyikan_rahasia(self):
        self.t.kirim_pesan("Grup A", "halo semua")
        c = db.connect(self.cfg.db_path)
        c.execute("INSERT INTO kb_vec(id, vec) VALUES (1, x'0102')")
        c.commit()
        c.close()
        r = self.t.query_baca("SELECT token_hash, hex(token_hash) FROM outbox")
        self.assertEqual(r["baris"], [[None, ""]])  # hex(NULL) = ''
        self.assertEqual(self.t.query_baca(
            "SELECT id FROM outbox WHERE token_hash IS NOT NULL")["baris"], [])
        self.assertEqual(self.t.query_baca("SELECT vec FROM kb_vec")["baris"], [[None]])
        self.assertEqual(self.t.query_baca("SELECT x'00ff' b")["baris"], [["<blob 2 byte>"]])

    def test_query_baca_tolak_tulis(self):
        for sql in ["DELETE FROM messages", "UPDATE messages SET text = 'x'",
                    "PRAGMA journal_mode=DELETE", "ATTACH '/tmp/x.db' AS y",
                    "WITH x AS (SELECT 1) DELETE FROM messages",
                    "SELECT 1; DELETE FROM messages", "SELECT load_extension('x')", ""]:
            with self.subTest(sql=sql), self.assertRaises(ValueError):
                self.t.query_baca(sql)
        self.assertEqual(len(self.t.baca_pesan()), 2)

    def test_query_baca_berhenti_kalau_lama(self):
        old = mcp_server.QUERY_TIMEOUT_SECONDS
        mcp_server.QUERY_TIMEOUT_SECONDS = 0.2
        try:
            with self.assertRaisesRegex(ValueError, "dihentikan"):
                self.t.query_baca("WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) "
                                  "SELECT COUNT(*) FROM n")
        finally:
            mcp_server.QUERY_TIMEOUT_SECONDS = old

    def test_query_baca_batasi_ukuran(self):
        with self.assertRaisesRegex(ValueError, "RAM"):
            self.t.query_baca("SELECT randomblob(200000000)")
        # printf yang melewati batas tidak menghasilkan string raksasa: SQLite lama
        # mengembalikan NULL, SQLite baru (>= 3.5x) menolak dengan "too big".
        try:
            r = self.t.query_baca("SELECT printf('%.*c', 300000000, 'x')")
        except ValueError as e:
            self.assertIn("RAM", str(e))
        else:
            self.assertEqual(r["baris"], [[None]])
        # UPDATE ke sqlite_master tetap tidak bisa (bukan SELECT, koneksi read-only)
        with self.assertRaises(ValueError):
            self.t.query_baca("UPDATE sqlite_master SET type='x'")
        v = self.t.query_baca("SELECT printf('%.*c', 5000, 'x')")["baris"][0][0]
        self.assertTrue(v.startswith("x" * mcp_server.QUERY_MAX_CELL_CHARS))
        self.assertIn("dipotong, total 5000", v)

    def test_query_baca_fts(self):
        c = db.connect(self.cfg.db_path)
        c.execute("INSERT INTO kb_piket_fts(rowid, permasalahan, tindak_lanjut, kategori) "
                  "VALUES (1, 'double billing', 'hapus salah satu', 'billing')")
        c.commit()
        c.close()
        r = self.t.query_baca("SELECT rowid FROM kb_piket_fts WHERE kb_piket_fts MATCH 'billing'")
        self.assertEqual(r["baris"], [[1]])

    def test_skema_db(self):
        sk = {x["tabel"]: x for x in self.t.skema_db()}
        self.assertEqual(sk["messages"]["jumlah_baris"], 2)
        self.assertIn("autoreply", sk)
        self.assertFalse(any(n.startswith("kb_piket_fts_") for n in sk))
        tok = [k for k in sk["outbox"]["kolom"] if k["nama"] == "token_hash"][0]
        self.assertIn("disembunyikan", tok["catatan"])


@unittest.skipUnless(__import__("importlib").util.find_spec("mcp"), "paket mcp belum terpasang")
class TestServer(unittest.TestCase):
    def test_daftar_tool_dan_anotasi(self):
        server = mcp_server.build_server(make_cfg())
        tools = {t.name: t for t in asyncio.run(server.list_tools())}
        self.assertEqual(set(tools), {"daftar_grup", "baca_pesan", "cari_pesan", "statistik", "cari_catatan_piket",
                                      "tandai_diringkas", "kirim_pesan", "status_pesan",
                                      "batalkan_pesan", "query_baca", "skema_db"})
        self.assertTrue(tools["query_baca"].annotations.read_only_hint)
        self.assertTrue(tools["kirim_pesan"].annotations.destructive_hint)
        self.assertTrue(tools["baca_pesan"].annotations.read_only_hint)


if __name__ == "__main__":
    unittest.main()
