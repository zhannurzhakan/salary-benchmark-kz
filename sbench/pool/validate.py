"""Validation of participant rows. Any ERROR blocks the whole upload (all-or-nothing); WARNINGS are shown but allowed.
Amounts are brought to GROSS KZT/month with the project's exact tax model (normalize.to_kzt_month)."""
from __future__ import annotations

import math
import re
from datetime import date

from .. import tax, taxonomy
from ..normalize import BENEFITS, level_of, tag_benefits, to_kzt_month

_TRUE = {"1", "true", "да", "yes", "y", "gross", "брутто", "до налогов"}
_FALSE = {"0", "false", "нет", "no", "n", "net", "нетто", "на руки", "после налогов"}
_CUR = {"ТГ": "KZT", "₸": "KZT", "ТЕНГЕ": "KZT", "РУБ": "RUB", "$": "USD", "€": "EUR"}


def pool_title_norm(title: str) -> str:
    """Key under which a participant's title is remembered. Deliberately gentler than normalize.title_norm, which cuts
    employer/place tails ('… станции') and level words: both are wrong for an organisation's own position titles."""
    t = re.sub(r"[\(\[\{].*?[\)\]\}]", " ", (title or "").lower().replace("ё", "е"))
    t = re.sub(r"[^a-zа-яәіңғүұқөһ0-9+#/ \-]", " ", t)
    return re.sub(r"\s+", " ", t).strip(" -/") or (title or "").strip().lower()


