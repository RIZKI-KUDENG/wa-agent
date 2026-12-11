"""Basis pengetahuan: parsing xlsx (tanpa jaringan) dan pencarian FTS."""
import io
import unittest
import zipfile
from datetime import datetime

from wa_agent import db, kb

NOW = datetime(2026, 12, 11, 9, 0, 0)
M = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
R = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'


def sheet_xml(rows):
    out = []
    for i, row in enumerate(rows, 1):
        cells = "".join(
            f'<c r="{chr(65 + j)}{i}" t="inlineStr"><is><t>{v}</t></is></c>'
            for j, v in enumerate(row) if v != "")
        out.append(f'<row r="{i}">{cells}</row>')
    return f'<worksheet {M}><sheetData>{"".join(out)}</sheetData></worksheet>'


def make_xlsx(tabs):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        sheets = "".join(f'<sheet name="{n}" sheetId="{i}" r:id="rId{i}"/>'
                         for i, (n, _) in enumerate(tabs, 1))
        z.writestr("xl/workbook.xml", f"<workbook {M} {R}><sheets>{sheets}</sheets></workbook>")
        rels = "".join(f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml"/>'
                       for i in range(1, len(tabs) + 1))
        z.writestr("xl/_rels/workbook.xml.rels",
                   f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{rels}</Relationships>')
        for i, (_, rows) in enumerate(tabs, 1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", sheet_xml(rows))
    return buf.getvalue()


HEAD = ["No", "KODE PELABUHAN", "NAMA PELAPOR", "KATEGORI", "SUB KATEGORI", "STATUS",
        "PERMASALAHAN", "TINDAK LANJUT", "HASIL", "PETUGAS"]
XLSX = make_xlsx([
    ("FULL DATA JANUARI", [HEAD[1:], ["IDX", "Budi +62 811", "K", "K", "MEDIUM", "double billing", "x", "DONE"]]),
    ("05.01.2026", [HEAD, ["", "IDWED", "Ardh +62 821", "KONSULTASI", "KONSULTASI", "MEDIUM",
                           "double billing", "bayarkan salah satu saja", "DONE", "ARIF"],
                    ["", "IDLUK", "Bumi +62 822", "KONSULTASI", "KONSULTASI", "MEDIUM",
                     "reset akun petugas", "NIP disesuaikan", "DONE", "ARIF"],
                    ["", "", "", "", "", "", "", "", "", ""]]),
])


class TestKB(unittest.TestCase):
    def setUp(self):
        self.c = db.connect(":memory:")

    def test_sheet_id(self):
        self.assertEqual(kb.sheet_id(
            "https://docs.google.com/spreadsheets/u/0/d/1YRc6S8u1-ezIo00rAEle_5EkUyYiCTPdCfjpHTCBom8/edit?x=1"),
            "1YRc6S8u1-ezIo00rAEle_5EkUyYiCTPdCfjpHTCBom8")
        with self.assertRaises(ValueError):
            kb.sheet_id("https://contoh.com")

    def test_records_tab_harian_saja_tanpa_pelapor(self):
        recs = kb.records(kb.parse_xlsx(XLSX))
        self.assertEqual(len(recs), 2)  # tab FULL DATA dilewati, baris kosong dibuang
        self.assertEqual(recs[0]["tanggal"], "2026-01-05")
        self.assertEqual(recs[0]["tindak_lanjut"], "bayarkan salah satu saja")
        self.assertNotIn("+62", repr(recs))

    def test_sync_dan_cari(self):
        res = kb.sync(self.c, ["1QsMBN1cp1VE5hVFp0qjLgDesZl6ciZnYSiJlHB0l7zM"], NOW,
                      fetch=lambda sid: XLSX)
        self.assertEqual(list(res.values()), ["2 kasus"])
        hits = kb.search(self.c, "@kudeng pak ada double billing nih gimana?")
        self.assertEqual(hits[0]["permasalahan"], "double billing")
        # sinkron ulang mengganti, bukan menambah
        kb.sync(self.c, ["1QsMBN1cp1VE5hVFp0qjLgDesZl6ciZnYSiJlHB0l7zM"], NOW, fetch=lambda sid: XLSX)
        self.assertEqual(self.c.execute("SELECT COUNT(*) FROM kb_piket").fetchone()[0], 2)
        self.assertEqual(len(kb.search(self.c, "billing")), 1)
        self.assertEqual(kb.search(self.c, "ok pak"), [])

    def test_sheet_gagal_data_lama_tetap(self):
        sid = "1QsMBN1cp1VE5hVFp0qjLgDesZl6ciZnYSiJlHB0l7zM"
        kb.sync(self.c, [sid], NOW, fetch=lambda s: XLSX)

        def boom(s):
            raise PermissionError("sheet privat")
        res = kb.sync(self.c, [sid], NOW, fetch=boom)
        self.assertTrue(res[sid].startswith("gagal"))
        self.assertEqual(len(kb.search(self.c, "reset akun")), 1)


if __name__ == "__main__":
    unittest.main()


class TestTabDate(unittest.TestCase):
    def test_format(self):
        for name, want in [("05.01.2026", "2026-01-05"), ("05012026", "2026-01-05"),
                           ("110826", "2026-08-11"), ("5-1-26", "2026-01-05"),
                           ("ALL DATA JUNI", None), ("31.02.2026", None)]:
            self.assertEqual(kb.tab_date(name), want, name)


class TestServiceAccount(unittest.TestCase):
    def test_token_dan_export(self):
        import json
        import os
        import tempfile
        from unittest import mock

        import jwt
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption()).decode()
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "sa.json")
            with open(path, "w") as f:
                json.dump({"client_email": "bot@x.iam.gserviceaccount.com", "private_key": pem,
                           "token_uri": "https://oauth2.googleapis.com/token"}, f)
            calls = []

            class Resp(io.BytesIO):
                def __enter__(self):
                    return self

                def __exit__(self, *a):
                    return False

            def fake_urlopen(req, timeout=None):
                calls.append(req)
                if req.full_url.endswith("/token"):
                    claims = jwt.decode(dict(p.split("=", 1) for p in req.data.decode().split("&"))
                                        ["assertion"], key.public_key(), algorithms=["RS256"],
                                        audience="https://oauth2.googleapis.com/token")
                    self.assertIn("drive.readonly", claims["scope"])
                    return Resp(json.dumps({"access_token": "tok", "expires_in": 3600}).encode())
                self.assertEqual(req.headers["Authorization"], "Bearer tok")
                if "fields=mimeType" in req.full_url:
                    return Resp(b'{"mimeType": "application/vnd.google-apps.spreadsheet"}')
                self.assertIn("/export?mimeType=", req.full_url)
                return Resp(XLSX)

            with mock.patch("urllib.request.urlopen", fake_urlopen):
                c = db.connect(":memory:")
                res = kb.sync(c, ["1QsMBN1cp1VE5hVFp0qjLgDesZl6ciZnYSiJlHB0l7zM"] * 2, NOW,
                              fetch=kb.fetcher(path))
            self.assertEqual(list(res.values()), ["2 kasus"])
            self.assertEqual(sum(r.full_url.endswith("/token") for r in calls), 1)  # token di-cache


