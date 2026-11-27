"""Official exchange rates of the National Bank of Kazakhstan (free RSS, no key).

Rates are fetched on demand (`python3 -m sbench fx`) and cached in data/fx_rates.json; `config.load` overlays the
cache on the built-in defaults, and an explicit `fx_to_kzt` in config.json always wins."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime
from pathlib import Path

from ..config import ROOT
from ..http import Http

URL = "https://nationalbank.kz/rss/get_rates.cfm"
CACHE = ROOT / "data" / "fx_rates.json"
WANT = ("USD", "EUR", "RUB")


def parse_rates(xml_text: str, base: dict | None = None) -> dict:
    """RSS -> {currency: KZT per 1 unit}. Rejects DTD/entities; drops absurd values (> 5x away from `base`)."""
    if re.search(r"<!(DOCTYPE|ENTITY)", xml_text, re.I):
        raise ValueError("unexpected DTD in the rates feed")
    out = {}
    for item in ET.fromstring(xml_text).iter("item"):
        cur = (item.findtext("title") or "").strip().upper()
        try:
            rate = float((item.findtext("description") or "").replace(",", ".")) / float((item.findtext("quant") or "1").replace(",", "."))
        except ValueError:
            continue
        if cur not in WANT or rate <= 0:
            continue
        ref = (base or {}).get(cur)
        if ref and not (ref / 5 <= rate <= ref * 5):
            continue
        out[cur] = round(rate, 4)
    if "RUB" in out:
        out["RUR"] = out["RUB"]
    return out


def fetch(cfg: dict, on: date | None = None, http: Http | None = None) -> dict:
    on = on or date.today()
    http = http or Http(cfg["user_agent"], delay=0.2)
    text = http.get(URL, params={"fdate": on.strftime("%d.%m.%Y")})
    rates = parse_rates(text, cfg.get("fx_to_kzt"))
    if "USD" not in rates:
        raise RuntimeError("в ответе Нацбанка нет курса USD")
    return {"date": on.isoformat(), "fetched": datetime.now().strftime("%Y-%m-%dT%H:%M:%S"), "source": "nationalbank.kz", "rates": rates}


def save(data: dict, path: Path = CACHE) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def cached(path: Path = CACHE) -> dict:
    try:
        r = json.loads(path.read_text(encoding="utf-8")).get("rates", {})
        return {k: float(v) for k, v in r.items() if float(v) > 0}
    except (OSError, ValueError, AttributeError):
        return {}
