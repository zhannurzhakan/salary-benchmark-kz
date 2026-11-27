import copy
import http.client
import io
import re
import sys
import tempfile
import threading
import unittest
import zipfile
from datetime import date
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sbench import config, db
from sbench.pool import ingest, orgs
from sbench.web import auth
from sbench.web.server import create_server

PW = "correct horse battery"
TODAY = date.today()
CSV = "title;headcount;salary;gross\nЮрисконсульт;1;{};gross\n"


def multipart(fields, files):
    b = "----testboundary"
    out = b""
    for k, v in fields.items():
        out += f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    for k, (name, data) in files.items():
        out += f'--{b}\r\nContent-Disposition: form-data; name="{k}"; filename="{name}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode() + data + b"\r\n"
    return out + f"--{b}--\r\n".encode(), f"multipart/form-data; boundary={b}"


class Client:
    def __init__(self, port):
        self.port, self.sid, self.last = port, None, None

    def req(self, method, path, fields=None, files=None, origin=True, headers=None):
        h = {"Host": f"127.0.0.1:{self.port}"}
        if origin is True:
            h["Origin"] = f"http://127.0.0.1:{self.port}"
        elif origin:
            h["Origin"] = origin
        if self.sid:
            h["Cookie"] = f"sid={self.sid}"
        body = None
        if method == "POST":
            if files:
                body, h["Content-Type"] = multipart(fields or {}, files)
            else:
                import urllib.parse
                body = urllib.parse.urlencode(fields or {}).encode()
                h["Content-Type"] = "application/x-www-form-urlencoded"
        h.update(headers or {})
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        c.request(method, path, body=body, headers=h)
        r = c.getresponse()
        data = r.read().decode("utf-8", "replace")
        sc = r.getheader("Set-Cookie")
        if sc and sc.startswith("sid="):
            self.sid = sc.split(";")[0][4:] or None
        self.last = r
        c.close()
        return r.status, data

    def csrf(self):
        for path in ("/", "/admin/orgs"):
            _, page = self.req("GET", path)
            m = re.search(r'name="csrf" value="([^"]+)"', page)
            if m:
                break
        assert m, page[:300]
        return m.group(1)

    def post(self, path, fields=None, files=None, **kw):
        f = dict(fields or {})
        f.setdefault("csrf", self.csrf())
        return self.req("POST", path, f, files, **kw)

    def login(self, email, pw=PW):
        return self.req("POST", "/login", {"email": email, "password": pw})


class WebBase(unittest.TestCase):
    max_upload_mb = 5

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = copy.deepcopy(config.load())
        self.cfg["web"].update(pbkdf2_iterations=1000, login_max_attempts=3, max_upload_mb=self.max_upload_mb)
        self.dbp = Path(self.tmp.name) / "pool.db"
        self.srv = create_server(self.cfg, self.dbp, "127.0.0.1", 0)
        self.port = self.srv.server_address[1]
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()
        self.con = db.connect(self.dbp)
        self.admin_id = auth.create_admin(self.con, self.cfg, "admin@example.kz", PW)

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.t.join(5)
        self.con.close()
        self.tmp.cleanup()

    def participant(self, n, status="approved"):
        """Directly create an organisation + user (bypasses the registration UI)."""
        code = orgs.create_org(self.con, code=f"ORG-T{n}", industry="Финансы и страхование", region="г. Астана", size_band="51–250",
                               status=status, legal_name=f"Тест {n}", bin="123456789012")
        self.con.execute("INSERT INTO users(email, pw_hash, org_code, role, status, consent_at, created_at) VALUES (?,?,?,?,?,?,?)",
                         (f"p{n}@example.kz", auth.hash_password(PW, self.cfg), code, "participant", status, "x", "x"))
        self.con.commit()
        return Client(self.port), f"p{n}@example.kz", code

    def logged_in(self, n, status="approved"):
        c, email, code = self.participant(n, status)
        self.assertIn(c.login(email)[0], (303, 200))
        return c, code

    def admin(self):
        c = Client(self.port)
        c.login("admin@example.kz")
        return c

    def upload(self, c, body=CSV.format(400000), name="f.csv", eff=None, gross="auto"):
        return c.post("/upload", {"effective": (eff or TODAY).isoformat(), "gross": gross}, {"file": (name, body.encode() if isinstance(body, str) else body)})


