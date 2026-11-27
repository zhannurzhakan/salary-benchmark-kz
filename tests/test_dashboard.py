import copy
import json
import re
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sbench import config, db, report
from sbench.pool import aggregate, ingest, orgs
from sbench.pool.report import public_cells


def build_pool(n_orgs, tmp):
    cfg = copy.deepcopy(config.load())
    con = db.connect(Path(tmp) / "pool.db")
    for i in range(n_orgs):
        code = orgs.create_org(con, industry="Финансы и страхование", region="г. Астана", size_band="51–250", status="approved")
        csv = f"title;headcount;salary;gross\nЮрисконсульт;1;{300000 + i * 50000};gross\n"
        assert ingest.import_bytes(cfg, con, code, csv.encode(), "f.csv", date.today(), None)["ok"]
    return cfg, con


def embedded(path):
    html = Path(path).read_text(encoding="utf-8")
    m = re.search(r"const DATA = (\{.*?\});\nconst META", html, re.S)
    return html, json.loads(m.group(1).replace("<\\/", "</"))


class DashboardPool(unittest.TestCase):
    def build(self, n):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        cfg, pcon = build_pool(n, self.tmp.name)
        cells = public_cells(aggregate.aggregate(pcon, cfg))
        out = Path(self.tmp.name) / "d.html"
        report.build(cfg, db.connect(Path(self.tmp.name) / "main.db"), out, demo=True, pool=cells)
        return embedded(out)

    def test_published_cells_are_embedded_without_org_codes(self):
        html, data = self.build(5)
        self.assertEqual(data["pool"]["min_orgs"], 5)
        f = data["pool"]["fields"]
        cells = [dict(zip(f, r)) for r in data["pool"]["cells"]]
        role = [c for c in cells if c["dim"] == "role" and c["metric"] == "salary"][0]
        self.assertEqual((role["role"], role["n_orgs"], role["median"]), ("Юрисконсульт", 5, 400000))
        self.assertNotIn("ORG-", html)
        self.assertNotIn("published", json.dumps(data["pool"]))

    def test_below_threshold_nothing_is_embedded(self):
        _, data = self.build(4)
        self.assertEqual(data["pool"]["cells"], [])

    def test_unpublished_cell_cannot_leak_even_if_passed(self):
        cfg = config.load()
        leaked = [{"dim": "role", "role": "X", "area": None, "level": None, "industry": None, "region": None, "metric": "salary",
                   "n_orgs": 2, "n_people": 2, "p25": 1, "median": 2, "p75": 3, "range_min": None, "range_max": None, "width_pct": None}]
        self.assertEqual(report._pool_payload(cfg, leaked)["cells"], [])

    def test_without_pool_flag_payload_has_none(self):
        with tempfile.TemporaryDirectory() as t:
            out = Path(t) / "d.html"
            report.build(config.load(), db.connect(Path(t) / "m.db"), out, demo=True)
            _, data = embedded(out)
            self.assertIsNone(data["pool"])


if __name__ == "__main__":
    unittest.main()
