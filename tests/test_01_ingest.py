import tempfile
import unittest
from aegis.ingest import ingest, quotes


class Acquisition(unittest.TestCase):
    def test_source_formats_and_immutable_import(self):
        raw = b"ISIN,TIMESTAMP,CLOSE\nDEMO,03-Jan-2024,147.51"
        self.assertEqual(list(quotes("nse", raw))[0][2], 14751)
        self.assertEqual(list(quotes("amfi", b"123;a;b;fund;12.5;03-Jan-2024"))[0][2], 1250)
        with tempfile.TemporaryDirectory() as root:
            path = ingest(root, "nse", raw, "fixture", "test only")
            first = path.read_bytes()
            self.assertEqual(first, ingest(root, "nse", raw, "fixture", "test only").read_bytes())
            with self.assertRaises(ValueError):
                ingest(root, "nse", raw, "fixture", "")
