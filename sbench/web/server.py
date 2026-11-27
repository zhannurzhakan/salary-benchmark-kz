"""HTTP server of the participant platform (stdlib http.server). One SQLite connection per request.

Security model: strict CSP (no scripts, no inline styles), HttpOnly+SameSite=Strict session cookie, CSRF token on every
authenticated POST, Origin/Referer check, login throttling, size limits, every user string HTML-escaped,
participants see only their own organisation; public outputs contain aggregates only."""
from __future__ import annotations

import hmac
import sqlite3
import sys
import urllib.parse
from datetime import date
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .. import taxonomy
from ..pool import aggregate as agg, ingest, mapping, orgs, report, template
from ..pool.validate import add_months
from . import auth, pages
from .multipart import parse_form
from .schema import ensure

CSP = ("default-src 'none'; style-src 'self'; img-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")
MSGS = {"approved": ("ok", "Организация одобрена"), "suspended": ("warn", "Доступ приостановлен"),
        "revoked": ("warn", "Загрузка отозвана"), "saved": ("ok", "Сохранено")}
DIMS = [("role", "Роль"), ("role_level", "Роль × уровень"), ("area", "Область"), ("area_level", "Область × уровень"),
        ("role_industry", "Роль × отрасль"), ("role_region", "Роль × регион")]


class App:
    def __init__(self, cfg: dict, db_path, behind_proxy: bool = False):
        self.cfg, self.db_path, self.behind_proxy = cfg, str(db_path), behind_proxy
        from pathlib import Path
        from .. import db as dbm
        con = dbm.connect(Path(db_path))
        ensure(con)
        con.execute("PRAGMA journal_mode=WAL")
        con.close()

    def connect(self):
        con = sqlite3.connect(self.db_path, timeout=10)
        con.row_factory = sqlite3.Row
        return con


def make_handler(app: App):
    cfg = app.cfg
    max_upload = int(cfg["web"]["max_upload_mb"] * 1024 * 1024)

    class Handler(BaseHTTPRequestHandler):
        server_version = "SalaryPool"
        sys_version = ""
        timeout = 30

        # ------------------------------------------------------------ plumbing
        def log_message(self, fmt, *args):            # never log the query string (invitation codes live there)
            path = self.path.split("?")[0]
            sys.stderr.write(f"{self.address_string()} {self.command} {path} {args[1] if len(args) > 1 else ''}\n")

        def ip(self) -> str:
            if app.behind_proxy:
                xff = self.headers.get("X-Forwarded-For", "")
                if xff:
                    return xff.split(",")[-1].strip()[:64]
            return self.client_address[0]

        def send(self, status: int, body, ctype="text/html; charset=utf-8", headers=None, cache="no-store"):
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "same-origin")   # "no-referrer" makes browsers send Origin: null on same-site POSTs
            self.send_header("Cache-Control", cache)
            if app.behind_proxy:
                self.send_header("Strict-Transport-Security", "max-age=31536000")
            for k, v in (headers or {}):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(data)

        def redirect(self, to: str, headers=None):
            self.send(303, "", headers=[("Location", to)] + list(headers or []))

        def cookie(self) -> str:
            c = SimpleCookie()
            try:
                c.load(self.headers.get("Cookie", ""))
            except Exception:
                return ""
            return c["sid"].value if "sid" in c else ""

        def set_cookie(self, token: str, clear=False):
            max_age = 0 if clear else int(cfg["web"]["session_hours"] * 3600)
            flags = f"sid={'' if clear else token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={max_age}"
            return ("Set-Cookie", flags + ("; Secure" if app.behind_proxy else ""))

        def origin_ok(self) -> bool:
            host = self.headers.get("Host", "")
            for h in ("Origin", "Referer"):
                v = self.headers.get(h)
                if v:
                    return urllib.parse.urlsplit(v).netloc == host
            return True

        def error(self, code, text, user=None):
            self.send(code, pages.error_page(code, text, user))

        # ------------------------------------------------------------ dispatch
        def do_GET(self):
            self.dispatch("GET")

        def do_POST(self):
            self.dispatch("POST")

        def dispatch(self, method: str):
            url = urllib.parse.urlsplit(self.path)
            path, query = url.path, {k: v[-1] for k, v in urllib.parse.parse_qs(url.query).items()}
            if path == "/static/app.css":
                return self.send(200, pages.CSS, "text/css; charset=utf-8", cache="public, max-age=3600")
            con = app.connect()
            try:
                user = auth.session_user(con, self.cookie())
                fields, files = {}, {}
                if method == "POST":
                    if not self.origin_ok():
                        return self.error(403, "Запрос отклонён (источник не совпадает)", user)
                    try:
                        length = int(self.headers.get("Content-Length", "-1"))
                    except ValueError:
                        length = -1
                    if length < 0:
                        return self.error(411, "Нужен Content-Length", user)
                    if length > (max_upload + 65536 if path == "/upload" else 65536):
                        return self.error(413, "Слишком большой запрос", user)
                    body = self.rfile.read(length)
                    try:
                        fields, files = parse_form(self.headers.get("Content-Type", ""), body)
                    except Exception:
                        return self.error(400, "Не удалось разобрать форму", user)
                    if user and path not in ("/login", "/register"):
                        if not hmac.compare_digest(str(fields.get("csrf", "")), user["csrf"]):
                            return self.error(403, "Недействительный токен формы. Обновите страницу.", user)
                fn = ROUTES.get((method, path))
                if fn is None:
                    return self.error(404, "Страница не найдена", user)
                return fn(self, con, user, query, fields, files)
            except Exception as e:                    # never leak internals to the client
                sys.stderr.write(f"error: {type(e).__name__}: {e}\n")
                return self.error(500, "Внутренняя ошибка сервера")
            finally:
                con.close()

    return Handler


