"""Managing Partner pages. Only the home page exists so far; features are added later."""
from flask import Blueprint, render_template

from access import partner_required

bp = Blueprint("partner", __name__, url_prefix="/partner")


@bp.route("/")
@partner_required
def home():
    """Home page for the Managing Partner role."""
    return render_template("partner/home.html")
