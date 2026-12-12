"""Feature 12: Invoice Payment (simulated in-app payment, verified by an Admin).

The client "pays" inside the app. This is a SIMULATION: no card number or any other
payment detail is asked for or stored, and no external gateway is called. The client
only picks a payment method. Then:

  1. Client pays (POST /payments/pay/<invoice_id>), in ONE transaction:
       INSERT PAYMENT (amount copied from the invoice, paid_at = NOW(), method,
       invoice_id, admin_id NULL, verified_at NULL), then INSERT MAKES for the client.
     The invoice stays Due: the payment is "awaiting verification".
  2. Admin verifies (POST /payments/admin/<payment_id>/verify), in ONE transaction:
       lock the payment, UPDATE PAYMENT SET admin_id, verified_at (only while
       admin_id IS NULL), then UPDATE INVOICE SET status = 'Paid' (only while Due).
     If either UPDATE changes 0 rows, everything is rolled back.
  3. Or the Admin rejects it (POST /payments/admin/<payment_id>/reject): the MAKES rows
     and then the PAYMENT are deleted in one transaction, so the client can pay again.
  4. Fallback: the Admin can still record an OFFLINE payment
       (/payments/admin/<invoice_id>/record). It inserts an already verified payment
       (admin_id and verified_at set), any number of paying clients, and marks the
       invoice Paid, all in one transaction.

PAYMENT.admin_id is NULL-able (decision O2 changed from "NOT NULL" to "nullable"): it
is NULL exactly while the payment is awaiting verification. A CHECK in schema.sql keeps
admin_id and verified_at NULL together or set together. UNIQUE(PAYMENT.invoice_id)
means one full payment per invoice.

Once an invoice is Paid, a Pending doc review on it becomes visible to General
Attorneys (Feature 7). Feature 7 itself is unchanged.
"""
from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from access import admin_required, client_required
from db import get_connection

bp = Blueprint("payments", __name__, url_prefix="/payments")

# Methods a client can choose when paying in the app (simulated: nothing else is collected)
CLIENT_METHODS = ("Card", "Bank transfer")
# Methods an Admin can choose when recording an offline payment
METHODS = ("Bank transfer", "Card", "Cash")


# ----------------------------------------------------------------- client side
@bp.route("/due")
@client_required
def client_due():
    """The logged-in client's own Due invoices (cases and doc reviews) with payment state."""
    conn = get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        # An invoice belongs either to a CASE or to a DOC_REVIEW, so the two are
        # combined with UNION ALL into one derived table (x). The client_id filter
        # keeps this to the client's own invoices; only Due ones are listed.
        # LEFT JOIN PAYMENT: p.payment_id is NULL when nothing was paid yet (Pay now),
        # otherwise the payment is waiting for an Admin to verify it.
        cur.execute(
            """
            SELECT i.invoice_id, i.amount, i.issued_date, x.kind, x.item,
                   p.payment_id, p.method, p.paid_at
            FROM INVOICE i
            JOIN (SELECT invoice_id, 'Case' AS kind, title AS item, client_id FROM `CASE`
                  UNION ALL
                  SELECT invoice_id, 'Doc review', title, client_id FROM DOC_REVIEW) x
              ON x.invoice_id = i.invoice_id
            LEFT JOIN PAYMENT p ON p.invoice_id = i.invoice_id
            WHERE x.client_id = %s AND i.status = 'Due'
            ORDER BY i.issued_date, i.invoice_id
            """,
            (session["user_id"],),
        )
        invoices = cur.fetchall()
        cur.close()
    finally:
        conn.close()
    return render_template("payments/client_due.html", invoices=invoices, methods=CLIENT_METHODS)