# ================================================================== access helpers
def _org(con, user):
    return orgs.get_org(con, user["org_code"]) if user and user.get("org_code") else None


def _need_login(h, user):
    if not user:
        h.redirect("/login")
        return True
    return False


def _need_approved(h, con, user):
    """Participant with an approved account in an approved organisation (admins pass too)."""
    if _need_login(h, user):
        return True
    if user["role"] == "admin":
        return False
    org = _org(con, user)
    if user["status"] != "approved" or not org or org["status"] != "approved":
        h.send(403, pages.pending_page(user))
        return True
    return False


def _need_admin(h, user):
    if _need_login(h, user):
        return True
    if user["role"] != "admin":
        h.error(403, "Только для администратора", user)
        return True
    return False


def _gtg_ok(con, cfg, user) -> bool:
    if user["role"] == "admin":
        return True
    since = add_months(date.today(), -cfg["web"]["give_to_get_months"]).isoformat()
    return bool(con.execute("SELECT 1 FROM submissions WHERE org_code=? AND status='active' AND effective_date>=?",
                            (user["org_code"], since)).fetchone())


def _locked_page(h, user):
    h.send(403, pages.layout("Доступ закрыт", '<div class="card"><h1>Рыночные данные пока закрыты</h1><p>Доступ открывается после загрузки '
                             'ваших данных (не старше 12 месяцев): так пул остаётся взаимным. <a href="/upload">Загрузить данные</a></p></div>', user))


# ================================================================== public routes
def get_login(h, con, user, q, f, files):
    return h.redirect("/") if user else h.send(200, pages.login_page())


def post_login(h, con, user, q, f, files):
    u, err = auth.login(con, h.server.app.cfg, f.get("email", ""), f.get("password", ""), h.ip())
    if err:
        return h.send(401 if err.startswith("Неверная") else 429 if err.startswith("Слишком") else 403, pages.login_page(err, f.get("email", "")))
    token, _ = auth.create_session(con, h.server.app.cfg, u["id"])
    auth.audit(con, u["id"], "login", "")
    return h.redirect("/", [h.set_cookie(token)])


