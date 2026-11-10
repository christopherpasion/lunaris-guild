# tests/__init__.py
# Universal test environment isolation initializer.
# Ensures that all test executions (pytest, python -m unittest, or direct imports)
# fail closed against production Supabase and production Google Sheets.

import os

PRODUCTION_PROJECT_ID = "tfqhplolzyntugivmens"
PRODUCTION_SHEET_ID = "1nWIQPI5rvgNfgCEFFtTO9D1TBqtfoVpVGFrhqrMS1dE"
DISPOSABLE_STAGING_SHEET_ID = "1uArTLErOlWqydv_so6VEw-jjMBPSwmIJ-NOLPsv-Ff4"

# Set ENVIRONMENT to test if not explicitly set
if not os.environ.get("ENVIRONMENT") or os.environ.get("ENVIRONMENT").lower() not in ("test", "testing", "staging"):
    os.environ["ENVIRONMENT"] = "test"

# Neutralize production DATABASE_URL in test processes to a safe mock DSN
if PRODUCTION_PROJECT_ID in os.environ.get("DATABASE_URL", ""):
    os.environ["DATABASE_URL"] = "postgresql://mock_test_user:mock_test_pass@localhost:5432/mock_test_db"

# Neutralize discrete production credentials to prevent fallback connections
os.environ["SUPABASE_DB_PASS"] = ""
os.environ["SUPABASE_KEY"] = "mock_test_key"
os.environ["SUPABASE_URL"] = "http://localhost:54321"

# Neutralize production Master Roster Sheet ID
if os.environ.get("MASTER_ROSTER_SHEET_ID") == PRODUCTION_SHEET_ID or not os.environ.get("MASTER_ROSTER_SHEET_ID"):
    os.environ["MASTER_ROSTER_SHEET_ID"] = DISPOSABLE_STAGING_SHEET_ID
