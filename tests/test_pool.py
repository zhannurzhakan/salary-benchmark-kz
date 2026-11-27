import copy
import io
import json
import sys
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sbench import config, db, stats, tax
from sbench.pool import aggregate as agg, ingest, mapping, orgs, report, template, validate
from sbench.xlsx import read_xlsx

CFG = config.load()
TODAY, EFF = date(2026, 11, 21), date(2026, 10, 1)
HEAD = "title;headcount;salary;range_min;range_max;gross\n"


def new_db():
    d = tempfile.TemporaryDirectory()
    return d, db.connect(Path(d.name) / "t.db")


def make_org(con, code, status="approved", industry="Финансы и страхование", region="г. Астана"):
    return orgs.create_org(con, code=code, industry=industry, region=region, size_band="51–250", status=status)


def upload(con, org, body, eff=EFF, gross=None, head=HEAD):
    return ingest.import_bytes(CFG, con, org, (head + body).encode("utf-8"), "f.csv", eff, gross, TODAY)


def make_xlsx(rows, extra=None):
    cells = lambda r: "".join(f'<c r="{chr(65 + j)}{r}" t="inlineStr"><is><t>{v}</t></is></c>' if isinstance(v, str)
                              else f'<c r="{chr(65 + j)}{r}"><v>{v}</v></c>' for j, v in enumerate(rows[r - 1]))
    sheet = '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>' + "".join(
        f'<row r="{i}">{cells(i)}</row>' for i in range(1, len(rows) + 1)) + "</sheetData></worksheet>"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml", '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                   'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                   '<sheet name="S" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml", sheet)
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return buf.getvalue()


class StatsHelpers(unittest.TestCase):
    def test_weighted_equals_plain_for_equal_weights(self):
        v = [3, 1, 4, 1, 5, 9, 2, 6]
        for p in (10, 25, 50, 75, 90):
            self.assertAlmostEqual(stats.weighted_percentile(v, [1] * len(v), p), stats.percentile(sorted(v), p))

    def test_weighted_equals_expanded_sample(self):
        v, w = [100, 200, 900], [3, 5, 2]
        expanded = sorted([100] * 3 + [200] * 5 + [900] * 2)
        for p in (25, 50, 75):
            self.assertAlmostEqual(stats.weighted_percentile(v, w, p), stats.percentile(expanded, p))

    def test_cap_weights(self):
        c = stats.cap_weights([100, 1, 1, 1, 1], 0.25)
        self.assertAlmostEqual(max(c) / sum(c), 0.25)
        self.assertEqual(stats.cap_weights([5, 5, 5], 0.25), None)          # fewer than 1/0.25 organisations
        self.assertEqual(stats.cap_weights([1, 1, 1, 1], 0.25), [1.0] * 4)   # already within the cap