def post_logout(h, con, user, q, f, files):
    auth.destroy_session(con, h.cookie())
    return h.redirect("/login", [h.set_cookie("", clear=True)])


def get_register(h, con, user, q, f, files):
    code = q.get("code", "")
    return h.send(200, pages.register_page(code, auth.invite_row(con, code) is not None, industries=taxonomy.INDUSTRIES, regions=taxonomy.REGIONS))


def post_register(h, con, user, q, f, files):
    cfg = h.server.app.cfg
    ok, err = auth.register(con, cfg, f.get("code", ""), f.get("email", ""), f.get("password", ""), f)
    if not ok:
        valid = auth.invite_row(con, f.get("code", "")) is not None
        return h.send(400, pages.register_page(f.get("code", ""), valid, err, f, taxonomy.INDUSTRIES, taxonomy.REGIONS))
    return h.send(200, pages.registered_page())


def get_terms(h, con, user, q, f, files):
    return h.send(200, pages.terms_page())


# ================================================================== participant routes
def get_home(h, con, user, q, f, files):
    if _need_login(h, user):
        return
    if user["role"] == "admin":
        return h.redirect("/admin/orgs")
    org = _org(con, user)
    if user["status"] != "approved" or not org or org["status"] != "approved":
        return h.send(200, pages.pending_page(user))
    cfg = h.server.app.cfg
    subs = [dict(r) for r in con.execute("SELECT * FROM submissions WHERE org_code=? ORDER BY id DESC LIMIT 50", (org["code"],))]
    return h.send(200, pages.dashboard(user, org, subs, len(mapping.pending(con, org["code"])), _gtg_ok(con, cfg, user),
                                      cfg["web"]["give_to_get_months"]))


def get_template(h, con, user, q, f, files):
    if _need_approved(h, con, user):
        return
    return h.send(200, template.template_csv(), "text/csv; charset=utf-8", [("Content-Disposition", 'attachment; filename="template.csv"')])


def get_upload(h, con, user, q, f, files):
    if _need_approved(h, con, user):
        return
    return h.send(200, pages.upload_page(user, today=date.today().isoformat()))


def post_upload(h, con, user, q, f, files):
    if _need_approved(h, con, user):
        return
    if user["role"] == "admin":
        return h.error(403, "Загрузка доступна участникам", user)
    cfg = h.server.app.cfg
    today = date.today().isoformat()
    try:
        eff = date.fromisoformat(f.get("effective", ""))
    except ValueError:
        return h.send(400, pages.upload_page(user, error="Укажите дату актуальности", today=today))
    if "file" not in files or not files["file"][1]:
        return h.send(400, pages.upload_page(user, error="Выберите файл", today=today))
    name, data = files["file"]
    if len(data) > cfg["web"]["max_upload_mb"] * 1024 * 1024:
        return h.send(413, pages.upload_page(user, error="Файл слишком большой", today=today))
    gross = {"gross": True, "net": False}.get(f.get("gross", "auto"))
    res = ingest.import_bytes(cfg, con, user["org_code"], data, name, eff, gross)
    auth.audit(con, user["id"], "upload_ok" if res["ok"] else "upload_rejected", f"{name} rows={res['n_rows']} errors={len(res['errors'])}")
    return h.send(200 if res["ok"] else 422, pages.upload_page(user, result=res, today=today))


def get_mapping(h, con, user, q, f, files, msg=None):
    if _need_approved(h, con, user):
        return
    if user["role"] == "admin":
        return h.redirect("/admin/orgs")
    return h.send(200, pages.mapping_page(user, mapping.pending(con, user["org_code"]), mapping.all_roles(), msg))


