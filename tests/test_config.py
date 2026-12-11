import os
import tempfile
import unittest

from wa_agent import config


class TestPaths(unittest.TestCase):
    def test_relatif_dari_folder_config(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "config.toml")
            with open(p, "w") as f:
                f.write('[browser]\nprofile_dir = "data/profile"\n'
                        '[storage]\ndb_path = "data/wa.db"\n'
                        '[collector]\ngroups = ["Grup A"]\n')
            cwd = os.getcwd()
            os.chdir(tempfile.gettempdir())  # dijalankan dari folder lain
            try:
                cfg = config.load(p)
            finally:
                os.chdir(cwd)
            self.assertEqual(cfg.db_path, os.path.join(d, "data", "wa.db"))
            self.assertEqual(cfg.profile_dir, os.path.join(d, "data", "profile"))
            self.assertEqual(cfg.qr_path, "/var/lib/wa-agent/qr.png")


if __name__ == "__main__":
    unittest.main()
