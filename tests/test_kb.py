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
