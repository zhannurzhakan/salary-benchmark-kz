"""Accounts, passwords, sessions, invitations, login throttling, audit trail.

Secrets are never stored in clear: passwords are salted+stretched (scrypt when the interpreter has it, otherwise
PBKDF2-HMAC-SHA256, 600k iterations); session tokens and invitation codes are stored as SHA-256 hashes."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone

from ..pool import orgs

_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")
_DUMMY = None


def now() -> datetime:
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


# ---------------------------------------------------------------- passwords
def hash_password(password: str, cfg: dict) -> str:
    salt = secrets.token_bytes(16)
    if hasattr(hashlib, "scrypt"):
        h = hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
        return f"scrypt${2 ** 14}${8}${1}${salt.hex()}${h.hex()}"
    it = int(cfg["web"]["pbkdf2_iterations"])
    h = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, it, 32)
    return f"pbkdf2${it}${salt.hex()}${h.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        parts = stored.split("$")
        if parts[0] == "scrypt":
            n, r, p, salt, h = int(parts[1]), int(parts[2]), int(parts[3]), bytes.fromhex(parts[4]), bytes.fromhex(parts[5])
            calc = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=len(h))
        elif parts[0] == "pbkdf2":
            salt, h = bytes.fromhex(parts[2]), bytes.fromhex(parts[3])
            calc = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, int(parts[1]), len(h))
        else:
            return False
        return hmac.compare_digest(calc, h)
    except (ValueError, IndexError, AttributeError):
        return False


def password_problem(password: str, email: str, cfg: dict):
    n = cfg["web"]["min_password_len"]
    if len(password) < n:
        return f"Пароль должен быть не короче {n} символов"
    if len(set(password)) < 5:
        return "Пароль слишком простой"
    if email and email.split("@")[0].lower() in password.lower() and len(email.split("@")[0]) >= 4:
        return "Пароль не должен содержать часть почты"
    return None


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# ---------------------------------------------------------------- audit
def audit(con, user_id, action: str, detail: str = "") -> None:
    con.execute("INSERT INTO audit_log(ts, user_id, action, detail) VALUES (?,?,?,?)", (iso(now()), user_id, action, detail[:500]))
    con.commit()


# ---------------------------------------------------------------- login + throttling
def _locked(con, cfg, email: str, ip: str) -> bool:
    since = iso(now() - timedelta(minutes=cfg["web"]["lockout_minutes"]))
    mx = cfg["web"]["login_max_attempts"]
    by_mail = con.execute("SELECT COUNT(*) FROM login_attempts WHERE email=? AND ok=0 AND ts>=?", (email, since)).fetchone()[0]
    by_ip = con.execute("SELECT COUNT(*) FROM login_attempts WHERE ip=? AND ok=0 AND ts>=?", (ip, since)).fetchone()[0]
    return by_mail >= mx or by_ip >= mx * 4


def login(con, cfg, email: str, password: str, ip: str):
    """-> (user_row | None, error | None). Same message for unknown account and wrong password."""
    global _DUMMY
    email = (email or "").strip().lower()
    if _locked(con, cfg, email, ip):
        return None, "Слишком много неудачных попыток. Попробуйте позже."
    user = con.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    if user is None:                                   # spend the same time as for a real account
        _DUMMY = _DUMMY or hash_password("dummy-password", cfg)
        verify_password(password or "", _DUMMY)
        ok = False
    else:
        ok = verify_password(password or "", user["pw_hash"])
    con.execute("INSERT INTO login_attempts(email, ip, ts, ok) VALUES (?,?,?,?)", (email, ip, iso(now()), 1 if ok else 0))
    if ok:
        con.execute("DELETE FROM login_attempts WHERE email=? AND ok=0", (email,))
        con.execute("UPDATE users SET last_login=? WHERE id=?", (iso(now()), user["id"]))
    con.commit()
    if not ok:
        return None, "Неверная почта или пароль"
    if user["status"] == "suspended":
        return None, "Доступ приостановлен. Обратитесь к администратору."
    return user, None


# ---------------------------------------------------------------- sessions
def create_session(con, cfg, user_id: int):
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    exp = iso(now() + timedelta(hours=cfg["web"]["session_hours"]))
    con.execute("DELETE FROM sessions WHERE expires_at<?", (iso(now()),))
    con.execute("INSERT INTO sessions(token_hash, user_id, csrf, expires_at) VALUES (?,?,?,?)", (token_hash(token), user_id, csrf, exp))
    con.commit()
    return token, csrf


def session_user(con, token: str):
    """-> dict(user fields + 'csrf') or None."""
    if not token:
        return None
    row = con.execute("SELECT u.*, s.csrf AS csrf FROM sessions s JOIN users u ON u.id=s.user_id "
                      "WHERE s.token_hash=? AND s.expires_at>=? AND u.status<>'suspended'", (token_hash(token), iso(now()))).fetchone()
    return dict(row) if row else None


def destroy_session(con, token: str) -> None:
    if token:
        con.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash(token),))
        con.commit()


# ---------------------------------------------------------------- invitations + registration
def create_invite(con, cfg, created_by, email_hint: str = "", org_label: str = "") -> str:
    code = secrets.token_urlsafe(16)
    exp = iso(now() + timedelta(days=cfg["web"]["invite_ttl_days"]))
    con.execute("INSERT INTO invites(code_hash, email_hint, org_label, expires_at, created_by, created_at) VALUES (?,?,?,?,?,?)",
                (token_hash(code), (email_hint or "")[:200], (org_label or "")[:200], exp, created_by, iso(now())))
    con.commit()
    audit(con, created_by, "invite_created", org_label or "")
    return code


def invite_row(con, code: str):
    if not code:
        return None
    return con.execute("SELECT * FROM invites WHERE code_hash=? AND used_at IS NULL AND revoked_at IS NULL AND expires_at>=?",
                       (token_hash(code), iso(now()))).fetchone()


def register(con, cfg, code: str, email: str, password: str, profile: dict):
    """-> (ok, error). Creates a PENDING organisation + PENDING user and burns the invitation, atomically."""
    inv = invite_row(con, code)
    if inv is None:
        return False, "Приглашение недействительно или просрочено"
    email = (email or "").strip().lower()
    if not _EMAIL.match(email):
        return False, "Укажите корректную почту"
    if con.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
        return False, "Эта почта уже зарегистрирована"
    prob = password_problem(password or "", email, cfg)
    if prob:
        return False, prob
    if not profile.get("consent"):
        return False, "Необходимо согласиться с условиями участия"
    legal = (profile.get("legal_name") or "").strip()
    bin_ = re.sub(r"\D", "", profile.get("bin") or "")
    if not legal or len(bin_) != 12:
        return False, "Укажите название организации и БИН (12 цифр)"
    try:
        code_org = orgs.create_org(con, industry=profile.get("industry") or "", region=profile.get("region") or "",
                                   size_band=profile.get("size_band") or "", status="pending", legal_name=legal[:200],
                                   bin=bin_, contact=(profile.get("contact") or "")[:200], commit=False)
        con.execute("INSERT INTO users(email, pw_hash, org_code, role, status, consent_at, created_at) VALUES (?,?,?,?,?,?,?)",
                    (email, hash_password(password, cfg), code_org, "participant", "pending", iso(now()), iso(now())))
        con.execute("UPDATE invites SET used_at=? WHERE id=?", (iso(now()), inv["id"]))
        con.commit()
    except ValueError as e:
        con.rollback()
        return False, str(e)
    except Exception:
        con.rollback()
        return False, "Не удалось завершить регистрацию"
    audit(con, None, "registered", f"{email} -> {code_org}")
    return True, None


def create_admin(con, cfg, email: str, password: str) -> int:
    email = email.strip().lower()
    if not _EMAIL.match(email):
        raise ValueError("некорректная почта")
    prob = password_problem(password, email, cfg)
    if prob:
        raise ValueError(prob)
    cur = con.execute("INSERT INTO users(email, pw_hash, org_code, role, status, consent_at, created_at) VALUES (?,?,?,?,?,?,?)",
                      (email, hash_password(password, cfg), None, "admin", "approved", iso(now()), iso(now())))
    con.commit()
    return cur.lastrowid


def set_org_approval(con, org_code: str, approve: bool, admin_id) -> None:
    status = "approved" if approve else "suspended"
    orgs.set_status(con, org_code, status)
    con.execute("UPDATE users SET status=? WHERE org_code=?", (status, org_code))
    con.commit()
    audit(con, admin_id, "org_approved" if approve else "org_suspended", org_code)
