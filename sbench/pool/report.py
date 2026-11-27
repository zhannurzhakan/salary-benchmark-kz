"""Outputs of the pool: public aggregates (cells only: no rows, no organisation codes) and a per-organisation report."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from .. import stats
from . import aggregate as agg

AGG_FIELDS = ["dim", "role", "area", "level", "industry", "region", "metric", "n_orgs", "n_people",
              "p25", "median", "p75", "range_min", "range_max", "width_pct"]


def public_cells(cells: list[dict]) -> list[dict]:
    """Only published cells, only public fields. Unpublished cells (and their organisation counts) never leave the server."""
    return [{k: c[k] for k in AGG_FIELDS} for c in cells if c["published"]]


def write_aggregates(cells: list[dict], csv_path=None, json_path=None) -> list[dict]:
    pub = public_cells(cells)
    if csv_path:
        Path(csv_path).parent.mkdir(parents=True, exist_ok=True)
        with open(csv_path, "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.writer(fh, delimiter=";")
            w.writerow(AGG_FIELDS)
            for c in pub:
                w.writerow(["" if c[k] is None else c[k] for k in AGG_FIELDS])
    if json_path:
        Path(json_path).parent.mkdir(parents=True, exist_ok=True)
        Path(json_path).write_text(json.dumps(pub, ensure_ascii=False, indent=1), encoding="utf-8")
    return pub


def official_point(con, role):
    """Fallback reference from the Bureau of National Statistics: national value if published for the role,
    otherwise the plain mean across industries. NOTE: a mean of accrued pay (with bonuses), not a median."""
    if not role:
        return None
    for ds, kind in (("occupation_total", "РК"), ("occupation_industry", "ср. по отраслям")):
        r = con.execute(
            "SELECT year, AVG(value) AS v, COUNT(*) AS n FROM official_wages WHERE dataset=? AND role=? "
            "AND profession<>'Все профессии (в среднем)' AND year=(SELECT MAX(year) FROM official_wages WHERE dataset=? AND role=?)",
            (ds, role, ds, role)).fetchone()
        if r and r["n"]:
            return {"value": r["v"], "year": r["year"], "n": r["n"], "kind": kind}
    return None


def _lookup(index, metric, role, level):
    for dim, key in (("role_level", (role, level)), ("role", (role,))):
        c = index.get((dim, key, metric))
        if c:
            return c, dim
    return None, None


def org_report(con, cfg, org_code: str, cells: list[dict] | None = None, today=None) -> list[dict]:
    """Positions of one organisation (latest snapshot) against the published pool and the official fallback."""
    cells = agg.aggregate(con, cfg, today) if cells is None else cells
    index = {}
    for c in cells:
        if c["published"]:
            key = (c["role"], c["level"]) if c["dim"] == "role_level" else (c["role"],) if c["dim"] == "role" else None
            if key:
                index[(c["dim"], key, c["metric"])] = c
    snap = con.execute("SELECT MAX(effective_date) FROM submissions WHERE org_code=? AND status='active'", (org_code,)).fetchone()[0]
    out = []
    for r in con.execute(
            "SELECT r.* FROM pool_rows r JOIN submissions s ON s.id=r.submission_id WHERE r.org_code=? AND s.status='active' "
            "AND r.effective_date=? ORDER BY r.row_no", (org_code, snap)):
        mk, dim = _lookup(index, "salary", r["role"], r["level"])
        mr, _ = _lookup(index, "range", r["role"], r["level"])
        off = official_point(con, r["role"])
        sal = r["kzt_salary"]
        row = {"title": r["title_raw"], "role": r["role"], "level": r["level"], "grade": r["grade"], "headcount": r["headcount"],
               "map_status": r["map_status"], "salary": sal, "range_min": r["kzt_min"], "range_max": r["kzt_max"],
               "market_p50": mk["median"] if mk else None,
               "market_source": (f"пул ({'роль × уровень' if dim == 'role_level' else 'роль'}), {mk['n_orgs']} орг." if mk else None),
               "market_range_mid": mr["median"] if mr else None,
               "official": round(off["value"]) if off else None,
               "official_note": (f"Бюро нацстатистики, апрель {off['year']}, {off['kind']} (средняя, не медиана)" if off else None)}
        row["cr_market"] = round(stats.compa_ratio(sal, row["market_p50"]), 3) if sal and row["market_p50"] else None
        row["cr_official"] = round(stats.compa_ratio(sal, row["official"]), 3) if sal and row["official"] else None
        pen = stats.range_penetration(sal, r["kzt_min"], r["kzt_max"]) if sal and r["kzt_min"] and r["kzt_max"] else None
        row["position_in_range"] = round(pen, 3) if pen is not None else None
        out.append(row)
    return out


REPORT_FIELDS = ["title", "role", "level", "grade", "headcount", "map_status", "salary", "range_min", "range_max", "market_p50",
                 "market_source", "market_range_mid", "official", "official_note", "cr_market", "cr_official", "position_in_range"]


def report_csv(rows: list[dict]) -> str:
    import io
    out = io.StringIO()
    w = csv.writer(out, delimiter=";", lineterminator="\r\n")
    w.writerow(REPORT_FIELDS)
    for r in rows:
        w.writerow([_safe(r.get(k)) for k in REPORT_FIELDS])
    return "﻿" + out.getvalue()


def _safe(v):
    """Neutralise spreadsheet formulas in text coming from participants (CSV injection)."""
    if v is None:
        return ""
    s = str(v) if not isinstance(v, float) else repr(round(v, 3))
    return "'" + s if s[:1] in "=+-@\t\r" and not _is_number(s) else s


def _is_number(s: str) -> bool:
    try:
        float(s)
        return True
    except ValueError:
        return False
