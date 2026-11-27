"""Upload template + parsing of participant files (CSV or XLSX) into a list of row dicts.

Row numbers in messages follow the spreadsheet (header = row 1, empty rows are skipped)."""
from __future__ import annotations

import csv
import io
import re

from ..xlsx import read_xlsx

COLUMNS = ["title", "grade", "level", "headcount", "salary", "range_min", "range_mid", "range_max",
           "bonus_target_pct", "allowances", "benefits", "gross", "currency"]

ALIASES = {
    "должность": "title", "название": "title", "наименование_должности": "title", "position": "title", "job_title": "title",
    "грейд": "grade", "разряд": "grade",
    "уровень": "level", "уровень_позиции": "level",
    "численность": "headcount", "кол-во": "headcount", "количество": "headcount", "чел": "headcount", "штат": "headcount",
    "оклад": "salary", "зарплата": "salary", "оклад_gross": "salary", "base_salary": "salary",
    "вилка_мин": "range_min", "мин": "range_min", "минимум": "range_min", "min": "range_min", "range_min": "range_min",
    "вилка_середина": "range_mid", "середина": "range_mid", "mid": "range_mid", "midpoint": "range_mid",
    "вилка_макс": "range_max", "макс": "range_max", "максимум": "range_max", "max": "range_max",
    "премия_%": "bonus_target_pct", "премия": "bonus_target_pct", "бонус_%": "bonus_target_pct", "bonus": "bonus_target_pct",
    "надбавки": "allowances", "доплаты": "allowances",
    "льготы": "benefits", "льготы_и_компенсации": "benefits",
    "валюта": "currency",
    "gross/net": "gross", "брутто": "gross", "тип_суммы": "gross",
}

EXAMPLES = [
    ["ПРИМЕР — удалите строку: Бухгалтер", "5", "Middle / Специалист", "4", "420000", "", "", "", "10", "", "ДМС; Обучение", "gross", "KZT"],
    ["ПРИМЕР — удалите строку: Начальник отдела кадров", "8", "Руководитель", "1", "", "700000", "900000", "1100000", "15", "", "", "gross", "KZT"],
]


def template_csv() -> str:
    out = io.StringIO()
    w = csv.writer(out, delimiter=";", lineterminator="\r\n")
    w.writerow(COLUMNS)
    for r in EXAMPLES:
        w.writerow(r)
    return "﻿" + out.getvalue()


def _norm_header(h) -> str:
    t = re.sub(r"[\s\-]+", "_", str(h or "").strip().lower())
    return ALIASES.get(t, t)


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "cp1251"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def _is_empty(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def parse_upload(data: bytes, filename: str = ""):
    """-> (rows, errors). rows: [{'_row': n, 'title': ..., ...}] with canonical lower-case keys."""
    errors = []
    try:
        if data[:4] == b"PK\x03\x04":
            table = _xlsx_table(data)
        else:
            table = _csv_table(_decode(data))
    except Exception as e:                                   # unreadable / hostile file: never crash the server
        return [], [{"row": None, "field": "file", "msg": f"Не удалось прочитать файл: {e}"}]
    if not table:
        return [], [{"row": None, "field": "file", "msg": "Файл пуст"}]
    head_idx = next((i for i, r in enumerate(table) if any(not _is_empty(c) for c in r)), None)
    if head_idx is None:
        return [], [{"row": None, "field": "file", "msg": "Файл пуст"}]
    head = [_norm_header(c) for c in table[head_idx]]
    if "title" not in head:
        return [], [{"row": head_idx + 1, "field": "title",
                     "msg": "Нет колонки «title» / «Должность». Скачайте шаблон и заполните его."}]
    rows = []
    for i in range(head_idx + 1, len(table)):
        cells = table[i]
        if all(_is_empty(c) for c in cells):
            continue
        d = {"_row": i + 1}
        for j, h in enumerate(head):
            if h and j < len(cells) and h not in d:
                d[h] = cells[j]
        rows.append(d)
    return rows, errors


def _csv_table(text: str):
    sample = text[:4096]
    first = sample.splitlines()[0] if sample.splitlines() else ""
    delim = max((";", ",", "\t"), key=lambda d: first.count(d))
    return [row for row in csv.reader(io.StringIO(text), delimiter=delim)]


def _xlsx_table(data: bytes):
    wb = read_xlsx(io.BytesIO(data))
    for rows in wb.values():
        if rows and len(rows) >= 2:
            return rows
    return next(iter(wb.values()), [])
