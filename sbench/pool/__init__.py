"""Pool of salary data contributed by registered participant organisations ("employer exchange").

Modules: schema (DDL), orgs, template (CSV/XLSX template + parsing), validate, mapping, ingest,
aggregate (org-level reduction + publication rules), report (aggregates / per-org report).
Pool data is kept strictly apart from the vacancy layer (`observations`)."""
