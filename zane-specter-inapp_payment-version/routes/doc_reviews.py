"""Feature 6: Doc Review Application (client side).

A client submits a legal document (a title and a PDF uploaded from their device) for review. In ONE transaction:
  1. an INVOICE is created at the fixed doc review fee (status Due), then
  2. the DOC_REVIEW is created as Pending, pointing at that invoice.
The review stays hidden from General Attorneys until the invoice is Paid
(Feature 12 marks it Paid; Feature 7 does the join on INVOICE.status).
"""
from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

import config
from access import client_required
from db import get_connection
from documents import check_pdf, pdf_download

bp = Blueprint("doc_reviews", __name__, url_prefix="/doc-reviews")

TITLE_MAX = 200  # DOC_REVIEW.title is VARCHAR(200)


@bp.route("/")
@client_required
def index():
    """List the logged-in client's own doc reviews with their invoice status."""
    conn = get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        # Only this client's reviews (client_id = session user), newest first,
        # joined to the invoice so the payment status shows next to the review.
        cur.execute(
            """
            SELECT d.review_id, d.title, d.status, d.submitted_at,
                   i.invoice_id, i.amount, i.status AS payment_status
            FROM DOC_REVIEW d
            JOIN INVOICE i ON i.invoice_id = d.invoice_id
            WHERE d.client_id = %s
            ORDER BY d.submitted_at DESC, d.review_id DESC
            """,
            (session["user_id"],),
        )
        reviews = cur.fetchall()
        cur.close()
    finally:
        conn.close()
    return render_template("doc_reviews/index.html", reviews=reviews)


@bp.route("/new", methods=["GET", "POST"])
@client_required
def new():
    """Show the upload form (GET) or create invoice + review in one transaction (POST)."""
    fee = config.DOC_REVIEW_FEE
    if request.method == "GET":
        return render_template("doc_reviews/new.html", fee=fee, title="")

    title = request.form.get("title", "").strip()
    file_name, data, file_error = check_pdf(request.files.get("document"))

    errors = []
    if not title:
        errors.append("Please give the document a title.")
    elif len(title) > TITLE_MAX:
        errors.append(f"The title can be at most {TITLE_MAX} characters.")
    if file_error:
        errors.append(file_error)
    if errors:
        for message in errors:
            flash(message, "error")
        return render_template("doc_reviews/new.html", fee=fee, title=title), 400

    conn = get_connection()
    try:
        cur = conn.cursor()
        # Step 1: create the invoice. The fee comes from config.py, never from the
        # form, so a client cannot choose what to pay.
        cur.execute(
            "INSERT INTO INVOICE (amount, status, issued_date) VALUES (%s, 'Due', CURDATE())",
            (fee,),
        )
        invoice_id = cur.lastrowid
        # Step 2: create the review as Pending with the uploaded PDF stored in
        # document_data, owned by the logged-in client and linked to the invoice
        # (UNIQUE invoice_id: one invoice per review).
        cur.execute(
            "INSERT INTO DOC_REVIEW (title, document_name, document_data, status, client_id, invoice_id) "
            "VALUES (%s, %s, %s, 'Pending', %s, %s)",
            (title, file_name, data, session["user_id"], invoice_id),
        )
        review_id = cur.lastrowid
        cur.close()
        conn.commit()  # both rows or neither
    except Exception:
        conn.rollback()  # no orphan invoice if the review insert fails
        raise
    finally:
        conn.close()

    flash("Your document was submitted. Pay the invoice so an attorney can pick it up.", "success")
    return redirect(url_for("doc_reviews.detail", review_id=review_id))


@bp.route("/<int:review_id>")
@client_required
def detail(review_id):
    """Show one of the logged-in client's reviews (404 for anyone else's)."""
    conn = get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        # client_id in the WHERE clause means a client can only open their own review;
        # LEFT JOIN USER gives the reviewer's name, or NULL before an attorney accepts.
        cur.execute(
            """
            SELECT d.review_id, d.title, d.document_name, LENGTH(d.document_data) AS document_size,
                   d.status, d.submitted_at, d.feedback, d.completed_at,
                   i.invoice_id, i.amount, i.status AS payment_status,
                   u.name AS attorney_name
            FROM DOC_REVIEW d
            JOIN INVOICE i ON i.invoice_id = d.invoice_id
            LEFT JOIN `USER` u ON u.user_id = d.attorney_id
            WHERE d.review_id = %s AND d.client_id = %s
            """,
            (review_id, session["user_id"]),
        )
        review = cur.fetchone()
        cur.close()
    finally:
        conn.close()
    if review is None:
        abort(404)
    return render_template("doc_reviews/detail.html", r=review)


@bp.route("/<int:review_id>/document")
@client_required
def document(review_id):
    """Download the PDF of one of the logged-in client's own reviews (404 for anyone else's)."""
    conn = get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        # client_id in the WHERE clause: a client can only download their own file.
        cur.execute(
            "SELECT document_name, document_data FROM DOC_REVIEW WHERE review_id = %s AND client_id = %s",
            (review_id, session["user_id"]),
        )
        row = cur.fetchone()
        cur.close()
    finally:
        conn.close()
    if row is None:
        abort(404)
    return pdf_download(row["document_name"], row["document_data"])