class FakeEmb:
    """Embedder palsu: 'ganda' dan 'double' dianggap sama maknanya."""
    import numpy as np

    def encode(self, texts):
        np = self.np
        out = np.zeros((len(texts), 4), dtype=np.float32)
        for i, t in enumerate(texts):
            t = t.casefold()
            out[i] = [("double" in t or "ganda" in t), ("akun" in t or "reset" in t), 0.1, 0]
            out[i] /= np.linalg.norm(out[i])
        return out


class TestHybrid(unittest.TestCase):
    def test_makna_tanpa_kata_sama(self):
        c = db.connect(":memory:")
        kb.sync(c, ["1QsMBN1cp1VE5hVFp0qjLgDesZl6ciZnYSiJlHB0l7zM"], NOW, fetch=lambda s: XLSX)
        self.assertEqual(kb.search(c, "pembayaran rangkap"), [])  # BM25 saja: tidak ketemu
        hits = kb.search(c, "tolong reset akun saya", emb=FakeEmb())
        self.assertEqual(hits[0]["permasalahan"], "reset akun petugas")
        self.assertGreater(hits[0]["cos"], 0.9)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM kb_vec").fetchone()[0], 2)
        # sinkron ulang membuang vektor lama
        kb.sync(c, ["1QsMBN1cp1VE5hVFp0qjLgDesZl6ciZnYSiJlHB0l7zM"], NOW, fetch=lambda s: XLSX)
        kb.search(c, "billing ganda", emb=FakeEmb())
        self.assertEqual(c.execute("SELECT COUNT(*) FROM kb_vec").fetchone()[0], 2)

    def test_sinonim(self):
        self.assertIn("double", kb.expand("tagihan dobel"))
