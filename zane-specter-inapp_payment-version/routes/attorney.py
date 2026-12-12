"""General Attorney pages.

Feature 7: Doc Review Execution. The attorney sees Pending doc reviews whose
invoice has been verified as Paid, accepts one, downloads and reads the client's PDF and submits
feedback. Feature 8 (leave) is added here later.
"""
from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from access import attorney_required
from db import get_connection
from documents import pdf_download

bp = Blueprint("attorney", __name__, url_prefix="/attorney")

FEEDBACK_MAX = 10_000  # DOC_REVIEW.feedback is TEXT (65,535 bytes); 10,000 characters always fits


@bp.route("/")
@attorney_required
def home():
    """Home page for the General Attorney role."""
    return render_template("attorney/home.html")


@bp.route("/reviews")
@attorney_required
def reviews():
    """List the paid Pending reviews anyone can accept, and the reviews this attorney took."""
    conn = get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        # Available reviews: Pending AND the invoice is Paid (join on INVOICE).
        # Pending reviews whose payment is not verified yet never appear here.
        cur.execute(
            """
            SELECT d.review_id, d.title, d.submitted_at, c.company_name
            FROM DOC_REVIEW d
            JOIN INVOICE i ON i.invoice_id = d.invoice_id
            JOIN CLIENT c ON c.user_id = d.client_id
            WHERE d.status = 'Pending' AND i.status = 'Paid'
            ORDER BY d.submitted_at, d.review_id
            """
        )
        available = cur.fetchall()
        # Reviews this attorney accepted: In Review first, then Completed.
        cur.execute(
            """
            SELECT d.review_id, d.title, d.status, d.submitted_at, d.completed_at, c.company_name
            FROM DOC_REVIEW d
            JOIN CLIENT c ON c.user_id = d.client_id
            WHERE d.attorney_id = %s
            ORDER BY (d.status = 'Completed'), d.submitted_at, d.review_id
            """,
            (session["user_id"],),
        )
        mine = cur.fetchall()
        cur.close()
    finally:
        conn.close()
    return render_template("attorney/reviews.html", available=available, mine=mine)


@bp.route("/reviews/<int:review_id>")
@attorney_required
def review(review_id):
    """Show one review: a paid Pending one (to decide) or one this attorney took."""
    conn = get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        # Visibility rule in one WHERE: (Pending and Paid) OR assigned to me.
        # Anything else (unpaid, or another attorney's) is treated as not found.
        cur.execute(
            """
            SELECT d.review_id, d.title, d.document_name, LENGTH(d.document_data) AS document_size,
                   d.status, d.submitted_at,
                   d.feedback, d.completed_at, d.attorney_id,
                   c.company_name, u.name AS client_name
            FROM DOC_REVIEW d
            JOIN INVOICE i ON i.invoice_id = d.invoice_id
            JOIN CLIENT c ON c.user_id = d.client_id
            JOIN `USER` u ON u.user_id = d.client_id
            WHERE d.review_id = %s
              AND ((d.status = 'Pending' AND i.status = 'Paid') OR d.attorney_id = %s)
            """,
            (review_id, session["user_id"]),
        )
        found = cur.fetchone()
        cur.close()
    finally:
        conn.close()
    if found is None:
        abort(404)
    return render_template("attorney/review.html", r=found)


@bp.route("/reviews/<int:review_id>/document")
@attorney_required
def document(review_id):
    """Download the client's PDF. Same visibility rule as the review page."""
    conn = get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        # Only a paid Pending review, or one assigned to this attorney, can be downloaded.
        cur.execute(
            """
            SELECT d.document_name, d.document_data
            FROM DOC_REVIEW d
            JOIN INVOICE i ON i.invoice_id = d.invoice_id
            WHERE d.review_id = %s
              AND ((d.status = 'Pending' AND i.status = 'Paid') OR d.attorney_id = %s)
            """,
            (review_id, session["user_id"]),
        )
        row = cur.fetchone()
        cur.close()
    finally:
        conn.close()
    if row is None:
        abort(404)
    return pdf_download(row["document_name"], row["document_data"])


@bp.route("/reviews/<int:review_id>/accept", methods=["POST"])
@attorney_required
def accept(review_id):
    """Accept a paid Pending review: it becomes In Review and is assigned to this attorney."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        # Atomic check-and-set: only a review that is STILL Pending and whose invoice
        # is Paid (subquery) is taken, so two attorneys cannot both accept it.
        # status and attorney_id change together, as the CHECK on DOC_REVIEW requires.
        cur.execute(
            """
            UPDATE DOC_REVIEW
            SET status = 'In Review', attorney_id = %s
            WHERE review_id = %s
              AND status = 'Pending'
              AND invoice_id IN (SELECT invoice_id FROM INVOICE WHERE status = 'Paid')
            """,
            (session["user_id"], review_id),
        )
        accepted = cur.rowcount == 1
        cur.close()
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    if not accepted:
        flash("That review is no longer available.", "error")
        return redirect(url_for("attorney.reviews"))
    flash("Review accepted. Read the document and submit your feedback.", "success")
    return redirect(url_for("attorney.review", review_id=review_id))


@bp.route("/reviews/<int:review_id>/complete", methods=["POST"])
@attorney_required
def complete(review_id):
    """Submit feedback: the review becomes Completed with feedback and completion time."""
    feedback = request.form.get("feedback", "").strip()
    if not feedback:
        flash("Please write your feedback before submitting.", "error")
        return redirect(url_for("attorney.review", review_id=review_id)), 303
    if len(feedback) > FEEDBACK_MAX:
        flash(f"Feedback can be at most {FEEDBACK_MAX:,} characters.", "error")
        return redirect(url_for("attorney.review", review_id=review_id)), 303

    conn = get_connection()
    try:
        cur = conn.cursor()
        # Only the attorney who accepted it, and only while it is In Review.
        # status, feedback and completed_at are set in ONE statement because the
        # CHECK on DOC_REVIEW requires all three together for a Completed review.
        cur.execute(
            """
            UPDATE DOC_REVIEW
            SET status = 'Completed', feedback = %s, completed_at = NOW()
            WHERE review_id = %s AND attorney_id = %s AND status = 'In Review'
            """,
            (feedback, review_id, session["user_id"]),
        )
        completed = cur.rowcount == 1
        cur.close()
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    if not completed:
        flash("This review cannot be completed (it is not in review under your name).", "error")
        return redirect(url_for("attorney.reviews"))
    flash("Feedback submitted. The review is now Completed.", "success")
    return redirect(url_for("attorney.reviews"))