class Registration(WebBase):
    def register(self, c, code, email="new@example.kz", pw=PW, **over):
        f = {"code": code, "email": email, "password": pw, "legal_name": "ТОО Тест", "bin": "123456789012", "contact": "Иван",
             "industry": "Образование", "region": "г. Алматы", "size_band": "51–250", "consent": "1"}
        f.update(over)
        return c.req("POST", "/register", f)

    def test_invite_registration_and_approval_flow(self):
        code = auth.create_invite(self.con, self.cfg, self.admin_id, "", "ТОО Тест")
        c = Client(self.port)
        self.assertEqual(c.req("GET", f"/register?code={code}")[0], 200)
        self.assertEqual(self.register(c, code, pw="short")[0], 400)                       # weak password: invitation stays valid
        self.assertEqual(self.register(c, code, consent="")[0], 400)                       # consent is mandatory
        st, page = self.register(c, code)
        self.assertEqual(st, 200)
        self.assertIn("Заявка отправлена", page)
        # the code is single-use
        self.assertEqual(self.register(c, code, email="other@example.kz")[0], 400)
        self.assertIn("недействительно", c.req("GET", f"/register?code={code}")[1])
        # pending user can sign in but cannot upload
        c.login("new@example.kz")
        st, page = c.req("GET", "/upload")
        self.assertEqual(st, 403)
        self.assertIn("Ожидание одобрения", page)
        # admin approves -> upload works
        org = self.con.execute("SELECT org_code FROM users WHERE email='new@example.kz'").fetchone()[0]
        a = self.admin()
        st, _ = a.post("/admin/orgs", {"org_code": org, "action": "approve"})
        self.assertEqual(st, 303)
        self.assertEqual(c.req("GET", "/upload")[0], 200)
        self.assertEqual(self.upload(c)[0], 200)

    def test_expired_and_revoked_invitations_rejected(self):
        code = auth.create_invite(self.con, self.cfg, self.admin_id)
        self.con.execute("UPDATE invites SET expires_at='2020-01-01T00:00:00'")
        self.con.commit()
        self.assertEqual(self.register(Client(self.port), code)[0], 400)
        code2 = auth.create_invite(self.con, self.cfg, self.admin_id)
        a = self.admin()
        iid = self.con.execute("SELECT id FROM invites WHERE code_hash=?", (auth.token_hash(code2),)).fetchone()[0]
        a.post("/admin/invites", {"action": "revoke", "id": str(iid)})
        self.assertEqual(self.register(Client(self.port), code2)[0], 400)

    def test_secrets_are_not_stored_in_clear(self):
        code = auth.create_invite(self.con, self.cfg, self.admin_id)
        self.register(Client(self.port), code)
        h = self.con.execute("SELECT pw_hash FROM users WHERE email='new@example.kz'").fetchone()[0]
        self.assertTrue(h.startswith(("pbkdf2$", "scrypt$")))
        self.assertNotIn(PW, h)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM invites WHERE code_hash=?", (code,)).fetchone()[0], 0)   # only the hash
        c = Client(self.port)
        c.login("new@example.kz")
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM sessions WHERE token_hash=?", (c.sid,)).fetchone()[0], 0)


