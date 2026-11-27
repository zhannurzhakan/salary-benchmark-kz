"""DDL for the participant pool. Executed from sbench.db.connect (CREATE IF NOT EXISTS: safe to re-run).

Anonymity by design: pool tables reference organisations only by an opaque `org_code`;
legal name / BIN / contact live in `orgs_private` and are never joined into aggregates or reports."""

SCHEMA = """
CREATE TABLE IF NOT EXISTS orgs (
  code TEXT PRIMARY KEY,
  industry TEXT,
  region TEXT,
  size_band TEXT,
  status TEXT NOT NULL DEFAULT 'pending',      -- pending | approved | suspended
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS orgs_private (
  org_code TEXT PRIMARY KEY,
  legal_name TEXT,
  bin TEXT,
  contact TEXT
);
CREATE TABLE IF NOT EXISTS submissions (
  id INTEGER PRIMARY KEY,
  org_code TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  filename TEXT,
  effective_date TEXT NOT NULL,
  uploaded_at TEXT,
  status TEXT NOT NULL DEFAULT 'active',        -- active | revoked
  n_rows INTEGER
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_sub_active ON submissions(org_code, sha256) WHERE status = 'active';
CREATE TABLE IF NOT EXISTS pool_rows (
  id INTEGER PRIMARY KEY,
  submission_id INTEGER NOT NULL,
  org_code TEXT NOT NULL,
  row_no INTEGER,
  title_raw TEXT,
  title_norm TEXT,
  role TEXT,
  category TEXT,
  level TEXT,
  grade TEXT,
  headcount INTEGER NOT NULL DEFAULT 1,
  kind TEXT NOT NULL,                           -- salary | range | both
  kzt_salary REAL,
  kzt_min REAL,
  kzt_mid REAL,
  kzt_max REAL,
  bonus_target_pct REAL,
  allowances REAL,
  benefits TEXT DEFAULT '[]',
  effective_date TEXT NOT NULL,
  map_status TEXT NOT NULL,                     -- confirmed | auto | review | unmapped
  map_score REAL
);
CREATE INDEX IF NOT EXISTS ix_pool_org ON pool_rows(org_code);
CREATE INDEX IF NOT EXISTS ix_pool_sub ON pool_rows(submission_id);
CREATE INDEX IF NOT EXISTS ix_pool_title ON pool_rows(org_code, title_norm);
CREATE TABLE IF NOT EXISTS mappings (
  org_code TEXT NOT NULL,
  title_norm TEXT NOT NULL,
  role TEXT NOT NULL,
  category TEXT NOT NULL,
  confirmed_at TEXT,
  PRIMARY KEY (org_code, title_norm)
);
"""
