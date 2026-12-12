"""Hand-written CSRF protection and security headers (no Flask extensions).

CSRF: a random token is kept in the session. Every POST/PUT/PATCH/DELETE must send
the same token, either as the form field "csrf_token" or the header "X-CSRF-Token".
Templates add it to every POST form with:

    <input type="hidden" name="csrf_token" value="{{ csrf_token() }}">

The check runs before every request, so it also covers the login form.
"""
import hmac
import secrets

from flask import abort, request, session

CSRF_SESSION_KEY = "_csrf_token"
_SAFE_METHODS = {"GET", "HEAD", "OPTIONS", "TRACE"}

# Scripts, styles, images and fonts only from this site; no inline code; no framing.
_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'self'; "
    "form-action 'self'; frame-ancestors 'none'"
)


def csrf_token():
    """Return this session's CSRF token, creating it on first use."""
    token = session.get(CSRF_SESSION_KEY)
    if not token:
        token = secrets.token_urlsafe(32)
        session[CSRF_SESSION_KEY] = token
    return token


def verify_csrf():
    """before_request hook: reject state-changing requests without a valid token (400)."""
    if request.method in _SAFE_METHODS:
        return
    expected = session.get(CSRF_SESSION_KEY, "")
    sent = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token", "")
    if not expected or not sent:
        abort(400)
    # Constant-time comparison so the token cannot be guessed byte by byte
    if not hmac.compare_digest(sent.encode("utf-8"), expected.encode("utf-8")):
        abort(400)


def add_security_headers(response, send_hsts=False):
    """after_request hook: attach security headers to every response."""
    response.headers["Content-Security-Policy"] = _CSP
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    # Dynamic pages are never cached, so the Back button cannot show a page after logout
    if request.endpoint != "static":
        response.headers["Cache-Control"] = "no-store"
    # HSTS only makes sense (and is only sent) when the site is served over HTTPS
    if send_hsts:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


def init_security(app):
    """Register the CSRF check, the header hook and the csrf_token() template function."""
    app.before_request(verify_csrf)

    @app.after_request
    def _headers(response):
        return add_security_headers(response, app.config.get("SESSION_COOKIE_SECURE", False))

    app.jinja_env.globals["csrf_token"] = csrf_token