class AccessControl(WebBase):
    def test_login_required_and_security_headers(self):
        c = Client(self.port)
        st, _ = c.req("GET", "/upload")
        self.assertEqual((st, c.last.getheader("Location")), (303, "/login"))
        st, _ = c.req("GET", "/login")
        h = c.last
        self.assertIn("default-src 'none'", h.getheader("Content-Security-Policy"))
        self.assertNotIn("script-src", h.getheader("Content-Security-Policy"))
        self.assertEqual(h.getheader("X-Content-Type-Options"), "nosniff")
        self.assertEqual(h.getheader("X-Frame-Options"), "DENY")
        self.assertEqual(h.getheader("Referrer-Policy"), "same-origin")     # no-referrer => browsers send "Origin: null" on POST

    def test_cookie_flags(self):
        c, email, _ = self.participant(1)
        c.login(email)
        sc = c.last.getheader("Set-Cookie")
        self.assertIn("HttpOnly", sc)
        self.assertIn("SameSite=Strict", sc)
        self.assertNotIn("Secure", sc)                      # plain HTTP in tests; Secure is added behind a proxy

    def test_wrong_password_and_unknown_user_look_the_same(self):
        c, email, _ = self.participant(1)
        a = c.login(email, "wrong password!!")
        b = Client(self.port).login("nobody@example.kz", "wrong password!!")
        self.assertEqual(a[0], b[0])
        self.assertIn("Неверная почта или пароль", a[1])
        self.assertIn("Неверная почта или пароль", b[1])

    def test_brute_force_lockout(self):
        c, email, _ = self.participant(1)
        for _ in range(3):
            self.assertEqual(c.login(email, "bad password 123")[0], 401)
        st, page = c.login(email, PW)                      # correct password, but the account is throttled
        self.assertEqual(st, 429)
        self.assertIn("Слишком много", page)

    def test_csrf_and_origin_checks(self):
        c, code = self.logged_in(1)
        self.assertEqual(c.req("POST", "/logout", {})[0], 403)                          # no token
        self.assertEqual(c.req("POST", "/logout", {"csrf": "forged"})[0], 403)
        self.assertEqual(c.req("POST", "/logout", {"csrf": c.csrf()}, origin="http://evil.example")[0], 403)   # foreign origin
        self.assertEqual(Client(self.port).req("POST", "/login", {"email": "a@b.kz", "password": "x"}, origin="http://evil.example")[0], 403)
        self.assertEqual(c.post("/logout")[0], 303)

    def test_logout_invalidates_session(self):
        c, _ = self.logged_in(1)
        old = c.sid
        c.post("/logout")
        c.sid = old                                          # replay the stolen cookie
        self.assertEqual((c.req("GET", "/upload")[0]), 303)

    def test_participants_cannot_reach_admin_pages(self):
        c, _ = self.logged_in(1)
        for path in ("/admin/orgs", "/admin/invites", "/admin/submissions", "/admin/health"):
            self.assertEqual(c.req("GET", path)[0], 403, path)
        self.assertEqual(c.post("/admin/orgs", {"org_code": "ORG-T1", "action": "suspend"})[0], 403)
        self.assertEqual(c.post("/admin/invites", {"action": "create"})[0], 403)

    def test_suspended_organisation_loses_access(self):
        c, code = self.logged_in(1)
        self.assertEqual(c.req("GET", "/upload")[0], 200)
        auth.set_org_approval(self.con, code, False, self.admin_id)
        self.assertNotEqual(c.req("GET", "/upload")[0], 200)       # session is rejected for suspended users


class Uploads(WebBase):
    def test_upload_ok_and_rejected_with_row_numbers(self):
        c, code = self.logged_in(1)
        st, page = self.upload(c)
        self.assertEqual(st, 200)
        self.assertIn("Загружено строк: 1", page)
        st, page = self.upload(c, "title;headcount;salary;gross\n;1;400000;gross\nАудитор;1;50000;gross\n")
        self.assertEqual(st, 422)
        self.assertIn("ничего не сохранено", page)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM pool_rows").fetchone()[0], 1)       # all-or-nothing

    def test_html_in_titles_is_escaped(self):
        c, code = self.logged_in(1)
        self.upload(c, 'title;headcount;salary;gross\n<script>alert(1)</script>;1;400000;gross\n')
        _, page = c.req("GET", "/report")
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        st, page = self.upload(c, 'title;headcount;salary;gross\n"><img src=x onerror=1>;1;5;gross\n')   # error messages are escaped too
        self.assertNotIn("<img src=x", page)

    def test_hostile_xlsx_via_web(self):
        c, _ = self.logged_in(1)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("xl/junk.bin", b"\0" * 70_000_000)
        st, page = self.upload(c, buf.getvalue(), name="b.xlsx")
        self.assertEqual(st, 422)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM submissions").fetchone()[0], 0)

    def test_oversized_upload_refused(self):
        cfg2 = copy.deepcopy(self.cfg)
        cfg2["web"]["max_upload_mb"] = 0.001
        srv2 = create_server(cfg2, self.dbp, "127.0.0.1", 0)
        t2 = threading.Thread(target=srv2.serve_forever, daemon=True)
        t2.start()
        try:
            c, email, _ = self.participant(1)
            c.port = srv2.server_address[1]
            c.login(email)
            st, _ = self.upload(c, "title;headcount;salary;gross\n" + "Юрисконсульт;1;400000;gross\n" * 400)
            self.assertEqual(st, 413)
        finally:
            srv2.shutdown()
            srv2.server_close()
            t2.join(5)

    def test_mapping_confirmation_via_web(self):
        c, code = self.logged_in(1)
        self.upload(c, "title;headcount;salary;gross\nДежурный по станции;2;300000;gross\n")
        st, page = c.req("GET", "/mapping")
        self.assertEqual(st, 200)
        self.assertIn("Дежурный по станции", page)
        st, page = c.post("/mapping", {"title_0": "дежурный по станции", "role_0": "Диспетчер"})
        self.assertIn("Сохранено ролей: 1", page)
        self.assertEqual(self.con.execute("SELECT map_status FROM pool_rows").fetchone()[0], "confirmed")
        st, _ = c.post("/mapping", {"title_0": "дежурный по станции", "role_0": "Такой роли нет"})
        self.assertIn("отклонено: 1", _)


