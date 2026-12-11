import unittest

from wa_agent import autoreply, kamus


class TestKamus(unittest.TestCase):
    def test_perbaiki(self):
        self.assertEqual(kamus.perbaiki("dikonfirmasikan kembali temuan tsb yg terapap yaa"),
                         "dikonfirmasikan kembali temuan tersebut yang terapan ya")
        self.assertEqual(kamus.perbaiki("Karna PMKU blm aktif, SPB tdk bisa"),
                         "Karena PMKU belum aktif, SPB tidak bisa")
        self.assertEqual(kamus.perbaiki("TSB"), "TSB")  # singkatan huruf besar dibiarkan
        self.assertEqual(kamus.perbaiki(None), "")

    def test_dipakai_di_narasi(self):
        rows = [{"tanggal": "2026-06-30", "permasalahan": "error endorse pmku karna NIB",
                 "tindak_lanjut": "NIB disesuaikakn dgn OSS", "jumlah": 2, "cocok": 2, "kata": 2}]
        txt = autoreply.template_reply(rows)
        self.assertIn("error endorse pmku karena NIB", txt)
        self.assertIn("NIB disesuaikan dengan OSS", txt)
