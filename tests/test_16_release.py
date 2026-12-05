import unittest
from pathlib import Path
from aegis.web import create_app

class Release(unittest.TestCase):
    def test_built_assets_and_routes(self):
        static=Path(__file__).resolve().parents[1]/"aegis"/"static"
        self.assertTrue((static/"app.js").stat().st_size>10000)
        self.assertTrue({"/","/health","/api/v1/market"} <= {r.path for r in create_app().routes})
