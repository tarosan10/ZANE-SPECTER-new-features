"""Application settings, read from environment variables (nothing secret is stored in code).

Required:
    SECRET_KEY       signs the session cookie and CSRF tokens (at least 16 characters)

Optional (default in brackets):
    DB_HOST [localhost]   DB_PORT [3306]   DB_USER [root]
    DB_PASSWORD [empty]   DB_NAME [zane_specter]
    COOKIE_SECURE [off]   set to 1 when the site is served over HTTPS
    DOC_REVIEW_FEE [50]   flat fee for a document review invoice (Feature 6)
    FLASK_DEBUG [off]     set to 1 for the debugger and auto-reload while developing
"""
import os
from datetime import timedelta
from decimal import Decimal


def _flag(name):
    """True when the environment variable is set to 1/true/yes/on."""
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


SECRET_KEY = os.environ.get("SECRET_KEY", "")
if len(SECRET_KEY) < 16:
    raise RuntimeError(
        "SECRET_KEY is missing or too short (need at least 16 characters).\n"
        "Generate one with:\n"
        '    python -c "import secrets; print(secrets.token_hex(32))"\n'
        "and set it in the environment, e.g.  export SECRET_KEY=<the value>"
    )

# Database connection (used by db.py)
DB_HOST = os.environ.get("DB_HOST", "localhost")
DB_PORT = int(os.environ.get("DB_PORT", "3306"))
DB_USER = os.environ.get("DB_USER", "root")
DB_PASSWORD = os.environ.get("DB_PASSWORD", "")
DB_NAME = os.environ.get("DB_NAME", "zane_specter")

# Business constant (decision: a constant in config.py, default 50)
DOC_REVIEW_FEE = Decimal(os.environ.get("DOC_REVIEW_FEE", "50"))

# Flask session cookie hardening
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = _flag("COOKIE_SECURE")
PERMANENT_SESSION_LIFETIME = timedelta(hours=2)

# Uploaded doc review PDFs: at most 5 MB each. The request limit is a little higher so the
# form fields and multipart overhead fit; anything bigger is refused with a 413 page.
DOC_MAX_BYTES = 5 * 1024 * 1024
MAX_CONTENT_LENGTH = DOC_MAX_BYTES + 1024 * 1024
