"""Admin pages. Only the home page exists so far; features are added later."""
from flask import Blueprint, render_template

from access import admin_required

bp = Blueprint("admin", __name__, url_prefix="/admin")


@bp.route("/")
@admin_required
def home():
    """Home page for the Admin role."""
    return render_template("admin/home.html")
