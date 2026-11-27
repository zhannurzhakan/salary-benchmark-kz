"""Minimal read-only .xlsx reader (stdlib only): returns {sheet_name: [[cell, ...], ...]}.

Hardened for UNTRUSTED uploads: caps on unpacked size, archive entries and rows; XML with a DOCTYPE / entity
declarations (billion-laughs, external entities) is rejected. `path` may be a filename or a file-like object."""
from __future__ import annotations

import re
import zipfile
import xml.etree.ElementTree as ET

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
MAX_UNCOMPRESSED = 60_000_000
MAX_ENTRIES = 2000
MAX_ROWS = 100_000


def _col(ref: str) -> int:
    n = 0
    for ch in re.match(r"[A-Z]+", ref).group(0):
        n = n * 26 + ord(ch) - 64
    return n - 1


def _xml(data: bytes):
    head = data[:4096].upper()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in data.upper():
        raise ValueError("XML с DOCTYPE/ENTITY не принимается")
    return ET.fromstring(data)


def read_xlsx(path, max_uncompressed: int = MAX_UNCOMPRESSED, max_rows: int = MAX_ROWS) -> dict:
    out = {}
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        if len(infos) > MAX_ENTRIES or sum(i.file_size for i in infos) > max_uncompressed:
            raise ValueError("файл слишком велик после распаковки")
        sst = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in _xml(z.read("xl/sharedStrings.xml")).findall("m:si", NS):
                sst.append("".join(t.text or "" for t in si.iter("{%s}t" % NS["m"])))
        wb = _xml(z.read("xl/workbook.xml"))
        rels = {r.get("Id"): r.get("Target") for r in _xml(z.read("xl/_rels/workbook.xml.rels"))}
        total_rows = 0
        for sh in wb.find("m:sheets", NS):
            target = rels[sh.get("{%s}id" % NS["r"])].lstrip("/")
            target = target if target.startswith("xl/") else "xl/" + target
            rows = []
            for row in _xml(z.read(target)).iter("{%s}row" % NS["m"]):
                total_rows += 1
                if total_rows > max_rows:
                    raise ValueError("слишком много строк в файле")
                cells = []
                for c in row.findall("m:c", NS):
                    i = _col(c.get("r"))
                    if i > 500:
                        raise ValueError("слишком много столбцов")
                    while len(cells) <= i:
                        cells.append(None)
                    v = c.find("m:v", NS)
                    if c.get("t") == "s" and v is not None:
                        cells[i] = sst[int(v.text)]
                    elif c.get("t") == "inlineStr":
                        cells[i] = "".join(t.text or "" for t in c.iter("{%s}t" % NS["m"]))
                    elif v is not None and v.text is not None:
                        try:
                            cells[i] = float(v.text)
                        except ValueError:
                            cells[i] = v.text
                rows.append(cells)
            out[sh.get("name")] = rows
    return out
