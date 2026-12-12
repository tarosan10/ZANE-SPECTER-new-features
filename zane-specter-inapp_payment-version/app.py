"""ZANE-SPECTER Law Firm Management System: Flask application.

Run (see CLAUDE.md, section "How to run"):
    flask --app app run          or          python app.py
"""
import os

from flask import Flask, render_template
from werkzeug.exceptions import HTTPException

import config
from access import current_user
from routes import admin, attorney, auth, client, doc_reviews, partner, payments
from security import init_security

# Friendly text for each error page (never shows internal details)
_ERRORS = {
    400: ("Request could not be verified",
          "Your session may have expired, or the form was not valid. "
          "Go back, reload the page and try again."),
    403: ("Access denied", "You do not have permission to open this page."),
    404: ("Page not found", "The page you asked for does not exist."),
    405: ("Method not allowed", "That action is not allowed on this page."),
    413: ("File too large", "The upload is too large. PDF documents can be at most 5 MB."),
    500: ("Something went wrong",
          "An unexpected error occurred. Please try again in a moment."),
}


def create_app():
    """Build and configure the Flask application."""
    app = Flask(__name__)
    app.config.from_object(config)

    init_security(app)  # CSRF check on every POST + security headers

    @app.context_processor
    def inject_current_user():
        # Makes current_user (or None) available in every template
        return {"current_user": current_user()}

    for module in (auth, admin, client, attorney, partner, doc_reviews, payments):
        app.register_blueprint(module.bp)

    def render_error(code):
        title, message = _ERRORS.get(code, ("Error", "The request could not be completed."))
        return render_template("error.html", code=code, title=title, message=message), code

    @app.errorhandler(HTTPException)
    def handle_http_error(error):
        return render_error(error.code)

    @app.errorhandler(Exception)
    def handle_unexpected_error(error):
        # Full details go to the server log only, never to the browser
        app.logger.exception("Unhandled error: %s", error)
        return render_error(500)

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "").strip().lower() in ("1", "true", "yes", "on"))
