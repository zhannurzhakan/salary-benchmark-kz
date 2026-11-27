"""Accounts, invitations, sessions and audit trail of the participant platform."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  pw_hash TEXT NOT NULL,
  org_code TEXT,
  role TEXT NOT NULL DEFAULT 'participant',      -- participant | admin
  status TEXT NOT NULL DEFAULT 'pending',        -- pending | approved | suspended
  consent_at TEXT,
  created_at TEXT,
  last_login TEXT
);
CREATE TABLE IF NOT EXISTS invites (
  id INTEGER PRIMARY KEY,
  code_hash TEXT NOT NULL UNIQUE,
  email_hint TEXT,
  org_label TEXT,
  expires_at TEXT NOT NULL,
  used_at TEXT,
  revoked_at TEXT,
  created_by INTEGER,
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL,
  csrf TEXT NOT NULL,
  expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS login_attempts (
  id INTEGER PRIMARY KEY,
  email TEXT,
  ip TEXT,
  ts TEXT,
  ok INTEGER
);
CREATE INDEX IF NOT EXISTS ix_login_email ON login_attempts(email, ts);
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY,
  ts TEXT,
  user_id INTEGER,
  action TEXT,
  detail TEXT
);
"""


def ensure(con) -> None:
    con.executescript(SCHEMA)
