"""Parsing of form bodies (multipart/form-data and urlencoded) with the standard library only
(the `cgi` module is removed in newer Python versions)."""
from __future__ import annotations

import urllib.parse
from email.parser import BytesParser
from email.policy import HTTP


def parse_form(content_type: str, body: bytes):
    """-> (fields: {name: str}, files: {name: (filename, bytes)}). Raises ValueError on malformed input."""
    ct = (content_type or "").lower()
    if ct.startswith("application/x-www-form-urlencoded"):
        return {k: v[-1] for k, v in urllib.parse.parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True).items()}, {}
    if not ct.startswith("multipart/form-data"):
        raise ValueError("неподдерживаемый тип формы")
    msg = BytesParser(policy=HTTP).parsebytes(b"Content-Type: " + content_type.encode("latin-1", "replace") + b"\r\n\r\n" + body)
    if not msg.is_multipart():
        raise ValueError("пустая форма")
    fields, files = {}, {}
    for part in msg.iter_parts():
        name = part.get_param("name", header="content-disposition")
        if not name:
            continue
        payload = part.get_payload(decode=True) or b""
        filename = part.get_filename()
        if filename is not None:
            files[name] = (filename, payload)
        else:
            fields[name] = payload.decode("utf-8", "replace")
    return fields, files