class Privacy(WebBase):
    def fill_pool(self, n, skip=None):
        """n other organisations each upload one 'Юрисконсульт' salary directly."""
        for i in range(10, 10 + n):
            _, _, code = self.participant(i)
            ingest.import_bytes(self.cfg, self.con, code, CSV.format(300000 + (i - 10) * 50000).encode(), "f.csv", TODAY, None)

    def test_market_is_gated_until_own_upload(self):
        c, code = self.logged_in(1)
        self.assertIn("пока закрыты", c.req("GET", "/market")[1])
        self.assertEqual(c.req("GET", "/report")[0], 403)
        self.upload(c)
        self.assertEqual(c.req("GET", "/market")[0], 200)

    def test_market_shows_nothing_below_threshold_and_never_org_codes(self):
        self.fill_pool(3)                                     # 3 others + me = 4 organisations: below 5
        c, code = self.logged_in(1)
        self.upload(c, CSV.format(333333))
        st, page = c.req("GET", "/market")
        self.assertNotIn("333", page)
        self.assertIn("не менее чем от 5 организаций", page)
        self.assertNotIn("ORG-", page)

    def test_market_published_with_five_organisations_without_leaks(self):
        self.fill_pool(4)                                     # 4 others + me = 5
        c, code = self.logged_in(1)
        self.upload(c, CSV.format(777777))
        st, page = c.req("GET", "/market")
        self.assertIn("Юрисконсульт", page)
        self.assertNotIn("ORG-", page)
        self.assertNotIn("777 777", page)                    # my own value is not shown as such: only the pooled percentiles
        st, csv_text = c.req("GET", "/market.csv")
        self.assertEqual(st, 200)
        self.assertNotIn("ORG-", csv_text)
        for private in ("Тест 10", "123456789012"):
            self.assertNotIn(private, page + csv_text)

    def test_participant_sees_only_own_positions(self):
        a, _ = self.logged_in(1)
        b, _ = self.logged_in(2)
        self.upload(a, "title;headcount;salary;gross\nСекретная должность A;1;400000;gross\n")
        self.upload(b, "title;headcount;salary;gross\nДолжность B;1;410000;gross\n")
        _, ra = a.req("GET", "/report")
        _, rb = b.req("GET", "/report")
        self.assertIn("Секретная должность A", ra)
        self.assertNotIn("Должность B", ra)
        self.assertNotIn("Секретная должность A", rb)
        _, dash = b.req("GET", "/")
        self.assertNotIn("ORG-T1", dash)

    def test_admin_sees_private_profile_but_participants_never(self):
        c, code = self.logged_in(1)
        a = self.admin()
        _, page = a.req("GET", "/admin/orgs")
        self.assertIn("123456789012", page)
        self.assertNotIn("123456789012", c.req("GET", "/")[1])

    def test_revoked_submission_leaves_the_pool(self):
        self.fill_pool(4)
        c, code = self.logged_in(1)
        self.upload(c)
        self.assertIn("Юрисконсульт", c.req("GET", "/market")[1])
        a = self.admin()
        sid = self.con.execute("SELECT id FROM submissions WHERE org_code=?", (code,)).fetchone()[0]
        a.post("/admin/submissions", {"id": str(sid)})
        d = Client(self.port)
        d.login("p10@example.kz")
        self.assertNotIn("Юрисконсульт</td>", d.req("GET", "/market")[1])        # 4 organisations left: withheld again


if __name__ == "__main__":
    unittest.main()
