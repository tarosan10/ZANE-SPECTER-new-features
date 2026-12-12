"""Session helpers and role decorators.

The session holds: user_id, role ('admin' | 'client' | 'lawyer'), lawyer_type
('General Attorney' | 'Managing Partner' for lawyers, otherwise None), and
user_name (display only, for the navbar).

Use the decorators UNDER @bp.route:

    @bp.route("/")
    @admin_required
    def home(): ...
"""
from functools import wraps

from flask import abort, flash, redirect, session, url_for

# (role, lawyer_type) -> endpoint of that role's home page
_HOME = {
    ("admin", None): "admin.home",
    ("client", None): "client.home",
    ("lawyer", "General Attorney"): "attorney.home",
    ("lawyer", "Managing Partner"): "partner.home",
}

# (role, lawyer_type) -> (label shown in the navbar, CSS class suffix)
_LABELS = {
    ("admin", None): ("Admin", "admin"),
    ("client", None): ("Client", "client"),
    ("lawyer", "General Attorney"): ("General Attorney", "general-attorney"),
    ("lawyer", "Managing Partner"): ("Managing Partner", "managing-partner"),
}


def home_endpoint_for(role, lawyer_type):
    """Endpoint name of the home page for this role, or None if the role is unknown."""
    if role != "lawyer":
        lawyer_type = None
    return _HOME.get((role, lawyer_type))


def home_endpoint():
    """Home endpoint for the logged-in user (from the session), or None."""
    return home_endpoint_for(session.get("role"), session.get("lawyer_type"))


def current_user():
    """Dict describing the logged-in user for templates, or None when logged out."""
    if "user_id" not in session:
        return None
    role = session.get("role")
    lawyer_type = session.get("lawyer_type") if role == "lawyer" else None
    endpoint = home_endpoint_for(role, lawyer_type)
    if endpoint is None:
        return None
    label, css_role = _LABELS[(role, lawyer_type)]
    return {
        "user_id": session["user_id"],
        "name": session.get("user_name", ""),
        "role": role,
        "lawyer_type": lawyer_type,
        "role_label": label,
        "css_role": css_role,
        "home_endpoint": endpoint,
    }


def role_required(role, lawyer_type=None):
    """Decorator factory: only the given role (and lawyer_type, if given) may open the view.

    Not logged in -> redirect to the login page.
    Logged in with the wrong role or lawyer_type -> 403 error page.
    """

    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if "user_id" not in session:
                flash("Please log in to continue.", "info")
                return redirect(url_for("auth.login"))
            if session.get("role") != role:
                abort(403)
            if lawyer_type is not None and session.get("lawyer_type") != lawyer_type:
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


# Ready-made decorators, one per kind of user
admin_required = role_required("admin")
client_required = role_required("client")
attorney_required = role_required("lawyer", "General Attorney")
partner_required = role_required("lawyer", "Managing Partner")
