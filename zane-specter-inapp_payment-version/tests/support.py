"""Test helpers: runs the real Flask app against an in-memory SQLite copy of
sql/schema.sql + sql/seed.sql, with a tiny fake `mysql.connector`.

This is a stand-in for MySQL, NOT a replacement for it. It checks the app logic
(validation, transactions, ownership, roles, CSRF). It cannot catch MySQL-only
problems, so run the app against real MySQL at least once as well.

Run from the project root:   python -m unittest discover -s tests -v
(pytest also works:           python -m pytest tests)
"""
import io
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import types
import unittest
from decimal import Decimal
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("SECRET_KEY", "test-secret-key-0123456789abcdef")

_TMP = Path(tempfile.mkdtemp(prefix="zs_tests_"))
_state = {"path": None}


# ---------------------------------------------------------------- database
def _sqlite_schema():
    """schema.sql with the MySQL-only syntax translated to SQLite."""
    s = (ROOT / "sql" / "schema.sql").read_text(encoding="utf-8")
    s = re.sub(r"^(DROP DATABASE|CREATE DATABASE|USE) .*?;\s*$", "", s, flags=re.M)
    s = re.sub(r"\)\s*ENGINE\s*=\s*InnoDB;", ");", s)
    s = s.replace("INT AUTO_INCREMENT PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT")
    return re.sub(r"ENUM\([^)]*\)", "TEXT", s)


def _sqlite_seed():
    """seed.sql up to (not including) the verification queries."""
    s = (ROOT / "sql" / "seed.sql").read_text(encoding="utf-8")
    s = s[: s.index("-- VERIFICATION:")]
    s = re.sub(r"^USE .*?;\s*$", "", s, flags=re.M)
    return s.replace("START TRANSACTION;", "BEGIN;")


def _template_db():
    path = _TMP / "template.db"
    if not path.exists():
        con = sqlite3.connect(path)
        con.executescript(_sqlite_schema())
        con.executescript(_sqlite_seed())
        con.commit()
        con.close()
    return path


# ------------------------------------------------------ fake mysql.connector
class _Cursor:
    def __init__(self, con, dictionary):
        self._c = con.cursor()
        self._dict = dictionary

    def execute(self, sql, params=()):
        sql = sql.replace(" FOR UPDATE", "").replace("%s", "?").replace("CURDATE()", "date('now')").replace("NOW()", "datetime('now')")
        params = tuple(float(p) if isinstance(p, Decimal) else p for p in params)
        self._c.execute(sql, params)

    def fetchone(self):
        row = self._c.fetchone()
        return dict(row) if (row is not None and self._dict) else row

    def fetchall(self):
        rows = self._c.fetchall()
        return [dict(r) for r in rows] if self._dict else rows

    @property
    def lastrowid(self):
        return self._c.lastrowid

    @property
    def rowcount(self):
        return self._c.rowcount

    def close(self):
        self._c.close()


class _Connection:
    def __init__(self):
        self._con = sqlite3.connect(_state["path"])
        self._con.row_factory = sqlite3.Row
        self._con.execute("PRAGMA foreign_keys = ON")

    def cursor(self, dictionary=False):
        return _Cursor(self._con, dictionary)

    def commit(self):
        self._con.commit()

    def rollback(self):
        self._con.rollback()

    def close(self):
        self._con.close()


def _install_fake_driver():
    mysql = types.ModuleType("mysql")
    connector = types.ModuleType("mysql.connector")
    connector.connect = lambda **kwargs: _Connection()
    connector.Error = Exception
    mysql.connector = connector
    sys.modules["mysql"] = mysql
    sys.modules["mysql.connector"] = connector


_install_fake_driver()
sys.path.insert(0, str(ROOT))
import logging  # noqa: E402

import app as app_module  # noqa: E402

flask_app = app_module.app
flask_app.config["PROPAGATE_EXCEPTIONS"] = False
logging.getLogger("app").setLevel(logging.CRITICAL)  # hide expected error tracebacks

DEMO_PASSWORD = "ChangeMe123!"

# A tiny but valid-looking PDF (starts with the %PDF- signature), and a helper that
# builds the (file, filename) pair the Flask test client sends as an upload.
PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"


def pdf_upload(name="contract.pdf", data=PDF_BYTES):
    return (io.BytesIO(data), name)

RAFIQ = "rafiq@acmeholdings.test"      # client, Acme
NADIA = "nadia@brightpath.test"        # client, BrightPath
MAYA = "maya.chen@zanespecter.test"    # General Attorney
OMAR = "omar.farouk@zanespecter.test"  # General Attorney
ELENA = "elena.marsh@zanespecter.test" # Managing Partner
ADMIN = "admin@zanespecter.test"


class AppTestCase(unittest.TestCase):
    """Fresh database for every test; helpers for login, CSRF and direct SQL."""

    def setUp(self):
        self.db_path = _TMP / f"{self.id()}.db"
        shutil.copy(_template_db(), self.db_path)
        _state["path"] = self.db_path
        self.app = flask_app

    def tearDown(self):
        self.db_path.unlink(missing_ok=True)

    # direct SQL, bypassing the app (test helper only)
    def q(self, sql, params=()):
        con = sqlite3.connect(self.db_path)
        try:
            return con.execute(sql, params).fetchall()
        finally:
            con.close()

    def run_sql(self, sql, params=()):
        con = sqlite3.connect(self.db_path)
        try:
            con.execute("PRAGMA foreign_keys = ON")
            con.execute(sql, params)
            con.commit()
        finally:
            con.close()

    def uid(self, email):
        return self.q("SELECT user_id FROM `USER` WHERE email = ?", (email,))[0][0]

    def review_id(self, title):
        return self.q("SELECT review_id FROM DOC_REVIEW WHERE title = ?", (title,))[0][0]

    # web helpers
    def login(self, email):
        client = self.app.test_client()
        page = client.get("/login").get_data(as_text=True)
        token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
        response = client.post("/login", data={"email": email, "password": DEMO_PASSWORD, "csrf_token": token})
        self.assertEqual(response.status_code, 302, f"login failed for {email}")
        return client

    def csrf(self, client):
        with client.session_transaction() as s:
            token = s.get("_csrf_token")
        if not token:
            page = client.get("/", follow_redirects=True).get_data(as_text=True)
            token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
        return token

    def post(self, client, path, data=None, token=True, **kwargs):
        data = dict(data or {})
        if token:
            data["csrf_token"] = self.csrf(client)
        return client.post(path, data=data, **kwargs)

    def html(self, response):
        return response.get_data(as_text=True)