@bp.route("/pay/<int:invoice_id>", methods=["POST"])
@client_required
def pay(invoice_id):
    """Simulated payment: save an unverified PAYMENT and the client's MAKES row, in one transaction."""
    method = request.form.get("method", "").strip()
    if method not in CLIENT_METHODS:
        flash("Choose a payment method.", "error")
        return redirect(url_for("payments.client_due"))

    conn = get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        # Step 1: lock the invoice row (so a double click or two tabs cannot pay twice)
        # and make sure it is THIS client's own invoice (a case or doc review of theirs).
        cur.execute(
            """
            SELECT i.amount, i.status
            FROM INVOICE i
            WHERE i.invoice_id = %s
              AND (EXISTS (SELECT 1 FROM `CASE` c
                           WHERE c.invoice_id = i.invoice_id AND c.client_id = %s)
                OR EXISTS (SELECT 1 FROM DOC_REVIEW d
                           WHERE d.invoice_id = i.invoice_id AND d.client_id = %s)) FOR UPDATE
            """,
            (invoice_id, session["user_id"], session["user_id"]),
        )
        invoice = cur.fetchone()
        if invoice is None:
            conn.rollback()
            abort(404)  # not this client's invoice (or it does not exist)
        if invoice["status"] != "Due":
            conn.rollback()
            flash("That invoice is already paid.", "error")
            return redirect(url_for("payments.client_due"))

        # Step 2: only one payment per invoice (UNIQUE(PAYMENT.invoice_id) is the backstop).
        cur.execute("SELECT payment_id FROM PAYMENT WHERE invoice_id = %s", (invoice_id,))
        if cur.fetchone() is not None:
            conn.rollback()
            flash("A payment for that invoice is already awaiting verification.", "info")
            return redirect(url_for("payments.client_due"))
        cur.close()

        cur = conn.cursor()
        # Step 3: save the payment as UNVERIFIED. The amount is copied from the invoice
        # (never from the form); admin_id and verified_at stay NULL until an Admin verifies.
        cur.execute(
            "INSERT INTO PAYMENT (amount, paid_at, method, invoice_id, admin_id, verified_at) "
            "VALUES (%s, NOW(), %s, %s, NULL, NULL)",
            (invoice["amount"], method, invoice_id),
        )
        payment_id = cur.lastrowid
        # Step 4: record who paid: the logged-in client (M:N table MAKES).
        cur.execute(
            "INSERT INTO MAKES (client_id, payment_id) VALUES (%s, %s)",
            (session["user_id"], payment_id),
        )
        cur.close()
        conn.commit()  # payment + MAKES row: both or neither; the invoice stays Due
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    flash("Payment submitted. An Admin will verify it; the invoice stays Due until then.", "success")
    return redirect(url_for("payments.client_due"))


# ------------------------------------------------------------------ admin side
@bp.route("/admin")
@admin_required
def admin_list():
    """Payments awaiting verification, and Due invoices nobody has paid yet."""
    conn = get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        # Unverified payments (admin_id IS NULL), each with its invoice and what it is for
        # (derived table of cases + doc reviews). Oldest payment first.
        cur.execute(
            """
            SELECT p.payment_id, p.amount, p.method, p.paid_at,
                   i.invoice_id, x.kind, x.item
            FROM PAYMENT p
            JOIN INVOICE i ON i.invoice_id = p.invoice_id
            JOIN (SELECT invoice_id, 'Case' AS kind, title AS item FROM `CASE`
                  UNION ALL
                  SELECT invoice_id, 'Doc review', title FROM DOC_REVIEW) x
              ON x.invoice_id = i.invoice_id
            WHERE p.admin_id IS NULL
            ORDER BY p.paid_at, p.payment_id
            """
        )
        awaiting = cur.fetchall()
        # Who made each unverified payment (MAKES -> CLIENT -> USER, plus the company).
        cur.execute(
            """
            SELECT m.payment_id, u.name AS client_name, c.company_name
            FROM MAKES m
            JOIN CLIENT c ON c.user_id = m.client_id
            JOIN `USER` u ON u.user_id = m.client_id
            WHERE m.payment_id IN (SELECT payment_id FROM PAYMENT WHERE admin_id IS NULL)
            ORDER BY u.name
            """
        )
        payers = {}
        for row in cur.fetchall():
            payers.setdefault(row["payment_id"], []).append(row)
        # Due invoices with NO payment at all (the client has not paid in the app), with the
        # client each one belongs to. These can still be recorded offline by the Admin.
        cur.execute(
            """
            SELECT i.invoice_id, i.amount, i.issued_date, x.kind, x.item,
                   u.name AS client_name, c.company_name
            FROM INVOICE i
            JOIN (SELECT invoice_id, 'Case' AS kind, title AS item, client_id FROM `CASE`
                  UNION ALL
                  SELECT invoice_id, 'Doc review', title, client_id FROM DOC_REVIEW) x
              ON x.invoice_id = i.invoice_id
            JOIN CLIENT c ON c.user_id = x.client_id
            JOIN `USER` u ON u.user_id = x.client_id
            WHERE i.status = 'Due'
              AND NOT EXISTS (SELECT 1 FROM PAYMENT p WHERE p.invoice_id = i.invoice_id)
            ORDER BY i.issued_date, i.invoice_id
            """
        )
        unpaid = cur.fetchall()
        cur.close()
    finally:
        conn.close()
    for payment in awaiting:
        payment["payers"] = payers.get(payment["payment_id"], [])
    return render_template("payments/admin_list.html", awaiting=awaiting, invoices=unpaid)


