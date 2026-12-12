"""Generate and verify werkzeug password hashes for the demo accounts in sql/seed.sql.

Usage:
    python gen_hashes.py            # print one fresh hash per demo account
    python gen_hashes.py --check    # verify every demo hash in sql/seed.sql

All demo accounts share the demo password below. Each account still gets its
own hash because werkzeug salts every hash.
"""
import re
import sys
from pathlib import Path

from werkzeug.security import check_password_hash, generate_password_hash

DEMO_PASSWORD = "ChangeMe123!"

# Demo accounts, in the order they appear in sql/seed.sql.
DEMO_EMAILS = [
    "admin@zanespecter.test",
    "rafiq@acmeholdings.test",
    "nadia@brightpath.test",
    "maya.chen@zanespecter.test",
    "omar.farouk@zanespecter.test",
    "elena.marsh@zanespecter.test",
]

SEED_PATH = Path(__file__).parent / "sql" / "seed.sql"

# Matches the USER rows in seed.sql:  ('Name', 'email', 'role', 'hash')
USER_ROW = re.compile(r"'([^']+@[^']+)',\s*'(?:admin|client|lawyer)',\s*'([^']+)'")


def generate_all():
    """Return {email: fresh werkzeug hash of DEMO_PASSWORD} for every demo account."""
    return {email: generate_password_hash(DEMO_PASSWORD) for email in DEMO_EMAILS}


def check_seed():
    """Verify that every demo account in seed.sql has a hash matching DEMO_PASSWORD."""
    rows = dict(USER_ROW.findall(SEED_PATH.read_text(encoding="utf-8")))
    ok = True
    for email in DEMO_EMAILS:
        hashed = rows.get(email)
        if hashed is None:
            print(f"MISSING  {email}")
            ok = False
        elif check_password_hash(hashed, DEMO_PASSWORD):
            print(f"OK       {email}")
        else:
            print(f"BAD HASH {email}")
            ok = False
    extra = set(rows) - set(DEMO_EMAILS)
    for email in sorted(extra):
        print(f"UNKNOWN  {email} (not in DEMO_EMAILS)")
        ok = False
    return ok


if __name__ == "__main__":
    if "--check" in sys.argv:
        sys.exit(0 if check_seed() else 1)
    for email, hashed in generate_all().items():
        print(f"{email}\t{hashed}")