def post_mapping(h, con, user, q, f, files):
    if _need_approved(h, con, user) or user["role"] == "admin":
        return
    done = bad = 0
    for k, title_norm in f.items():
        if not k.startswith("title_"):
            continue
        role = f.get("role_" + k[6:], "")
        if not role:
            continue
        try:
            mapping.confirm(con, user["org_code"], title_norm, role)
            done += 1
        except ValueError:
            bad += 1
    auth.audit(con, user["id"], "mapping_confirmed", f"{done}")
    msg = ("ok", f"Сохранено ролей: {done}") if not bad else ("warn", f"Сохранено: {done}, отклонено: {bad}")
    return get_mapping(h, con, user, {}, {}, {}, msg)


def get_report(h, con, user, q, f, files):
    if _need_approved(h, con, user):
        return
    if user["role"] == "admin":
        return h.redirect("/admin/health")
    if not _gtg_ok(con, h.server.app.cfg, user):
        return _locked_page(h, user)
    return h.send(200, pages.report_page(user, report.org_report(con, h.server.app.cfg, user["org_code"])))


def get_report_csv(h, con, user, q, f, files):
    if _need_approved(h, con, user) or user["role"] == "admin":
        return
    if not _gtg_ok(con, h.server.app.cfg, user):
        return _locked_page(h, user)
    body = report.report_csv(report.org_report(con, h.server.app.cfg, user["org_code"]))
    return h.send(200, body, "text/csv; charset=utf-8", [("Content-Disposition", 'attachment; filename="my_report.csv"')])


def _market_cells(con, cfg, q):
    dim = q.get("dim", "role")
    dim = dim if dim in dict(DIMS) else "role"
    needle = q.get("q", "").strip().lower()
    cells = [c for c in report.public_cells(agg.aggregate(con, cfg)) if c["dim"] == dim]
    if needle:
        cells = [c for c in cells if needle in str(c["role"] or c["area"] or "").lower()]
    return dim, needle, cells


def get_market(h, con, user, q, f, files):
    if _need_approved(h, con, user):
        return
    if not _gtg_ok(con, h.server.app.cfg, user):
        return _locked_page(h, user)
    dim, needle, cells = _market_cells(con, h.server.app.cfg, q)
    return h.send(200, pages.market_page(user, cells, DIMS, dim, needle))


def get_market_csv(h, con, user, q, f, files):
    if _need_approved(h, con, user):
        return
    if not _gtg_ok(con, h.server.app.cfg, user):
        return _locked_page(h, user)
    import csv, io
    dim, _, cells = _market_cells(con, h.server.app.cfg, q)
    out = io.StringIO()
    w = csv.writer(out, delimiter=";", lineterminator="\r\n")
    w.writerow(report.AGG_FIELDS)
    for c in cells:
        w.writerow([report._safe(c[k]) for k in report.AGG_FIELDS])
    return h.send(200, "﻿" + out.getvalue(), "text/csv; charset=utf-8", [("Content-Disposition", f'attachment; filename="market_{dim}.csv"')])


# ================================================================== admin routes
def get_admin_invites(h, con, user, q, f, files, new_code=None):
    if _need_admin(h, user):
        return
    invs = [dict(r) for r in con.execute("SELECT * FROM invites ORDER BY id DESC LIMIT 200")]
    return h.send(200, pages.admin_invites(user, invs, new_code))


def post_admin_invites(h, con, user, q, f, files):
    if _need_admin(h, user):
        return
    cfg = h.server.app.cfg
    if f.get("action") == "revoke":
        con.execute("UPDATE invites SET revoked_at=? WHERE id=? AND used_at IS NULL", (auth.iso(auth.now()), f.get("id", "0")))
        con.commit()
        auth.audit(con, user["id"], "invite_revoked", f.get("id", ""))
        return h.redirect("/admin/invites")
    code = auth.create_invite(con, cfg, user["id"], f.get("email_hint", ""), f.get("org_label", ""))
    return get_admin_invites(h, con, user, {}, {}, {}, new_code=code)