@bp.route("/admin/<int:payment_id>/verify", methods=["POST"])
@admin_required
def admin_verify(payment_id):
    """Verify an unverified payment and mark its invoice Paid, in one transaction."""
    conn = get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        # Step 1: lock the payment row and require that nobody verified or rejected it yet.
        cur.execute(
            "SELECT payment_id, invoice_id, admin_id FROM PAYMENT WHERE payment_id = %s FOR UPDATE",
            (payment_id,),
        )
        payment = cur.fetchone()
        if payment is None:
            conn.rollback()
            flash("That payment no longer exists (it may have been rejected).", "error")
            return redirect(url_for("payments.admin_list"))
        if payment["admin_id"] is not None:
            conn.rollback()
            flash("That payment is already verified.", "error")
            return redirect(url_for("payments.admin_list"))
        cur.close()

        cur = conn.cursor()
        # Step 2: record the verifying Admin and the time, but only while still unverified.
        cur.execute(
            "UPDATE PAYMENT SET admin_id = %s, verified_at = NOW() "
            "WHERE payment_id = %s AND admin_id IS NULL",
            (session["user_id"], payment_id),
        )
        if cur.rowcount != 1:
            conn.rollback()
            flash("The payment changed while you were working. Nothing was saved.", "error")
            return redirect(url_for("payments.admin_list"))
        # Step 3: mark the invoice Paid, but only if it is still Due.
        cur.execute(
            "UPDATE INVOICE SET status = 'Paid' WHERE invoice_id = %s AND status = 'Due'",
            (payment["invoice_id"],),
        )
        if cur.rowcount != 1:
            conn.rollback()  # also undoes step 2
            flash("The invoice changed while you were working. Nothing was saved.", "error")
            return redirect(url_for("payments.admin_list"))
        cur.close()
        conn.commit()  # payment verified + invoice Paid: both or neither
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    flash(f"Payment #{payment_id} verified. Invoice #{payment['invoice_id']} is now Paid.", "success")
    return redirect(url_for("payments.admin_list"))


@bp.route("/admin/<int:payment_id>/reject", methods=["POST"])
@admin_required
def admin_reject(payment_id):
    """Reject an unverified payment: delete its MAKES rows and the payment, so the client can pay again."""
    conn = get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        # Step 1: lock the payment row and require that it is still unverified.
        cur.execute(
            "SELECT payment_id, invoice_id, admin_id FROM PAYMENT WHERE payment_id = %s FOR UPDATE",
            (payment_id,),
        )
        payment = cur.fetchone()
        if payment is None:
            conn.rollback()
            flash("That payment no longer exists (it may have been rejected).", "error")
            return redirect(url_for("payments.admin_list"))
        if payment["admin_id"] is not None:
            conn.rollback()
            flash("A verified payment cannot be rejected.", "error")
            return redirect(url_for("payments.admin_list"))
        cur.close()

        cur = conn.cursor()
        # Step 2: delete the child rows first (MAKES references PAYMENT).
        cur.execute("DELETE FROM MAKES WHERE payment_id = %s", (payment_id,))
        # Step 3: delete the payment itself, only while it is still unverified.
        cur.execute(
            "DELETE FROM PAYMENT WHERE payment_id = %s AND admin_id IS NULL",
            (payment_id,),
        )
        if cur.rowcount != 1:
            conn.rollback()  # also restores the MAKES rows
            flash("The payment changed while you were working. Nothing was saved.", "error")
            return redirect(url_for("payments.admin_list"))
        cur.close()
        conn.commit()  # MAKES rows + payment removed: both or neither
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    flash(f"Payment #{payment_id} rejected. The client can pay invoice #{payment['invoice_id']} again.", "success")
    return redirect(url_for("payments.admin_list"))


# ---------------------------------------------- admin fallback: offline payment
def _form_data(conn, invoice_id):
    """Load the invoice (with what it is for and any payment) and every client, for the record form."""
    cur = conn.cursor(dictionary=True)
    # One invoice with its kind, item and owning client (derived table of cases + doc
    # reviews). LEFT JOIN PAYMENT tells us whether a payment already exists for it.
    cur.execute(
        """
        SELECT i.invoice_id, i.amount, i.status, i.issued_date, x.kind, x.item, x.client_id,
               p.payment_id
        FROM INVOICE i
        JOIN (SELECT invoice_id, 'Case' AS kind, title AS item, client_id FROM `CASE`
              UNION ALL
              SELECT invoice_id, 'Doc review', title, client_id FROM DOC_REVIEW) x
          ON x.invoice_id = i.invoice_id
        LEFT JOIN PAYMENT p ON p.invoice_id = i.invoice_id
        WHERE i.invoice_id = %s
        """,
        (invoice_id,),
    )
    invoice = cur.fetchone()
    # Every client, so the Admin can tick the one or more people who paid.
    cur.execute(
        """
        SELECT c.user_id, u.name, c.company_name
        FROM CLIENT c
        JOIN `USER` u ON u.user_id = c.user_id
        ORDER BY c.company_name, u.name
        """
    )
    clients = cur.fetchall()
    cur.close()
    conn.commit()  # ends the read-only transaction before any write
    return invoice, clients


