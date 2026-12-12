"""Login, logout and the root redirect."""
from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from access import home_endpoint, home_endpoint_for
from db import get_connection

bp = Blueprint("auth", __name__)

# Checked when the email is unknown, so "unknown email" and "wrong password"
# take about the same time and give the same message.
_DUMMY_HASH = generate_password_hash("not-a-real-password")
_BAD_LOGIN = "Invalid email or password."


@bp.route("/")
def index():
    """Send logged-in users to their home page and everyone else to the login page."""
    endpoint = home_endpoint() if "user_id" in session else None
    if endpoint:
        return redirect(url_for(endpoint))
    session.clear()
    return redirect(url_for("auth.login"))


@bp.route("/login", methods=["GET", "POST"])
def login():
    """Show the login form (GET) or check email + password (POST)."""
    if "user_id" in session and home_endpoint():
        return redirect(url_for(home_endpoint()))

    if request.method == "GET":
        return render_template("login.html", email="")

    email = request.form.get("email", "").strip()
    password = request.form.get("password", "")
    if not email or not password:
        flash("Enter your email and password.", "error")
        return render_template("login.html", email=email)

    conn = get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        # Find the account with this (UNIQUE) email; LEFT JOIN LAWYER adds lawyer_type
        # for lawyers and NULL for admins and clients.
        cur.execute(
            """
            SELECT u.user_id, u.name, u.role, u.password_hash, l.lawyer_type
            FROM `USER` u
            LEFT JOIN LAWYER l ON l.user_id = u.user_id
            WHERE u.email = %s
            """,
            (email,),
        )
        user = cur.fetchone()
        cur.close()
    finally:
        conn.close()

    password_ok = check_password_hash(user["password_hash"] if user else _DUMMY_HASH, password)
    if user is None or not password_ok:
        flash(_BAD_LOGIN, "error")
        return render_template("login.html", email=email)

    lawyer_type = user["lawyer_type"] if user["role"] == "lawyer" else None
    if home_endpoint_for(user["role"], lawyer_type) is None:
        # e.g. a user with role 'lawyer' but no LAWYER row: refuse rather than guess
        flash("This account is not set up correctly. Please contact the administrator.", "error")
        return render_template("login.html", email=email)

    # Start a fresh session (also rotates the CSRF token) and store who is logged in
    session.clear()
    session["user_id"] = user["user_id"]
    session["role"] = user["role"]
    session["lawyer_type"] = lawyer_type
    session["user_name"] = user["name"]
    session.permanent = True
    return redirect(url_for(home_endpoint()))


@bp.route("/logout", methods=["POST"])
def logout():
    """End the session. POST only, and protected by the CSRF check."""
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("auth.login"))