class Validation(unittest.TestCase):
    def setUp(self):
        self.d, self.con = new_db()
        make_org(self.con, "A")

    def tearDown(self):
        self.d.cleanup()

    def test_template_roundtrip_and_example_rows_rejected(self):
        rows, err = template.parse_upload(template.template_csv().encode("utf-8"), "t.csv")
        self.assertEqual((len(rows), err), (2, []))
        _, errors, _ = validate.validate_rows(rows, CFG, EFF, None, TODAY)
        self.assertTrue(any("пример" in e["msg"] for e in errors))

    def test_gross_net_must_be_stated(self):
        r = upload(self.con, "A", "Юрисконсульт;1;400000;;;\n")
        self.assertFalse(r["ok"])
        self.assertTrue(any(e["field"] == "gross" for e in r["errors"]))
        self.assertTrue(upload(self.con, "A", "Юрисконсульт;1;400000;;;\n", gross=True)["ok"])

    def test_row_errors_reported_with_row_numbers(self):
        r = upload(self.con, "A", "Юрисконсульт;1;50000;;;gross\n;1;400000;;;gross\nБухгалтер;1;;900000;700000;gross\n"
                                  "Аудитор;0;400000;;;gross\nПовар;1;400000;600000;;gross\n")
        self.assertFalse(r["ok"])
        self.assertEqual({e["row"] for e in r["errors"]}, {2, 3, 4, 5, 6})
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM pool_rows").fetchone()[0], 0)    # all-or-nothing

    def test_below_minimum_wage_and_bounds(self):
        _, errors, _ = validate.validate_rows([{"_row": 2, "title": "X", "salary": "80000", "gross": "1"}], CFG, EFF, None, TODAY)
        self.assertTrue(any("минимальной" in e["msg"] for e in errors))
        _, errors, _ = validate.validate_rows([{"_row": 2, "title": "X", "salary": "99999999", "gross": "1"}], CFG, EFF, None, TODAY)
        self.assertTrue(errors)

    def test_effective_date_rules(self):
        self.assertFalse(upload(self.con, "A", "Юрисконсульт;1;400000;;;gross\n", eff=date(2026, 12, 1))["ok"])
        self.assertFalse(upload(self.con, "A", "Юрисконсульт;1;400000;;;gross\n", eff=date(2024, 1, 1))["ok"])

    def test_net_is_grossed_up_for_salary_and_range(self):
        r = upload(self.con, "A", "Юрисконсульт;1;450000;400000;500000;net\n")
        self.assertTrue(r["ok"])
        row = self.con.execute("SELECT * FROM pool_rows").fetchone()
        t = tax.params(CFG)
        self.assertAlmostEqual(tax.net_from_gross(row["kzt_salary"], t), 450000, delta=1)
        self.assertAlmostEqual(tax.net_from_gross(row["kzt_min"], t), 400000, delta=1)
        self.assertAlmostEqual(tax.net_from_gross(row["kzt_max"], t), 500000, delta=1)
        self.assertEqual(row["kind"], "both")

    def test_kinds_salary_only_range_only_both(self):
        upload(self.con, "A", "Юрисконсульт;2;400000;;;gross\nАудитор;1;;300000;500000;gross\nБухгалтер;1;420000;380000;520000;gross\n")
        kinds = {r["title_raw"]: r["kind"] for r in self.con.execute("SELECT * FROM pool_rows")}
        self.assertEqual(kinds, {"Юрисконсульт": "salary", "Аудитор": "range", "Бухгалтер": "both"})

    def test_warnings_do_not_block(self):
        r = upload(self.con, "A", "Бухгалтер;1;900000;380000;520000;gross\nБухгалтер;1;900000;380000;520000;gross\n")
        self.assertTrue(r["ok"])
        msgs = " ".join(w["msg"] for w in r["warnings"])
        self.assertIn("вне собственной вилки", msgs)
        self.assertIn("повторяет", msgs)

    def test_duplicate_file_refused_and_allowed_after_revoke(self):
        body = "Юрисконсульт;1;400000;;;gross\n"
        first = upload(self.con, "A", body)
        self.assertTrue(first["ok"])
        self.assertFalse(upload(self.con, "A", body)["ok"])
        ingest.revoke_submission(self.con, first["submission_id"])
        self.assertTrue(upload(self.con, "A", body)["ok"])

    def test_xlsx_upload(self):
        data = make_xlsx([["title", "headcount", "salary", "gross"], ["Юрисконсульт", 3, 410000, "gross"]])
        r = ingest.import_bytes(CFG, self.con, "A", data, "f.xlsx", EFF, None, TODAY)
        self.assertTrue(r["ok"], r["errors"])
        self.assertEqual(self.con.execute("SELECT kzt_salary, headcount FROM pool_rows").fetchone()[:], (410000.0, 3))

    def test_hostile_xlsx_rejected(self):
        bomb = make_xlsx([["title"], ["x"]], extra={"xl/junk.bin": b"\0" * 70_000_000})
        self.assertLess(len(bomb), 1_000_000)                                  # tiny on the wire, 70 MB unpacked
        r = ingest.import_bytes(CFG, self.con, "A", bomb, "b.xlsx", EFF, True, TODAY)
        self.assertFalse(r["ok"])
        evil = make_xlsx([["title"], ["x"]], extra={"xl/sharedStrings.xml": '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><sst/>'})
        with self.assertRaises(ValueError):
            read_xlsx(io.BytesIO(evil))
        self.assertFalse(ingest.import_bytes(CFG, self.con, "A", evil, "e.xlsx", EFF, True, TODAY)["ok"])


class Mapping(unittest.TestCase):
    def setUp(self):
        self.d, self.con = new_db()
        make_org(self.con, "A")

    def tearDown(self):
        self.d.cleanup()

    def test_status_ladder_and_confirm_persists(self):
        r = upload(self.con, "A", "Юрисконсульт;1;400000;;;gross\nДежурный по станции;1;300000;;;gross\n")
        self.assertEqual(r["by_status"].get("auto"), 1)
        self.assertEqual(r["by_status"].get("unmapped"), 1)
        pend = mapping.pending(self.con, "A")
        self.assertEqual([p["title_norm"] for p in pend], ["дежурный по станции"])
        self.assertEqual(mapping.confirm(self.con, "A", "дежурный по станции", "Диспетчер"), 1)
        row = self.con.execute("SELECT role, map_status FROM pool_rows WHERE title_norm='дежурный по станции'").fetchone()
        self.assertEqual((row["role"], row["map_status"]), ("Диспетчер", "confirmed"))
        # remembered for the next upload; a later "build" never rewrites it
        upload(self.con, "A", "Дежурный по станции;1;310000;;;gross\n")
        self.assertEqual(self.con.execute("SELECT map_status FROM pool_rows WHERE kzt_salary=310000").fetchone()[0], "confirmed")
        with self.assertRaises(ValueError):
            mapping.confirm(self.con, "A", "x", "Нет такой роли")


