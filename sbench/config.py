from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DEFAULTS = {
    "db_path": "data/salary.db",
    "user_agent": "SalaryBenchmark/0.1",
    "min_sample": 5,
    "sanity_bounds_kzt_month": [70000, 8000000],
    "net_to_gross_factor": 0.83,
    "fx_to_kzt": {"KZT": 1, "USD": 520, "EUR": 600, "RUR": 6.5, "RUB": 6.5},
    "hh": {"area": 40, "days": 30, "per_page": 100, "request_delay_sec": 0.4,
           "fetch_employers": True, "fetch_details": False},
    "qsamruk": {"max_pages": 200, "request_delay_sec": 1.0},
    # participant pool: published only when >= min_orgs ORGANISATIONS contribute (not rows)
    "pool": {"min_orgs": 5, "max_org_share": 0.25, "max_age_months": 18, "max_rows": 20000,
             "weighting": "org",            # "org": every organisation weighs the same; "incumbents": by headcount, capped
             "age_to": None,                # None = off; "latest" or "YYYY-MM-DD" = bring values to that date (official wage index)
             "use_review_mappings": False},
    "web": {"session_hours": 8, "max_upload_mb": 5, "login_max_attempts": 5, "lockout_minutes": 15,
            "invite_ttl_days": 14, "give_to_get_months": 12, "min_password_len": 12,
            "pbkdf2_iterations": 600000},
}


def load(path: str | None = None) -> dict:
    cfg = json.loads(json.dumps(DEFAULTS))
    try:                                           # live rates cached by `sbench fx` (NBK); config.json still overrides
        from .sources import fx
        cfg["fx_to_kzt"].update(fx.cached())
    except Exception:
        pass
    p = Path(path) if path else ROOT / "config.json"
    if p.exists():
        user = json.loads(p.read_text(encoding="utf-8"))
        for k, v in user.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    return cfg


def db_path(cfg: dict) -> Path:
    p = Path(cfg["db_path"])
    return p if p.is_absolute() else ROOT / p