def _admin_orgs_list(con):
    return [dict(r) for r in con.execute(
        "SELECT o.*, p.legal_name, p.bin, p.contact, (SELECT email FROM users WHERE org_code=o.code LIMIT 1) AS email, "
        "(SELECT COUNT(*) FROM submissions s WHERE s.org_code=o.code AND s.status='active') AS subs "
        "FROM orgs o LEFT JOIN orgs_private p ON p.org_code=o.code ORDER BY o.created_at DESC")]


def get_admin_orgs(h, con, user, q, f, files):
    if _need_admin(h, user):
        return
    return h.send(200, pages.admin_orgs(user, _admin_orgs_list(con), MSGS.get(q.get("msg"))))


def post_admin_orgs(h, con, user, q, f, files):
    if _need_admin(h, user):
        return
    code, action = f.get("org_code", ""), f.get("action", "")
    if orgs.get_org(con, code) and action in ("approve", "suspend"):
        auth.set_org_approval(con, code, action == "approve", user["id"])
    return h.redirect("/admin/orgs?msg=" + ("approved" if action == "approve" else "suspended"))


def get_admin_subs(h, con, user, q, f, files):
    if _need_admin(h, user):
        return
    subs = [dict(r) for r in con.execute("SELECT * FROM submissions ORDER BY id DESC LIMIT 300")]
    return h.send(200, pages.admin_submissions(user, subs, MSGS.get(q.get("msg"))))


def post_admin_subs(h, con, user, q, f, files):
    if _need_admin(h, user):
        return
    try:
        ingest.revoke_submission(con, int(f.get("id", "0")))
        auth.audit(con, user["id"], "submission_revoked", f.get("id", ""))
    except ValueError:
        pass
    return h.redirect("/admin/submissions?msg=revoked")


def get_admin_health(h, con, user, q, f, files):
    if _need_admin(h, user):
        return
    return h.send(200, pages.admin_health(user, agg.pool_health(con, h.server.app.cfg)))


ROUTES = {
    ("GET", "/login"): get_login, ("POST", "/login"): post_login, ("POST", "/logout"): post_logout,
    ("GET", "/register"): get_register, ("POST", "/register"): post_register, ("GET", "/terms"): get_terms,
    ("GET", "/"): get_home, ("GET", "/template.csv"): get_template,
    ("GET", "/upload"): get_upload, ("POST", "/upload"): post_upload,
    ("GET", "/mapping"): get_mapping, ("POST", "/mapping"): post_mapping,
    ("GET", "/report"): get_report, ("GET", "/report.csv"): get_report_csv,
    ("GET", "/market"): get_market, ("GET", "/market.csv"): get_market_csv,
    ("GET", "/admin/invites"): get_admin_invites, ("POST", "/admin/invites"): post_admin_invites,
    ("GET", "/admin/orgs"): get_admin_orgs, ("POST", "/admin/orgs"): post_admin_orgs,
    ("GET", "/admin/submissions"): get_admin_subs, ("POST", "/admin/submissions"): post_admin_subs,
    ("GET", "/admin/health"): get_admin_health,
}


def create_server(cfg: dict, db_path, host="127.0.0.1", port=8080, behind_proxy=False) -> ThreadingHTTPServer:
    app = App(cfg, db_path, behind_proxy)
    srv = ThreadingHTTPServer((host, port), make_handler(app))
    srv.app = app
    srv.daemon_threads = True
    return srv


def serve(cfg: dict, db_path, host="127.0.0.1", port=8080, behind_proxy=False) -> None:
    srv = create_server(cfg, db_path, host, port, behind_proxy)
    print(f"Платформа участников: http://{host}:{srv.server_address[1]}  (HTTPS — через обратный прокси; --behind-proxy включает Secure-cookie)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
