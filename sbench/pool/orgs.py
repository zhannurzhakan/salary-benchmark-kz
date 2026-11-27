"""Participant organisations. The public record carries only an opaque code + coarse profile;
legal name / BIN / contact go to `orgs_private` (administrator only)."""
from __future__ import annotations

import secrets
from datetime import datetime, timezone

from .. import taxonomy

SIZE_BANDS = ["1–50", "51–250", "251–1000", "более 1000"]
STATUSES = ("pending", "approved", "suspended")
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def new_code(con) -> str:
    while True:
        code = "ORG-" + "".join(secrets.choice(_ALPHABET) for _ in range(6))
        if not con.execute("SELECT 1 FROM orgs WHERE code=?", (code,)).fetchone():
            return code


def clean_industry(name: str) -> str:
    if name in taxonomy.INDUSTRIES:
        return name
    ind = taxonomy.norm_industry(name)
    if ind == "Не указано":
        raise ValueError(f"неизвестная отрасль: {name!r}")
    return ind


def clean_region(name: str) -> str:
    reg = taxonomy.norm_region(name)
    if reg == "Не указано":
        raise ValueError(f"неизвестный регион: {name!r}")
    return reg


def create_org(con, *, industry, region, size_band, code=None, status="pending",
               legal_name=None, bin=None, contact=None, commit=True) -> str:
    """commit=False lets the caller (registration) put the organisation and its user into one transaction."""
    if size_band not in SIZE_BANDS:
        raise ValueError(f"размер организации должен быть одним из: {', '.join(SIZE_BANDS)}")
    if status not in STATUSES:
        raise ValueError("неизвестный статус")
    industry, region = clean_industry(industry), clean_region(region)
    code = code or new_code(con)
    try:
        con.execute("INSERT INTO orgs(code, industry, region, size_band, status, created_at) VALUES (?,?,?,?,?,?)",
                    (code, industry, region, size_band, status, now_iso()))
        con.execute("INSERT OR REPLACE INTO orgs_private(org_code, legal_name, bin, contact) VALUES (?,?,?,?)",
                    (code, legal_name, bin, contact))
        if commit:
            con.commit()
    except Exception:
        if commit:
            con.rollback()
        raise
    return code


def get_org(con, code):
    return con.execute("SELECT * FROM orgs WHERE code=?", (code,)).fetchone()


def set_status(con, code: str, status: str) -> None:
    if status not in STATUSES:
        raise ValueError("неизвестный статус")
    with con:
        con.execute("UPDATE orgs SET status=? WHERE code=?", (status, code))