def seeded(salaries, role_title="Юрисконсульт", hc=None):
    """One approved org per entry of `salaries`; each uploads one row (or a list of rows) of the same position."""
    d, con = new_db()
    for i, s in enumerate(salaries):
        code = f"T{i}"
        make_org(con, code)
        rows = s if isinstance(s, list) else [s]
        body = "".join(f"{role_title};{(hc or [1] * len(salaries))[i] if not isinstance(s, list) else 1};{v};;;gross\n" for v in rows)
        assert upload(con, code, body)["ok"]
    return d, con


class Aggregation(unittest.TestCase):
    def cell(self, cells, dim="role", metric="salary"):
        return next(c for c in cells if c["dim"] == dim and c["metric"] == metric)

    def test_four_orgs_withheld_five_published(self):
        d, con = seeded([300000, 350000, 400000, 450000])
        c = self.cell(agg.aggregate(con, CFG, TODAY))
        self.assertFalse(c["published"])
        self.assertIsNone(c["median"])
        self.assertIn("нужно ещё 1", c["reason"])
        d.cleanup()
        d, con = seeded([300000, 350000, 400000, 450000, 500000])
        c = self.cell(agg.aggregate(con, CFG, TODAY))
        self.assertTrue(c["published"])
        self.assertEqual((c["p25"], c["median"], c["p75"], c["n_orgs"]), (350000, 400000, 450000, 5))
        d.cleanup()

    def test_many_rows_do_not_outweigh_an_organisation(self):
        d, con = seeded([[300000] * 50, 350000, 400000, 450000, 500000])
        c = self.cell(agg.aggregate(con, CFG, TODAY))
        self.assertEqual((c["median"], c["n_orgs"], c["n_people"]), (400000, 5, 54))
        d.cleanup()

    def test_one_org_with_many_rows_is_still_one_org(self):
        d, con = seeded([[300000] * 20, [310000] * 20, [320000] * 20])
        self.assertFalse(self.cell(agg.aggregate(con, CFG, TODAY))["published"])         # 60 rows but only 3 organisations
        d.cleanup()

    def test_headcount_weighted_median_inside_an_organisation(self):
        d, con = new_db()
        make_org(con, "A")
        upload(con, "A", "Юрисконсульт;9;300000;;;gross\nЮрисконсульт;1;900000;;;gross\n")
        row = agg.aggregate(con, CFG, TODAY)[0]
        self.assertEqual(row["n_orgs"], 1)
        d.cleanup()

    def test_incumbent_weighting_caps_dominant_org(self):
        cfg = copy.deepcopy(CFG)
        cfg["pool"]["weighting"] = "incumbents"
        d, con = seeded([200000, 400000, 410000, 420000, 430000], hc=[1000, 1, 1, 1, 1])
        c = self.cell(agg.aggregate(con, cfg, TODAY))
        self.assertTrue(c["published"])
        self.assertLessEqual(c["max_share"], 0.25 + 1e-6)
        self.assertGreater(c["median"], 300000)                       # uncapped, the 1000-person org would pull it to 200 000
        d.cleanup()

    def test_review_mappings_excluded_unless_enabled(self):
        d, con = seeded([300000, 350000, 400000, 450000, 500000], role_title="HR Business Partner")
        self.assertEqual(con.execute("SELECT DISTINCT map_status FROM pool_rows").fetchone()[0], "review")
        self.assertEqual([c for c in agg.aggregate(con, CFG, TODAY) if c["dim"] == "role"], [])
        cfg = copy.deepcopy(CFG)
        cfg["pool"]["use_review_mappings"] = True
        self.assertTrue(self.cell(agg.aggregate(con, cfg, TODAY))["published"])
        d.cleanup()

    def test_only_approved_orgs_and_latest_snapshot_count(self):
        d, con = seeded([300000, 350000, 400000, 450000, 500000])
        orgs.set_status(con, "T0", "suspended")
        self.assertFalse(self.cell(agg.aggregate(con, CFG, TODAY))["published"])           # 4 left
        orgs.set_status(con, "T0", "approved")
        upload(con, "T0", "Юрисконсульт;1;999000;;;gross\n", eff=date(2026, 11, 1))          # newer snapshot replaces the older one
        c = self.cell(agg.aggregate(con, CFG, TODAY))
        # T0's newer 999 000 replaces its older 300 000 (not added next to it): [350, 400, 450, 500, 999] thousand
        self.assertEqual((c["n_orgs"], c["median"], c["p75"]), (5, 450000, 500000))
        d.cleanup()

    def test_ranges_aggregate_separately(self):
        d, con = new_db()
        for i in range(5):
            make_org(con, f"R{i}")
            upload(con, f"R{i}", f"Юрисконсульт;1;;{300000 + i * 10000};{500000 + i * 10000};gross\n")
        c = self.cell(agg.aggregate(con, CFG, TODAY), metric="range")
        self.assertEqual((c["range_min"], c["range_max"], c["median"]), (320000, 520000, 420000))
        self.assertAlmostEqual(c["width_pct"], 62.5, delta=5)
        self.assertFalse(any(x["metric"] == "salary" for x in agg.aggregate(con, CFG, TODAY)))
        d.cleanup()

    def test_age_factor(self):
        idx = {20254: 400.0, 20261: 410.0, 20262: 440.0}
        f, ok = agg.age_factor(idx, date(2025, 11, 1), date(2026, 5, 1))
        self.assertTrue(ok)
        self.assertAlmostEqual(f, 1.1)
        self.assertEqual(agg.age_factor(idx, date(2025, 11, 1), date(2027, 1, 1)), (1.0, False))     # no data for the target quarter

    def test_national_index_needs_four_consecutive_quarters(self):
        d, con = new_db()
        for q, v in ((1, 100), (2, 110), (3, 120), (4, 130)):
            con.execute("INSERT INTO official_wages(source,dataset,year,quarter,metric,value) VALUES ('t','national_period',2025,?,'avg',?)", (q, v))
        con.execute("INSERT INTO official_wages(source,dataset,year,quarter,metric,value) VALUES ('t','national_period',2026,2,'avg',200)")
        idx = agg.national_index(con)
        self.assertEqual(idx, {20254: 115.0})                                      # 2026 Q2 skipped: Q1 is missing
        d.cleanup()