@bp.route("/admin/<int:invoice_id>/record", methods=["GET", "POST"])
@admin_required
def admin_record(invoice_id):
    """Fallback: record an offline payment, already verified (GET shows the form, POST saves)."""
    conn = get_connection()
    try:
        invoice, clients = _form_data(conn, invoice_id)
        if invoice is None:
            abort(404)
        if invoice["status"] != "Due":
            flash("That invoice is already paid.", "error")
            return redirect(url_for("payments.admin_list"))
        if invoice["payment_id"] is not None:
            flash("That invoice already has a payment awaiting verification. "
                  "Verify or reject it from the list.", "error")
            return redirect(url_for("payments.admin_list"))

        if request.method == "GET":
            return render_template(
                "payments/admin_record.html", invoice=invoice, clients=clients,
                methods=METHODS, method="", selected={invoice["client_id"]},
            )

        method = request.form.get("method", "").strip()
        valid_ids = {c["user_id"] for c in clients}
        selected = set()
        errors = []
        for raw in request.form.getlist("client_ids"):
            if raw.isdigit() and int(raw) in valid_ids:
                selected.add(int(raw))
            else:
                errors.append("One of the selected clients does not exist.")
                break
        if method not in METHODS:
            errors.append("Choose a payment method.")
        if not selected and not errors:
            errors.append("Tick at least one paying client.")
        if errors:
            for message in errors:
                flash(message, "error")
            return render_template(
                "payments/admin_record.html", invoice=invoice, clients=clients,
                methods=METHODS, method=method, selected=selected,
            ), 400

        try:
            cur = conn.cursor(dictionary=True)
            # Step 1: lock this invoice row so two Admins (or a client paying in the app)
            # cannot touch it at once, and re-check that it is still Due.
            cur.execute(
                "SELECT amount, status FROM INVOICE WHERE invoice_id = %s FOR UPDATE",
                (invoice_id,),
            )
            locked = cur.fetchone()
            if locked is None or locked["status"] != "Due":
                conn.rollback()
                flash("That invoice is already paid.", "error")
                return redirect(url_for("payments.admin_list"))
            # Step 1b: a payment may have been submitted by the client in the meantime.
            cur.execute("SELECT payment_id FROM PAYMENT WHERE invoice_id = %s", (invoice_id,))
            if cur.fetchone() is not None:
                conn.rollback()
                flash("That invoice now has a payment awaiting verification. "
                      "Verify or reject it from the list.", "error")
                return redirect(url_for("payments.admin_list"))
            cur.close()

            cur = conn.cursor()
            # Step 2: insert the payment ALREADY VERIFIED: amount copied from the invoice
            # (never from the form), admin_id = the logged-in Admin, verified_at = now.
            cur.execute(
                "INSERT INTO PAYMENT (amount, paid_at, method, invoice_id, admin_id, verified_at) "
                "VALUES (%s, NOW(), %s, %s, %s, NOW())",
                (locked["amount"], method, invoice_id, session["user_id"]),
            )
            payment_id = cur.lastrowid
            # Step 3: one MAKES row per paying client (M:N, joint payments allowed).
            for client_id in sorted(selected):
                # Insert this paying client's MAKES row (client_id + payment_id).
                cur.execute(
                    "INSERT INTO MAKES (client_id, payment_id) VALUES (%s, %s)",
                    (client_id, payment_id),
                )
            # Step 4: mark the invoice Paid, but only if it is still Due.
            cur.execute(
                "UPDATE INVOICE SET status = 'Paid' WHERE invoice_id = %s AND status = 'Due'",
                (invoice_id,),
            )
            if cur.rowcount != 1:
                conn.rollback()  # undo the payment and MAKES rows too
                flash("The invoice changed while you were working. Nothing was saved.", "error")
                return redirect(url_for("payments.admin_list"))
            cur.close()
            conn.commit()  # payment, MAKES rows and Paid status: all or nothing
        except Exception:
            conn.rollback()
            raise
    finally:
        conn.close()

    flash(f"Offline payment recorded. Invoice #{invoice_id} is now Paid.", "success")
    return redirect(url_for("payments.admin_list"))
