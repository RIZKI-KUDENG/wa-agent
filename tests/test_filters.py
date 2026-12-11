import unittest

from wa_agent.filters import classify, identify, is_noise, msg_uid, parse_data_id, parse_pre_text

GID = "false_120363000000000000@g.us_3EB0AAAA_6281234567890@c.us"


class TestNoise(unittest.TestCase):
    def test_dibuang(self):
        for t in ["ok", "Oke", "okeee", "siap", "Siap pak 🙏", "👍", "👍👍", "wkwkwk",
                  "Siappp ndan", "makasih bu", "terima kasih semua", "noted", "..", "y",
                  "Selamat pagi rekan2", "hahaha", "Mantap boss!!"]:
            self.assertTrue(is_noise(t), t)

    def test_disimpan(self):
        for t in ["Siap pak, besok saya kirim laporannya",
                  "Rapat dipindah ke jam 14.00",
                  "sudah pak", "setuju", "Tolong cek invoice 000215",
                  "ok tapi revisi dulu bagian anggaran"]:
            self.assertFalse(is_noise(t), t)

    def test_extra_noise(self):
        self.assertTrue(is_noise("hadir", extra_noise={"hadir"}))
        self.assertFalse(is_noise("hadir"))


class TestParse(unittest.TestCase):
    def test_data_id_grup(self):
        p = parse_data_id(GID)
        self.assertFalse(p.from_me)
        self.assertEqual(p.chat_id, "120363000000000000@g.us")
        self.assertEqual(p.participant, "6281234567890@c.us")

    def test_data_id_rusak(self):
        self.assertIsNone(parse_data_id("abc"))

    def test_pre_text_id(self):
        self.assertEqual(parse_pre_text("[10.15, 11/12/2026] Budi Kantor: "),
                         ("2026-12-11T10:15", "Budi Kantor"))

    def test_pre_text_en_ampm(self):
        self.assertEqual(parse_pre_text("[2:05 PM, 12/11/2026] +62 812-3456-7890: ", "MDY"),
                         ("2026-12-11T14:05", "+62 812-3456-7890"))

    def test_pre_text_tahun_pendek(self):
        self.assertEqual(parse_pre_text("[07:30, 1/2/26] Ani: ")[0], "2026-02-01T07:30")

    def test_pre_text_kosong(self):
        self.assertEqual(parse_pre_text(None), (None, None))
        self.assertEqual(parse_pre_text("bukan format"), (None, None))


class TestIdentify(unittest.TestCase):
    def test_format_baru(self):
        r = {"data_id": "AC1631AD40623521448EC3FA9BC28ABA", "chat_name": "Grup Kantor",
             "is_group": True, "from_me": True}
        p = identify(r)
        self.assertEqual(p.chat_id, "grup kantor@grup")
        self.assertTrue(p.from_me)
        self.assertEqual(msg_uid(p, r["data_id"]), "grup kantor@grup/AC1631AD40623521448EC3FA9BC28ABA")

    def test_format_lama_tetap_jalan(self):
        p = identify({"data_id": GID})
        self.assertEqual(p.chat_id, "120363000000000000@g.us")
        self.assertEqual(msg_uid(p, GID), GID)

    def test_tidak_dikenali(self):
        self.assertIsNone(identify({"data_id": "AC1631AD40623521"}))  # tanpa grup aktif
        self.assertIsNone(identify({"data_id": "bukan id!", "chat_name": "G", "is_group": True}))

    def test_classify_format_baru(self):
        base = {"data_id": "AC1631AD40623521", "chat_name": "Grup Kantor", "text": "Rapat jam 2"}
        self.assertIsNone(classify({**base, "is_group": True}))
        self.assertEqual(classify({**base, "is_group": False}), "bukan_grup")


class TestClassify(unittest.TestCase):
    def test_alasan(self):
        self.assertEqual(classify({"data_id": "false_628111@c.us_X", "text": "halo apa kabar"}), "bukan_grup")
        self.assertEqual(classify({"data_id": GID, "text": "", "has_media": True}), "tanpa_teks")
        self.assertEqual(classify({"data_id": GID, "text": "ok"}), "basa_basi")
        self.assertIsNone(classify({"data_id": GID, "text": "Laporan bulan ini sudah masuk?"}))


if __name__ == "__main__":
    unittest.main()