class Reports(unittest.TestCase):
    def test_public_output_has_no_org_codes_or_rows(self):
        d, con = seeded([300000, 350000, 400000, 450000, 500000])
        make_org(con, "SECRET-ORG")
        upload(con, "SECRET-ORG", "Юрисконсульт;1;123456;;;gross\n")
        pub = report.public_cells(agg.aggregate(con, CFG, TODAY))
        blob = json.dumps(pub, ensure_ascii=False)
        for needle in ("T0", "T4", "SECRET", "123456", "ORG-"):
            self.assertNotIn(needle, blob)
        self.assertTrue(pub and all("reason" not in c and "published" not in c for c in pub))
        with tempfile.TemporaryDirectory() as out:
            report.write_aggregates(agg.aggregate(con, CFG, TODAY), Path(out) / "a.csv", Path(out) / "a.json")
            self.assertNotIn("SECRET", (Path(out) / "a.csv").read_text(encoding="utf-8-sig"))
        d.cleanup()

    def test_org_report_cr_and_fallback(self):
        d, con = seeded([300000, 350000, 400000, 450000, 500000])
        make_org(con, "ME")
        upload(con, "ME", "Юрисконсульт;1;440000;400000;600000;gross\nДежурный по станции;1;300000;;;gross\n")
        rows = {r["title"]: r for r in report.org_report(con, CFG, "ME", today=TODAY)}
        j = rows["Юрисконсульт"]
        self.assertEqual(j["market_p50"], 420000)               # the organisation's own 440 000 is part of the pool: 6 orgs
        self.assertAlmostEqual(j["cr_market"], 440000 / 420000, places=3)
        self.assertAlmostEqual(j["position_in_range"], 0.2)
        self.assertIn("пул", j["market_source"])
        self.assertIsNone(rows["Дежурный по станции"]["market_p50"])                 # unmapped: no market claimed
        d.cleanup()

    def test_report_csv_neutralises_formulas(self):
        csv_text = report.report_csv([{"title": "=HYPERLINK(\"http://x\")", "salary": 400000.0}])
        self.assertIn("'=HYPERLINK", csv_text)
        self.assertNotIn(";=HYPERLINK", csv_text)


if __name__ == "__main__":
    unittest.main()
