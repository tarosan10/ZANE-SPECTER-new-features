"""Client pages. Only the home page exists so far; features are added later."""
from flask import Blueprint, render_template

from access import client_required

bp = Blueprint("client", __name__, url_prefix="/client")


@bp.route("/")
@client_required
def home():
    """Home page for the Client role."""
    return render_template("client/home.html")
