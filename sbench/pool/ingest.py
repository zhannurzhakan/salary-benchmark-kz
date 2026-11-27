"""Import one participant file: parse -> validate (all-or-nothing) -> map titles -> store in one transaction."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import date
from pathlib import Path

from . import mapping, orgs, template, validate


def import_bytes(cfg, con, org_code: str, data: bytes, filename: str, effective: date,
                 gross: bool | None = None, today: date | None = None) -> dict:
    """-> {'ok', 'errors', 'warnings', 'submission_id', 'n_rows', 'by_status'}. Nothing is stored unless ok."""
    res = {"ok": False, "errors": [], "warnings": [], "submission_id": None, "n_rows": 0, "by_status": {}}
    if not orgs.get_org(con, org_code):
        raise ValueError(f"организация {org_code!r} не найдена")
    sha = hashlib.sha256(data).hexdigest()
    if con.execute("SELECT 1 FROM submissions WHERE org_code=? AND sha256=? AND status='active'", (org_code, sha)).fetchone():
        res["errors"].append({"row": None, "field": "file", "msg": "Этот файл уже загружен"})
        return res
    rows, perr = template.parse_upload(data, filename)
    if perr:
        res["errors"] = perr
        return res
    clean, errors, warns = validate.validate_rows(rows, cfg, effective, gross, today)
    res["warnings"] = warns
    if errors:
        res["errors"] = errors
        return res
    try:
        with con:
            cur = con.execute("INSERT INTO submissions(org_code, sha256, filename, effective_date, uploaded_at, status, n_rows) "
                              "VALUES (?,?,?,?,?,?,?)",
                              (org_code, sha, (filename or "")[:200], effective.isoformat(), orgs.now_iso(), "active", len(clean)))
            sid = cur.lastrowid
            for r in clean:
                m = mapping.resolve(con, org_code, r["title"], r["title_norm"])
                res["by_status"][m["status"]] = res["by_status"].get(m["status"], 0) + 1
                con.execute(
                    "INSERT INTO pool_rows(submission_id, org_code, row_no, title_raw, title_norm, role, category, level, grade, "
                    "headcount, kind, kzt_salary, kzt_min, kzt_mid, kzt_max, bonus_target_pct, allowances, benefits, effective_date, "
                    "map_status, map_score) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (sid, org_code, r["row"], r["title"], r["title_norm"], m["role"], m["category"], r["level"], r["grade"],
                     r["headcount"], r["kind"], r["kzt_salary"], r["kzt_min"], r["kzt_mid"], r["kzt_max"],
                     r["bonus_target_pct"], r["allowances"], json.dumps(r["benefits"], ensure_ascii=False),
                     effective.isoformat(), m["status"], m["score"]))
    except sqlite3.IntegrityError:
        res["errors"].append({"row": None, "field": "file", "msg": "Этот файл уже загружен"})
        return res
    res.update(ok=True, submission_id=sid, n_rows=len(clean))
    return res


def import_file(cfg, con, org_code: str, path, effective: date, gross: bool | None = None) -> dict:
    p = Path(path)
    return import_bytes(cfg, con, org_code, p.read_bytes(), p.name, effective, gross)


def revoke_submission(con, submission_id: int) -> None:
    with con:
        con.execute("UPDATE submissions SET status='revoked' WHERE id=?", (submission_id,))