def add_months(d: date, n: int) -> date:
    k = d.year * 12 + d.month - 1 + n
    return date(k // 12, k % 12 + 1, min(d.day, 28))


def parse_num(v):
    """None for empty; float otherwise; ValueError for text that is not a finite number."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        x = float(v)
    else:
        s = str(v).replace(" ", "").replace(" ", "").replace(" ", "").replace(",", ".").rstrip("%")
        if not s:
            return None
        x = float(s)
    if math.isnan(x) or math.isinf(x):
        raise ValueError("не число")
    return x


def parse_flag(v):
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    s = str(v).strip().lower()
    if s in _TRUE:
        return True
    if s in _FALSE:
        return False
    raise ValueError("ожидается gross или net")


def clean_level(raw, title):
    s = str(raw or "").strip().lower()
    if not s:
        return level_of(title), None
    for needle, lvl in (("junior", 0), ("стаж", 0), ("джун", 0), ("middle", 1), ("специалист", 1), ("мидл", 1),
                        ("senior", 2), ("ведущ", 2), ("сеньор", 2), ("руковод", 3), ("начальник", 3), ("head", 3)):
        if needle in s:
            return taxonomy.LEVELS[lvl], None
    return level_of(title), f"неизвестный уровень «{raw}», определён по названию"


def clean_benefits(raw):
    text = str(raw or "")
    found = set(tag_benefits(text))
    low = text.lower()
    for name in BENEFITS:
        if name.lower() in low:
            found.add(name)
    return sorted(found)


def validate_rows(rows, cfg, effective: date, gross=None, today: date | None = None):
    """-> (clean_rows, errors, warnings); each issue is {'row','field','msg'}."""
    today = today or date.today()
    P, fx = cfg["pool"], cfg["fx_to_kzt"]
    mzp = tax.params(cfg)["mzp"]
    lo_b, hi_b = cfg["sanity_bounds_kzt_month"]
    errors, warns, clean = [], [], []

    def err(row, field, msg):
        errors.append({"row": row, "field": field, "msg": msg})

    def warn(row, field, msg):
        warns.append({"row": row, "field": field, "msg": msg})

    if not rows:
        err(None, "file", "В файле нет строк с данными")
    if len(rows) > P["max_rows"]:
        err(None, "file", f"Слишком много строк ({len(rows)} > {P['max_rows']})")
    if effective > today:
        err(None, "effective_date", "Дата актуальности данных в будущем")
    elif effective < add_months(today, -P["max_age_months"]):
        err(None, "effective_date", f"Данные старше {P['max_age_months']} месяцев не принимаются")

    gross_missing_reported = False
    seen = {}

    def conv(value_from, value_to, cur, g, row, field):
        """-> (kzt_from, kzt_to, kzt_mid) or None (error already reported)."""
        r = to_kzt_month(value_from, value_to, cur, g, cfg)
        if r is None:
            err(row, field, f"сумма вне допустимых границ {lo_b:,.0f}–{hi_b:,.0f} ₸/мес".replace(",", " "))
            return None
        if min(v for v in (r[0], r[1]) if v) < mzp:
            err(row, field, f"ниже минимальной зарплаты ({mzp:,.0f} ₸)".replace(",", " "))
            return None
        return r

    for r in rows:
        n = r.get("_row")
        bad = len(errors)

        def num(field, required=False):
            try:
                v = parse_num(r.get(field))
            except ValueError:
                err(n, field, f"«{r.get(field)}» не число")
                return None
            if v is None and required:
                err(n, field, "обязательное поле")
            return v

        title = str(r.get("title") or "").strip()
        if not title:
            err(n, "title", "не указано название должности")
        elif title.upper().startswith("ПРИМЕР"):
            err(n, "title", "это строка-пример из шаблона: удалите её")
        elif len(title) > 200:
            err(n, "title", "название длиннее 200 символов")

        hc = num("headcount")
        if hc is None:
            hc = 1.0
        elif hc != int(hc) or not 1 <= hc <= 1_000_000:
            err(n, "headcount", "численность должна быть целым числом от 1")

        cur = str(r.get("currency") or "KZT").strip().upper()
        cur = _CUR.get(cur, cur)
        if cur not in fx:
            err(n, "currency", f"неизвестная валюта «{cur}»")
        try:
            g = parse_flag(r.get("gross"))
        except ValueError as e:
            err(n, "gross", str(e))
            g = None
        if g is None:
            g = gross
        if g is None and not gross_missing_reported:
            err(None, "gross", "Не указано, суммы gross или net: добавьте колонку gross или выберите в форме загрузки")
            gross_missing_reported = True

        sal, rmin, rmid, rmax = num("salary"), num("range_min"), num("range_mid"), num("range_max")
        bonus, allow = num("bonus_target_pct"), num("allowances")
        if bonus is not None and not 0 <= bonus <= 300:
            err(n, "bonus_target_pct", "премия должна быть в пределах 0–300%")
        if allow is not None and not 0 <= allow <= 10_000_000:
            err(n, "allowances", "надбавки вне допустимых пределов")
        has_range = rmin is not None or rmax is not None or rmid is not None
        if sal is None and not has_range:
            err(n, "salary", "укажите оклад и/или вилку (range_min и range_max)")
        if has_range and (rmin is None or rmax is None):
            err(n, "range_min", "для вилки нужны и range_min, и range_max")
        if rmin is not None and rmax is not None and rmin > rmax:
            err(n, "range_min", "range_min больше range_max")

        # bail out of conversions when this row is already broken (avoid cascades of messages)
        if len(errors) > bad or g is None or cur not in fx:
            continue

        kz_sal = kz_min = kz_max = kz_mid = None
        if sal is not None:
            c = conv(sal, None, cur, g, n, "salary")
            kz_sal = c[0] if c else None
        if rmin is not None and rmax is not None:
            c = conv(rmin, rmax, cur, g, n, "range_min")
            if c:
                kz_min, kz_max, kz_mid = c[0], c[1], c[2]
                if rmid is not None:
                    cm = conv(rmid, None, cur, g, n, "range_mid")
                    if cm:
                        kz_mid = cm[0]
                        if not kz_min <= kz_mid <= kz_max:
                            warn(n, "range_mid", "середина вилки вне диапазона min–max")
                width = (kz_max - kz_min) / kz_min * 100
                if not 5 <= width <= 200:
                    warn(n, "range_min", f"необычная ширина вилки: {width:.0f}%")
        if len(errors) > bad:
            continue
        if kz_sal is not None and kz_min is not None and not kz_min <= kz_sal <= kz_max:
            warn(n, "salary", "оклад вне собственной вилки")

        level, lw = clean_level(r.get("level"), title)
        if lw:
            warn(n, "level", lw)
        key = (title.lower(), str(r.get("grade") or ""), kz_sal, kz_min, kz_max, int(hc))
        if key in seen:
            warn(n, "title", f"повторяет строку {seen[key]}")
        seen.setdefault(key, n)
        clean.append({
            "row": n, "title": title, "title_norm": pool_title_norm(title), "grade": str(r.get("grade") or "").strip()[:40] or None,
            "level": level, "headcount": int(hc), "kind": "both" if kz_sal is not None and kz_min is not None else ("salary" if kz_sal is not None else "range"),
            "kzt_salary": kz_sal, "kzt_min": kz_min, "kzt_mid": kz_mid, "kzt_max": kz_max,
            "bonus_target_pct": bonus, "allowances": allow, "benefits": clean_benefits(r.get("benefits")),
        })
    return clean, errors, warns
