import os
import tempfile
import unittest
from datetime import datetime, timedelta

from wa_agent import db

G = "120363000000000000@g.us"


def raw(key, text, chat="Grup Kantor", pre="[10.15, 11/12/2026] Budi: ", gid=G):
    return {"data_id": f"false_{gid}_{key}_6281@c.us", "text": text,
            "pre_text": pre, "chat_name": chat, "has_media": False}


class TestStore(unittest.TestCase):
    def setUp(self):
        self.conn = db.connect(":memory:")
        self.now = datetime(2026, 12, 11, 12, 0, 0)
        self.allowed = {"grup kantor"}

    def tearDown(self):
        self.conn.close()

    def put(self, r, **kw):
        return db.store(self.conn, r, self.now, allowed_chats=self.allowed, **kw)

    def test_simpan_dan_kolom(self):
        self.assertEqual(self.put(raw("A1", "Rapat jam 2 ya")), "stored")
        row = self.conn.execute("SELECT * FROM messages").fetchone()
        self.assertEqual(row["chat_id"], G)
        self.assertEqual(row["sender_name"], "Budi")
        self.assertEqual(row["sender_id"], "6281@c.us")
        self.assertEqual(row["sent_at"], "2026-12-11T10:15")
        self.assertIsNone(row["summarized_at"])

    def test_id_sama_tidak_dobel(self):
        self.put(raw("A1", "Rapat jam 2 ya"))
        self.assertEqual(self.put(raw("A1", "Rapat jam 2 ya")), "sudah_ada")
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 1)

    def test_duplikat_teks(self):
        self.put(raw("A1", "Mohon isi absen di link berikut"))
        self.assertEqual(self.put(raw("A2", "mohon isi ABSEN di link berikut!!")), "duplikat")
        # lewat jendela duplikat: boleh disimpan lagi
        later = self.now + timedelta(hours=25)
        self.assertEqual(db.store(self.conn, raw("A3", "Mohon isi absen di link berikut"),
                                  later, allowed_chats=self.allowed), "stored")

    def test_filter_dan_allowlist(self):
        self.assertEqual(self.put(raw("B1", "siap pak 🙏")), "basa_basi")
        self.assertEqual(self.put(raw("B2", "info penting", chat="Grup Lain")), "di_luar_allowlist")
        self.assertEqual(self.put(raw("B3", "", pre=None)), "tanpa_teks")
        skips = db.stats(self.conn)["skipped"]
        self.assertEqual(skips, {"basa_basi": 1, "di_luar_allowlist": 1, "tanpa_teks": 1})
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 0)

    def test_terlalu_lama(self):
        r = raw("C1", "pesan bulan lalu", pre="[09.00, 01/11/2026] Ani: ")
        self.assertEqual(self.put(r, max_age_days=14), "terlalu_lama")

    def test_purge(self):
        self.put(raw("D1", "pesan lama sekali", pre="[09.00, 20/11/2026] Ani: "))
        self.put(raw("D2", "pesan baru hari ini"))
        self.assertEqual(db.purge(self.conn, 14, self.now), 1)
        left = [r[0] for r in self.conn.execute("SELECT msg_id FROM messages")]
        self.assertEqual(len(left), 1)
        self.assertIn("D2", left[0])

    def test_known_ids_dan_visit(self):
        self.put(raw("E1", "isi pesan pertama"))
        ids = [raw("E1", "")["data_id"], raw("E9", "")["data_id"]]
        self.assertEqual(db.known_ids(self.conn, ids), {ids[0]})
        self.assertIsNone(db.last_visit(self.conn, "Grup Kantor"))
        db.mark_visited(self.conn, "Grup Kantor", self.now)
        self.assertEqual(db.last_visit(self.conn, "grup kantor"), self.now)


class TestFile(unittest.TestCase):
    def test_izin_file_600(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "sub", "wa.db")
            db.connect(p).close()
            self.assertEqual(os.stat(p).st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
