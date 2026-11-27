"""Title -> role mapping for pool rows, with participant confirmation.

Status ladder: confirmed (participant picked it once; remembered per organisation) > auto (score >= mapper.HIGH)
> review (MED <= score < HIGH: needs a human) > unmapped. Aggregates use confirmed + auto only
(+ review when config pool.use_review_mappings is on). Nothing here is ever overwritten by `build`/`renormalize`."""
from __future__ import annotations

from .. import mapper
from ..normalize import classify_category
from .orgs import now_iso


def resolve(con, org_code: str, title: str, tnorm: str) -> dict:
    row = con.execute("SELECT role, category FROM mappings WHERE org_code=? AND title_norm=?", (org_code, tnorm)).fetchone()
    if row:
        return {"role": row["role"], "category": row["category"], "status": "confirmed", "score": 1.0}
    m = mapper.map_title(title, 1)
    s = m["score"]
    if m["role"] and s >= mapper.HIGH:
        return {"role": m["role"], "category": m["category"], "status": "auto", "score": s}
    if m["role"] and s >= mapper.MED:
        return {"role": m["role"], "category": m["category"], "status": "review", "score": s}
    return {"role": None, "category": classify_category(title), "status": "unmapped", "score": s}


def all_roles() -> list[str]:
    return sorted(mapper.role_home())


def confirm(con, org_code: str, title_norm: str, role: str) -> int:
    """Remember the participant's choice and apply it to every existing row with that title. Returns rows updated."""
    home = mapper.role_home()
    if role not in home:
        raise ValueError(f"неизвестная роль: {role!r}")
    cat = home[role]
    with con:
        con.execute("INSERT OR REPLACE INTO mappings(org_code, title_norm, role, category, confirmed_at) VALUES (?,?,?,?,?)",
                    (org_code, title_norm, role, cat, now_iso()))
        cur = con.execute("UPDATE pool_rows SET role=?, category=?, map_status='confirmed', map_score=1.0 "
                          "WHERE org_code=? AND title_norm=?", (role, cat, org_code, title_norm))
    return cur.rowcount


def pending(con, org_code: str) -> list[dict]:
    """Titles of this organisation that still need a human decision, with candidate roles."""
    rows = con.execute(
        "SELECT title_norm, MIN(title_raw) AS sample, COUNT(*) AS n, SUM(headcount) AS people, MAX(map_score) AS score "
        "FROM pool_rows WHERE org_code=? AND map_status IN ('review','unmapped') GROUP BY title_norm "
        "ORDER BY people DESC, title_norm", (org_code,)).fetchall()
    out = []
    for r in rows:
        m = mapper.map_title(r["sample"], 3)
        cands = ([{"role": m["role"], "score": m["score"]}] if m["role"] else []) + \
                [{"role": a["role"], "score": a["score"]} for a in m["alternatives"]]
        out.append({"title_norm": r["title_norm"], "sample": r["sample"], "n": r["n"], "people": r["people"], "candidates": cands})
    return out
