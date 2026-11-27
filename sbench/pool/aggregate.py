"""Pool statistics. The unit of analysis is the ORGANISATION, not the row:

1. each organisation is reduced to ONE value per cell (headcount-weighted median of salaries; medians of range min/mid/max);
2. percentiles are taken across organisations;
3. a cell is published only when >= pool.min_orgs organisations contribute (and, with weighting="incumbents",
   after capping any organisation at pool.max_org_share). Otherwise numbers are withheld.

Only a FIXED set of dimensions is produced, so a participant cannot be recovered by subtracting filtered views.
Each organisation contributes its latest snapshot date only (older uploads are history, never double counted)."""
from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import date

from .. import stats
from .validate import add_months

DIMS = [("role", ("role",)), ("role_level", ("role", "level")), ("area", ("area",)), ("area_level", ("area", "level")),
        ("role_industry", ("role", "industry")), ("role_region", ("role", "region"))]
KEYS = ("role", "area", "level", "industry", "region")


def _quarter(d: date) -> int:
    return d.year * 10 + (d.month - 1) // 3 + 1


def _prev_q(q: int) -> int:
    return (q // 10 - 1) * 10 + 4 if q % 10 == 1 else q - 1


def national_index(con) -> dict:
    """{year*10+quarter: trailing 4-quarter mean of the national average wage} (removes the Q4 bonus seasonality).
    Only windows of four consecutive quarters are produced."""
    series = {r["year"] * 10 + r["quarter"]: r["value"] for r in con.execute(
        "SELECT year, quarter, value FROM official_wages WHERE dataset='national_period' AND metric='avg' AND quarter>0")}
    out = {}
    for q in series:
        window = [q]
        for _ in range(3):
            window.append(_prev_q(window[-1]))
        if all(w in series for w in window):
            out[q] = sum(series[w] for w in window) / 4
    return out


def age_factor(index: dict, obs: date, ref: date):
    """Wage-index factor bringing a value observed at `obs` to the level of `ref`. -> (factor, applied)."""
    a, b = index.get(_quarter(obs)), index.get(_quarter(ref))
    if a and b:
        return b / a, True
    return 1.0, False


def _mad_outliers(values) -> int:
    if len(values) < 5:
        return 0
    med = statistics.median(values)
    mad = statistics.median(abs(v - med) for v in values)
    return sum(1 for v in values if mad and abs(v - med) > 3 * 1.4826 * mad)


def _publish(per_org, P):
    """per_org: [(value, weight)] -> (ok, reason, values, weights, max_share)."""
    n = len(per_org)
    values = [v for v, _ in per_org]
    weights = [w for _, w in per_org]
    if n < P["min_orgs"]:
        return False, f"нужно ещё {P['min_orgs'] - n} орг.", values, weights, None
    if P["weighting"] == "incumbents":
        capped = stats.cap_weights(weights, P["max_org_share"])
        if capped is None:
            return False, "слишком мало организаций для ограничения доли", values, weights, None
        return True, None, values, capped, max(capped) / sum(capped)
    return True, None, values, [1.0] * n, 1.0 / n


def _pct(values, weights, p, P):
    if P["weighting"] == "incumbents":
        return stats.weighted_percentile(values, weights, p)
    return stats.percentile(sorted(values), p)


def aggregate(con, cfg, today: date | None = None) -> list[dict]:
    P = cfg["pool"]
    today = today or date.today()
    cutoff = add_months(today, -P["max_age_months"]).isoformat()
    orgs = {r["code"]: dict(r) for r in con.execute("SELECT * FROM orgs WHERE status='approved'")}
    snap = {r["org_code"]: r["d"] for r in con.execute(
        "SELECT org_code, MAX(effective_date) AS d FROM submissions WHERE status='active' AND effective_date>=? GROUP BY org_code",
        (cutoff,))}
    statuses = ("confirmed", "auto") + (("review",) if P["use_review_mappings"] else ())
    idx, ref = {}, None
    if P.get("age_to"):
        idx = national_index(con)
        ref = date.fromisoformat(P["age_to"]) if P["age_to"] != "latest" else None
        if ref is None and idx:
            q = max(idx)
            ref = date(q // 10, (q % 10) * 3, 1)

    groups = defaultdict(lambda: defaultdict(list))        # (dim, key tuple) -> org -> rows
    for r in con.execute(
            "SELECT r.* FROM pool_rows r JOIN submissions s ON s.id=r.submission_id WHERE s.status='active' AND r.role IS NOT NULL"):
        if r["map_status"] not in statuses or r["org_code"] not in orgs or snap.get(r["org_code"]) != r["effective_date"]:
            continue
        o = orgs[r["org_code"]]
        f = 1.0
        if ref and idx:
            f, _ = age_factor(idx, date.fromisoformat(r["effective_date"]), ref)
        row = {"role": r["role"], "area": r["category"], "level": r["level"], "industry": o["industry"], "region": o["region"],
               "hc": r["headcount"], "sal": r["kzt_salary"] * f if r["kzt_salary"] is not None else None,
               "min": r["kzt_min"] * f if r["kzt_min"] is not None else None,
               "max": r["kzt_max"] * f if r["kzt_max"] is not None else None,
               "mid": r["kzt_mid"] * f if r["kzt_mid"] is not None else None}
        for dim, fields in DIMS:
            groups[(dim, tuple(row[x] for x in fields))][r["org_code"]].append(row)

    fields_of = dict(DIMS)
    cells = []
    for (dim, key), by_org in groups.items():
        meta = {k: None for k in KEYS}
        meta.update(zip(fields_of[dim], key))
        # --- salary metric
        per_org = []
        for rows in by_org.values():
            sal = [(x["sal"], x["hc"]) for x in rows if x["sal"] is not None]
            if sal:
                per_org.append((stats.weighted_percentile([v for v, _ in sal], [w for _, w in sal], 50), sum(w for _, w in sal)))
        if per_org:
            ok, reason, vals, wts, share = _publish(per_org, P)
            c = {"dim": dim, **meta, "metric": "salary", "n_orgs": len(per_org), "n_people": int(sum(w for _, w in per_org)),
                 "published": ok, "reason": reason, "p25": None, "median": None, "p75": None,
                 "range_min": None, "range_max": None, "width_pct": None, "outliers": None, "max_share": None}
            if ok:
                c.update(p25=round(_pct(vals, wts, 25, P)), median=round(_pct(vals, wts, 50, P)), p75=round(_pct(vals, wts, 75, P)),
                         outliers=_mad_outliers(vals), max_share=round(share, 3))
            cells.append(c)
        # --- range metric
        rng = []
        for rows in by_org.values():
            rr = [x for x in rows if x["min"] is not None and x["max"] is not None]
            if rr:
                mids = [x["mid"] if x["mid"] is not None else (x["min"] + x["max"]) / 2 for x in rr]
                rng.append({"mid": statistics.median(mids), "min": statistics.median(x["min"] for x in rr),
                            "max": statistics.median(x["max"] for x in rr),
                            "width": statistics.median((x["max"] - x["min"]) / x["min"] * 100 for x in rr),
                            "w": sum(x["hc"] for x in rr)})
        if rng:
            ok, reason, vals, wts, share = _publish([(o["mid"], o["w"]) for o in rng], P)
            c = {"dim": dim, **meta, "metric": "range", "n_orgs": len(rng), "n_people": int(sum(o["w"] for o in rng)),
                 "published": ok, "reason": reason, "p25": None, "median": None, "p75": None,
                 "range_min": None, "range_max": None, "width_pct": None, "outliers": None, "max_share": None}
            if ok:
                c.update(p25=round(_pct(vals, wts, 25, P)), median=round(_pct(vals, wts, 50, P)), p75=round(_pct(vals, wts, 75, P)),
                         range_min=round(statistics.median(o["min"] for o in rng)), range_max=round(statistics.median(o["max"] for o in rng)),
                         width_pct=round(statistics.median(o["width"] for o in rng), 1), outliers=_mad_outliers(vals),
                         max_share=round(share, 3))
            cells.append(c)
    order = {d: i for i, (d, _) in enumerate(DIMS)}
    cells.sort(key=lambda c: (order[c["dim"]], c["metric"], -c["n_orgs"], str(c["role"] or c["area"])))
    return cells


def pool_health(con, cfg, today: date | None = None) -> dict:
    """Administrator view: how close each role is to publication (includes unpublished cells; never public)."""
    cells = aggregate(con, cfg, today)
    org_counts = {r["status"]: r["n"] for r in con.execute("SELECT status, COUNT(*) AS n FROM orgs GROUP BY status")}
    roles = [c for c in cells if c["dim"] == "role" and c["metric"] == "salary"]
    return {"orgs": org_counts,
            "submissions": con.execute("SELECT COUNT(*) FROM submissions WHERE status='active'").fetchone()[0],
            "rows": con.execute("SELECT COUNT(*) FROM pool_rows").fetchone()[0],
            "roles_published": sum(1 for c in roles if c["published"]), "roles_total": len(roles),
            "closest": sorted((c for c in roles if not c["published"]), key=lambda c: -c["n_orgs"])[:15]}
