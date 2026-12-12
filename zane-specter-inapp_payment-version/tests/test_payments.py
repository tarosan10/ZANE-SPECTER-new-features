"""Tests for Feature 12: Invoice Payment.

The client pays inside the app (simulated), the payment waits for an Admin to verify
it, and only then is the invoice Paid. The Admin can also reject a payment, and can
still record an offline payment (saved already verified).

Run from the project root:   python -m unittest discover -s tests -v
"""
import re
import sqlite3
import unittest

from tests.support import ADMIN, ELENA, MAYA, NADIA, OMAR, RAFIQ, ROOT, AppTestCase, pdf_upload

DEMO_REVIEW = "Warehouse insurance policy"   # Nadia's doc review, invoice 9 Due, no payment (the live demo)
RAFIQ_CASE = "Trademark infringement claim"  # Rafiq's case, invoice 2 Due, UNVERIFIED payment 5 in the seed
RAFIQ_FREE = "Share purchase agreement review"  # Rafiq's case, invoice 1 Due, no payment
NADIA_CASE = "Warehouse lease negotiation"   # Nadia's case, invoice 5 Due, no payment

# SQLite triggers that make one statement fail, to prove a transaction rolls back completely
BOOM_MAKES = "CREATE TRIGGER boom BEFORE INSERT ON MAKES BEGIN SELECT RAISE(ABORT, 'boom'); END"
BOOM_INVOICE_UPDATE = "CREATE TRIGGER boom BEFORE UPDATE ON INVOICE BEGIN SELECT RAISE(ABORT, 'boom'); END"
BOOM_PAYMENT_DELETE = "CREATE TRIGGER boom BEFORE DELETE ON PAYMENT BEGIN SELECT RAISE(ABORT, 'boom'); END"


class PaymentTestCase(AppTestCase):
    def invoice_of_review(self, title):
        return self.q("SELECT invoice_id FROM DOC_REVIEW WHERE title = ?", (title,))[0][0]

    def invoice_of_case(self, title):
        return self.q("SELECT invoice_id FROM `CASE` WHERE title = ?", (title,))[0][0]

    def invoice_status(self, invoice_id):
        return self.q("SELECT status FROM INVOICE WHERE invoice_id = ?", (invoice_id,))[0][0]

    def payment_for(self, invoice_id):
        """(payment_id, amount, method, paid_at, admin_id, verified_at) or None."""
        rows = self.q("SELECT payment_id, amount, method, paid_at, admin_id, verified_at "
                      "FROM PAYMENT WHERE invoice_id = ?", (invoice_id,))
        return rows[0] if rows else None

    def counts(self):
        return tuple(self.q(f"SELECT COUNT(*) FROM {t}")[0][0] for t in ("PAYMENT", "MAKES"))

    def row(self, page, text):
        """The <tr> chunk of a page that contains the text."""
        return next(chunk for chunk in page.split("<tr>") if text in chunk)

    # the three kinds of POST
    def pay(self, client, invoice_id, follow_redirects=False, **data):
        return self.post(client, f"/payments/pay/{invoice_id}", data, follow_redirects=follow_redirects)

    def verify(self, client, payment_id, **kwargs):
        return self.post(client, f"/payments/admin/{payment_id}/verify", {}, **kwargs)

    def reject(self, client, payment_id, **kwargs):
        return self.post(client, f"/payments/admin/{payment_id}/reject", {}, **kwargs)

    def record(self, client, invoice_id, follow_redirects=False, **data):
        return self.post(client, f"/payments/admin/{invoice_id}/record", data, follow_redirects=follow_redirects)


class PaymentSchemaAndSeedTests(PaymentTestCase):
    """The PAYMENT table rules and the seed data."""

    def insert_payment(self, invoice_id, admin_id, verified_at):
        self.run_sql("INSERT INTO PAYMENT (amount, method, invoice_id, admin_id, verified_at) "
                     "VALUES (50, 'Card', ?, ?, ?)", (invoice_id, admin_id, verified_at))

    def test_admin_id_and_verified_at_must_be_both_null_or_both_set(self):
        invoice = self.invoice_of_review(DEMO_REVIEW)
        admin = self.uid(ADMIN)
        with self.assertRaises(sqlite3.IntegrityError):
            self.insert_payment(invoice, admin, None)               # verified by an admin, no time
        with self.assertRaises(sqlite3.IntegrityError):
            self.insert_payment(invoice, None, "2026-12-10 10:00:00")  # a time, no admin
        self.insert_payment(invoice, None, None)                    # unverified: allowed
        self.assertEqual(self.payment_for(invoice)[4:], (None, None))

    def test_one_payment_per_invoice(self):
        invoice = self.invoice_of_review(DEMO_REVIEW)
        self.insert_payment(invoice, None, None)
        with self.assertRaises(sqlite3.IntegrityError):
            self.insert_payment(invoice, None, None)

    def test_seed_has_one_unverified_payment_on_a_due_case_invoice(self):
        rows = self.q("SELECT payment_id, invoice_id FROM PAYMENT WHERE admin_id IS NULL AND verified_at IS NULL")
        self.assertEqual(len(rows), 1)
        invoice = rows[0][1]
        self.assertNotEqual(invoice, self.invoice_of_review(DEMO_REVIEW))   # invoice 9 stays free for the demo
        self.assertEqual(invoice, self.invoice_of_case(RAFIQ_CASE))         # a case invoice
        self.assertEqual(self.invoice_status(invoice), "Due")
        self.assertEqual(self.q("SELECT client_id FROM MAKES WHERE payment_id = ?", (rows[0][0],)),
                         [(self.uid(RAFIQ),)])
        verified = self.q("SELECT COUNT(*) FROM PAYMENT WHERE admin_id IS NOT NULL AND verified_at IS NOT NULL")[0][0]
        self.assertEqual(verified, 4)

    def verification_queries(self):
        """The queries after '-- VERIFICATION:' in seed.sql, translated for SQLite."""
        text = (ROOT / "sql" / "seed.sql").read_text(encoding="utf-8")
        text = text[text.index("-- VERIFICATION:"):]
        queries = {}
        for chunk in text.split(";"):
            match = re.search(r"-- Check (\d+):", chunk)
            if match:
                lines = [ln for ln in chunk.splitlines() if not ln.strip().startswith("--")]
                sql = "\n".join(lines).strip().replace("LEFT(document_data, 5)", "CAST(substr(document_data, 1, 5) AS TEXT)")
                queries[int(match.group(1))] = sql
        return queries

    def test_every_seed_verification_query_returns_no_rows(self):
        queries = self.verification_queries()
        self.assertEqual(sorted(queries), list(range(1, 19)))
        for number, sql in queries.items():
            with self.subTest(check=number):
                self.assertEqual(self.q(sql), [], f"check {number} returned rows")

    def test_check_7_catches_a_payment_that_does_not_match_its_invoice(self):
        check7 = self.verification_queries()[7]
        verified_invoice = self.invoice_of_review("Employment contract template")  # Paid + verified
        unverified_payment = self.payment_for(self.invoice_of_case(RAFIQ_CASE))[0]
        # verified payment but invoice still Due
        self.run_sql("UPDATE INVOICE SET status = 'Due' WHERE invoice_id = ?", (verified_invoice,))
        self.assertEqual(len(self.q(check7)), 1)
        self.run_sql("UPDATE INVOICE SET status = 'Paid' WHERE invoice_id = ?", (verified_invoice,))
        self.assertEqual(self.q(check7), [])
        # unverified payment but invoice already Paid
        self.run_sql("UPDATE INVOICE SET status = 'Paid' WHERE invoice_id = ?", (self.invoice_of_case(RAFIQ_CASE),))
        self.assertEqual(self.q(check7), [(unverified_payment,)])


class ClientPaymentTests(PaymentTestCase):
    """The client side: /payments/due and POST /payments/pay/<invoice_id>."""

    # ---- the list ----
    def test_client_sees_only_own_due_invoices(self):
        page = self.html(self.login(NADIA).get("/payments/due"))
        self.assertIn(DEMO_REVIEW, page)
        self.assertIn(NADIA_CASE, page)
        self.assertNotIn("Non-disclosure agreement", page)   # Acme's, and already Paid
        self.assertNotIn("Employment contract template", page)
        self.assertNotIn(RAFIQ_CASE, page)                   # Rafiq's
        self.assertNotIn(DEMO_REVIEW, self.html(self.login(RAFIQ).get("/payments/due")))

    def test_pay_now_button_when_no_payment_and_awaiting_when_unverified(self):
        page = self.html(self.login(RAFIQ).get("/payments/due"))
        free = self.row(page, RAFIQ_FREE)
        self.assertIn("Pay now", free)
        self.assertIn(f"/payments/pay/{self.invoice_of_case(RAFIQ_FREE)}", free)
        awaiting = self.row(page, RAFIQ_CASE)
        self.assertIn("Awaiting verification", awaiting)
        self.assertNotIn("Pay now", awaiting)
        self.assertNotIn("<form", awaiting)

    def test_page_says_payment_is_simulated_and_asks_for_no_card_details(self):
        page = self.html(self.login(NADIA).get("/payments/due"))
        self.assertIn("simulated payment", page)
        self.assertNotRegex(page, r'name="(card|cvv|cvc|number|expiry|account)')
        self.assertEqual(self.login(NADIA).get("/payments/due").status_code, 200)

    # ---- paying ----
    def test_pay_saves_an_unverified_payment_and_keeps_the_invoice_due(self):
        invoice = self.invoice_of_review(DEMO_REVIEW)
        nadia = self.login(NADIA)
        before = self.counts()
        # extra fields a cheating client might send must be ignored
        r = self.pay(nadia, invoice, method="Card", amount="1", admin_id="1", verified_at="2026-01-01")
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.counts(), (before[0] + 1, before[1] + 1))
        payment_id, amount, method, paid_at, admin_id, verified_at = self.payment_for(invoice)
        self.assertEqual((float(amount), method), (50.0, "Card"))   # amount copied from the invoice
        self.assertIsNotNone(paid_at)
        self.assertEqual((admin_id, verified_at), (None, None))     # not verified yet
        self.assertEqual(self.q("SELECT client_id FROM MAKES WHERE payment_id = ?", (payment_id,)),
                         [(self.uid(NADIA),)])
        self.assertEqual(self.invoice_status(invoice), "Due")       # stays Due
        # the client now sees "Awaiting verification" and no button
        row = self.row(self.html(nadia.get("/payments/due")), DEMO_REVIEW)
        self.assertIn("Awaiting verification", row)
        self.assertNotIn("Pay now", row)

    def test_amount_of_a_case_invoice_is_copied_from_the_invoice(self):
        invoice = self.invoice_of_case(NADIA_CASE)
        self.pay(self.login(NADIA), invoice, method="Bank transfer")
        payment = self.payment_for(invoice)
        self.assertEqual(float(payment[1]), 5000.0)                 # Corporate fee, not from the form
        self.assertEqual(payment[2], "Bank transfer")

    def test_paying_does_not_make_a_document_visible_to_attorneys(self):
        invoice = self.invoice_of_review(DEMO_REVIEW)
        self.pay(self.login(NADIA), invoice, method="Card")
        maya = self.login(MAYA)
        self.assertNotIn(DEMO_REVIEW, self.html(maya.get("/attorney/reviews")))
        self.assertEqual(maya.get(f"/attorney/reviews/{self.review_id(DEMO_REVIEW)}").status_code, 404)

    def test_method_must_be_one_the_client_can_choose(self):
        invoice = self.invoice_of_review(DEMO_REVIEW)
        nadia = self.login(NADIA)
        for data in ({}, {"method": ""}, {"method": "Bitcoin"}, {"method": "Cash"}):
            with self.subTest(data=data):
                before = self.counts()
                self.assertEqual(self.pay(nadia, invoice, **data).status_code, 302)
                self.assertEqual(self.counts(), before)
                self.assertIsNone(self.payment_for(invoice))

    def test_client_cannot_pay_someone_elses_invoice(self):
        before = self.counts()
        r = self.pay(self.login(RAFIQ), self.invoice_of_review(DEMO_REVIEW), method="Card")  # Nadia's
        self.assertEqual(r.status_code, 404)
        self.assertEqual(self.counts(), before)

    def test_unknown_invoice_is_404(self):
        self.assertEqual(self.pay(self.login(NADIA), 9999, method="Card").status_code, 404)

    def test_paid_invoice_cannot_be_paid_again(self):
        paid = self.invoice_of_review("Freight services agreement")  # Nadia's, Paid
        before = self.counts()
        r = self.pay(self.login(NADIA), paid, method="Card", follow_redirects=True)
        self.assertIn("already paid", self.html(r))
        self.assertEqual(self.counts(), before)

    def test_a_second_payment_for_the_same_invoice_is_refused(self):
        invoice = self.invoice_of_review(DEMO_REVIEW)
        nadia = self.login(NADIA)
        self.pay(nadia, invoice, method="Card")
        before = self.counts()
        r = self.pay(nadia, invoice, method="Bank transfer", follow_redirects=True)
        self.assertIn("already awaiting verification", self.html(r))
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.payment_for(invoice)[2], "Card")      # the first one is untouched
        # same for the payment that already exists in the seed
        r = self.pay(self.login(RAFIQ), self.invoice_of_case(RAFIQ_CASE), method="Card", follow_redirects=True)
        self.assertIn("already awaiting verification", self.html(r))
        self.assertEqual(self.counts(), before)

    def test_only_clients_can_pay(self):
        invoice = self.invoice_of_review(DEMO_REVIEW)
        before = self.counts()
        for who in (ADMIN, MAYA, ELENA):
            with self.subTest(who=who):
                self.assertEqual(self.pay(self.login(who), invoice, method="Card").status_code, 403)
        anon = self.app.test_client()
        self.assertEqual(anon.post(f"/payments/pay/{invoice}", data={"method": "Card"}).status_code, 400)  # no token
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.login(ADMIN).get("/payments/due").status_code, 403)  # client-only page
        self.assertEqual(anon.get("/payments/due").status_code, 302)

    def test_pay_needs_a_csrf_token_and_is_post_only(self):
        invoice = self.invoice_of_review(DEMO_REVIEW)
        nadia = self.login(NADIA)
        before = self.counts()
        self.assertEqual(self.post(nadia, f"/payments/pay/{invoice}", {"method": "Card"}, token=False).status_code, 400)
        self.assertEqual(nadia.get(f"/payments/pay/{invoice}").status_code, 405)
        self.assertEqual(self.counts(), before)

    def test_failure_after_the_payment_insert_rolls_everything_back(self):
        invoice = self.invoice_of_review(DEMO_REVIEW)
        self.run_sql(BOOM_MAKES)    # the MAKES insert (step 2) fails after the PAYMENT insert
        before = self.counts()
        r = self.pay(self.login(NADIA), invoice, method="Card")
        self.assertEqual(r.status_code, 500)
        self.assertEqual(self.counts(), before)
        self.assertIsNone(self.payment_for(invoice))                # no orphan payment
        self.assertEqual(self.invoice_status(invoice), "Due")


class AdminPaymentTests(PaymentTestCase):
    """The Admin side: the list, verify, reject and the offline fallback."""

    # ---- the list ----
    def test_admin_list_has_awaiting_payments_and_unpaid_invoices(self):
        page = self.html(self.login(ADMIN).get("/payments/admin"))
        awaiting, unpaid = page.split("Invoices due with no payment")
        self.assertIn(RAFIQ_CASE, awaiting)                 # the seeded unverified payment
        self.assertIn("Rafiq Hasan", awaiting)
        self.assertIn("Verify", awaiting)
        self.assertIn("Reject", awaiting)
        self.assertNotIn(RAFIQ_CASE, unpaid)                # it has a payment, so no offline record
        self.assertIn(DEMO_REVIEW, unpaid)
        self.assertIn(RAFIQ_FREE, unpaid)
        self.assertNotIn("Employment contract template", page)   # Paid and verified: not listed

    def test_a_payment_made_by_a_client_moves_to_the_awaiting_list(self):
        invoice = self.invoice_of_review(DEMO_REVIEW)
        self.pay(self.login(NADIA), invoice, method="Bank transfer")
        awaiting, unpaid = self.html(self.login(ADMIN).get("/payments/admin")).split("Invoices due with no payment")
        self.assertIn(DEMO_REVIEW, awaiting)
        self.assertIn("Bank transfer", awaiting)
        self.assertNotIn(DEMO_REVIEW, unpaid)

    def test_only_admin_can_use_the_admin_pages(self):
        payment = self.payment_for(self.invoice_of_case(RAFIQ_CASE))[0]
        invoice = self.invoice_of_review(DEMO_REVIEW)
        before = self.counts()
        for who in (NADIA, MAYA):
            client = self.login(who)
            self.assertEqual(client.get("/payments/admin").status_code, 403)
            self.assertEqual(client.get(f"/payments/admin/{invoice}/record").status_code, 403)
            self.assertEqual(self.verify(client, payment).status_code, 403)
            self.assertEqual(self.reject(client, payment).status_code, 403)
            self.assertEqual(self.record(client, invoice, method="Card", client_ids=[self.uid(NADIA)]).status_code, 403)
        anon = self.app.test_client()
        self.assertEqual(anon.get("/payments/admin").status_code, 302)
        self.assertEqual(self.counts(), before)
        self.assertIsNone(self.q("SELECT admin_id FROM PAYMENT WHERE payment_id = ?", (payment,))[0][0])

    # ---- verify ----
    def test_verify_sets_admin_and_time_and_marks_the_invoice_paid(self):
        invoice = self.invoice_of_case(RAFIQ_CASE)
        payment = self.payment_for(invoice)[0]
        r = self.verify(self.login(ADMIN), payment)
        self.assertEqual(r.status_code, 302)
        _, _, _, _, admin_id, verified_at = self.payment_for(invoice)
        self.assertEqual(admin_id, self.uid(ADMIN))
        self.assertIsNotNone(verified_at)
        self.assertEqual(self.invoice_status(invoice), "Paid")
        self.assertEqual(self.q("SELECT status FROM `CASE` WHERE invoice_id = ?", (invoice,))[0][0], "Ongoing")
        self.assertEqual(self.counts(), (5, 6))                     # nothing added or removed
        awaiting = self.html(self.login(ADMIN).get("/payments/admin")).split("Invoices due with no payment")[0]
        self.assertNotIn(RAFIQ_CASE, awaiting)

    def test_verified_invoice_leaves_the_client_due_list(self):
        self.verify(self.login(ADMIN), self.payment_for(self.invoice_of_case(RAFIQ_CASE))[0])
        self.assertNotIn(RAFIQ_CASE, self.html(self.login(RAFIQ).get("/payments/due")))

    def test_second_verify_is_refused_and_changes_nothing(self):
        payment = self.payment_for(self.invoice_of_case(RAFIQ_CASE))[0]
        admin = self.login(ADMIN)
        self.verify(admin, payment)
        first = self.q("SELECT admin_id, verified_at FROM PAYMENT WHERE payment_id = ?", (payment,))
        r = self.verify(admin, payment, follow_redirects=True)
        self.assertIn("already verified", self.html(r))
        self.assertEqual(self.q("SELECT admin_id, verified_at FROM PAYMENT WHERE payment_id = ?", (payment,)), first)

    def test_verify_of_an_already_verified_seed_payment_is_refused(self):
        r = self.verify(self.login(ADMIN), 1, follow_redirects=True)   # payment 1 is verified in the seed
        self.assertIn("already verified", self.html(r))

    def test_verify_of_unknown_payment_is_refused(self):
        before = self.counts()
        r = self.verify(self.login(ADMIN), 9999, follow_redirects=True)
        self.assertIn("no longer exists", self.html(r))
        self.assertEqual(self.counts(), before)

    def test_verify_rolls_back_when_the_invoice_is_not_due(self):
        invoice = self.invoice_of_case(RAFIQ_CASE)
        payment = self.payment_for(invoice)[0]
        self.run_sql("UPDATE INVOICE SET status = 'Paid' WHERE invoice_id = ?", (invoice,))  # inconsistent data
        r = self.verify(self.login(ADMIN), payment, follow_redirects=True)
        self.assertIn("invoice changed", self.html(r))
        self.assertEqual(self.payment_for(invoice)[4:], (None, None))   # step 2 was rolled back

    def test_failure_while_marking_paid_rolls_the_verification_back(self):
        invoice = self.invoice_of_case(RAFIQ_CASE)
        payment = self.payment_for(invoice)[0]
        self.run_sql(BOOM_INVOICE_UPDATE)
        self.assertEqual(self.verify(self.login(ADMIN), payment).status_code, 500)
        self.assertEqual(self.payment_for(invoice)[4:], (None, None))
        self.assertEqual(self.invoice_status(invoice), "Due")

    def test_verify_and_reject_need_a_csrf_token_and_are_post_only(self):
        payment = self.payment_for(self.invoice_of_case(RAFIQ_CASE))[0]
        admin = self.login(ADMIN)
        before = self.counts()
        self.assertEqual(self.verify(admin, payment, token=False).status_code, 400)
        self.assertEqual(self.reject(admin, payment, token=False).status_code, 400)
        self.assertEqual(admin.get(f"/payments/admin/{payment}/verify").status_code, 405)
        self.assertEqual(admin.get(f"/payments/admin/{payment}/reject").status_code, 405)
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.q("SELECT admin_id FROM PAYMENT WHERE payment_id = ?", (payment,))[0][0], None)

    # ---- reject ----
    def test_reject_deletes_the_makes_rows_and_the_payment_and_the_client_can_pay_again(self):
        invoice = self.invoice_of_case(RAFIQ_CASE)
        payment = self.payment_for(invoice)[0]
        r = self.reject(self.login(ADMIN), payment)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.counts(), (4, 5))
        self.assertEqual(self.q("SELECT COUNT(*) FROM MAKES WHERE payment_id = ?", (payment,))[0][0], 0)
        self.assertIsNone(self.payment_for(invoice))
        self.assertEqual(self.invoice_status(invoice), "Due")       # still owed
        rafiq = self.login(RAFIQ)
        self.assertIn("Pay now", self.row(self.html(rafiq.get("/payments/due")), RAFIQ_CASE))
        self.assertEqual(self.pay(rafiq, invoice, method="Bank transfer").status_code, 302)
        self.assertEqual(self.payment_for(invoice)[4:], (None, None))   # a fresh unverified payment

    def test_verified_payment_cannot_be_rejected(self):
        before = self.counts()
        r = self.reject(self.login(ADMIN), 1, follow_redirects=True)    # payment 1 is verified
        self.assertIn("cannot be rejected", self.html(r))
        self.assertEqual(self.counts(), before)

    def test_reject_of_unknown_payment_is_refused(self):
        r = self.reject(self.login(ADMIN), 9999, follow_redirects=True)
        self.assertIn("no longer exists", self.html(r))

    def test_failure_while_deleting_the_payment_restores_the_makes_rows(self):
        payment = self.payment_for(self.invoice_of_case(RAFIQ_CASE))[0]
        self.run_sql(BOOM_PAYMENT_DELETE)     # the DELETE of PAYMENT fails after the MAKES rows were deleted
        before = self.counts()
        self.assertEqual(self.reject(self.login(ADMIN), payment).status_code, 500)
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.q("SELECT COUNT(*) FROM MAKES WHERE payment_id = ?", (payment,))[0][0], 1)

    # ---- offline fallback ----
    def test_offline_payment_is_saved_already_verified_and_marks_paid(self):
        invoice = self.invoice_of_review(DEMO_REVIEW)
        admin = self.login(ADMIN)
        r = self.record(admin, invoice, method="Bank transfer", client_ids=[self.uid(NADIA)], amount="1")
        self.assertEqual(r.status_code, 302)
        payment_id, amount, method, paid_at, admin_id, verified_at = self.payment_for(invoice)
        self.assertEqual((float(amount), method, admin_id), (50.0, "Bank transfer", self.uid(ADMIN)))
        self.assertIsNotNone(paid_at)
        self.assertIsNotNone(verified_at)
        self.assertEqual(self.q("SELECT client_id FROM MAKES WHERE payment_id = ?", (payment_id,)),
                         [(self.uid(NADIA),)])
        self.assertEqual(self.invoice_status(invoice), "Paid")

    def test_offline_joint_payment_by_two_clients(self):
        invoice = self.invoice_of_review(DEMO_REVIEW)
        ids = [self.uid(NADIA), self.uid(RAFIQ)]
        self.assertEqual(self.record(self.login(ADMIN), invoice, method="Card", client_ids=ids).status_code, 302)
        self.assertEqual(self.counts(), (6, 8))   # seed has 5 payments and 6 MAKES rows
        self.assertEqual(self.q("SELECT COUNT(*) FROM MAKES m JOIN PAYMENT p ON p.payment_id = m.payment_id "
                                "WHERE p.invoice_id = ?", (invoice,))[0][0], 2)

    def test_offline_payment_accepts_cash(self):
        invoice = self.invoice_of_case(NADIA_CASE)
        self.record(self.login(ADMIN), invoice, method="Cash", client_ids=[self.uid(NADIA)])
        self.assertEqual(self.invoice_status(invoice), "Paid")
        self.assertEqual(self.q("SELECT status FROM `CASE` WHERE invoice_id = ?", (invoice,))[0][0], "Ongoing")

    def test_offline_record_is_refused_while_a_payment_awaits_verification(self):
        invoice = self.invoice_of_case(RAFIQ_CASE)            # has the unverified seed payment
        admin = self.login(ADMIN)
        before = self.counts()
        r = admin.get(f"/payments/admin/{invoice}/record", follow_redirects=True)
        self.assertIn("awaiting verification", self.html(r))
        r = self.record(admin, invoice, method="Card", client_ids=[self.uid(RAFIQ)], follow_redirects=True)
        self.assertIn("awaiting verification", self.html(r))
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.invoice_status(invoice), "Due")

    def test_offline_record_is_refused_if_the_client_paid_in_the_meantime(self):
        invoice = self.invoice_of_review(DEMO_REVIEW)
        admin = self.login(ADMIN)
        admin.get(f"/payments/admin/{invoice}/record")           # the Admin opens the form...
        self.pay(self.login(NADIA), invoice, method="Card")      # ...the client pays in the app...
        before = self.counts()
        r = self.record(admin, invoice, method="Cash", client_ids=[self.uid(NADIA)], follow_redirects=True)
        self.assertIn("awaiting verification", self.html(r))     # ...so the offline save is refused
        self.assertEqual(self.counts(), before)

    def test_already_paid_invoice_cannot_be_recorded(self):
        paid = self.invoice_of_review("Employment contract template")
        before = self.counts()
        r = self.record(self.login(ADMIN), paid, method="Card", client_ids=[self.uid(RAFIQ)])
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.counts(), before)

    def test_second_offline_attempt_is_refused(self):
        invoice = self.invoice_of_review(DEMO_REVIEW)
        admin = self.login(ADMIN)
        self.record(admin, invoice, method="Card", client_ids=[self.uid(NADIA)])
        before = self.counts()
        self.assertEqual(self.record(admin, invoice, method="Card", client_ids=[self.uid(NADIA)]).status_code, 302)
        self.assertEqual(self.counts(), before)

    def test_unknown_invoice_is_404(self):
        admin = self.login(ADMIN)
        self.assertEqual(admin.get("/payments/admin/9999/record").status_code, 404)
        self.assertEqual(self.record(admin, 9999, method="Card", client_ids=[1]).status_code, 404)

    def test_invalid_offline_input_is_rejected_and_nothing_is_written(self):
        invoice = self.invoice_of_review(DEMO_REVIEW)
        admin = self.login(ADMIN)
        nadia = self.uid(NADIA)
        bad = [dict(method="", client_ids=[nadia]),            # no method
               dict(method="Bitcoin", client_ids=[nadia]),     # method not allowed
               dict(method="Card"),                            # no paying client
               dict(method="Card", client_ids=[9999]),         # client does not exist
               dict(method="Card", client_ids=["abc"]),        # not a number
               dict(method="Card", client_ids=[self.uid(MAYA)])]  # a lawyer is not a client
        for data in bad:
            with self.subTest(data=str(data)):
                before = self.counts()
                self.assertEqual(self.record(admin, invoice, **data).status_code, 400)
                self.assertEqual(self.counts(), before)
                self.assertEqual(self.invoice_status(invoice), "Due")

    def test_offline_post_without_csrf_token_is_rejected(self):
        invoice = self.invoice_of_review(DEMO_REVIEW)
        before = self.counts()
        r = self.post(self.login(ADMIN), f"/payments/admin/{invoice}/record",
                      {"method": "Card", "client_ids": [self.uid(NADIA)]}, token=False)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.counts(), before)

    def test_offline_failure_midway_rolls_everything_back(self):
        invoice = self.invoice_of_review(DEMO_REVIEW)
        self.run_sql(BOOM_MAKES)    # fails after the PAYMENT insert
        before = self.counts()
        r = self.record(self.login(ADMIN), invoice, method="Card", client_ids=[self.uid(NADIA)])
        self.assertEqual(r.status_code, 500)
        self.assertEqual(self.counts(), before)
        self.assertIsNone(self.payment_for(invoice))
        self.assertEqual(self.invoice_status(invoice), "Due")


class PaymentChainTests(PaymentTestCase):
    """The whole demo: submit, pay in the app, verify, then the attorney works the review."""

    def test_full_chain_submit_pay_verify_review(self):
        nadia = self.login(NADIA)
        self.post(nadia, "/doc-reviews/new", {"title": "Chain demo", "document": pdf_upload()})
        invoice = self.invoice_of_review("Chain demo")
        review = self.review_id("Chain demo")
        maya = self.login(MAYA)
        self.assertNotIn("Chain demo", self.html(maya.get("/attorney/reviews")))     # unpaid: hidden
        self.assertIn("Go to Invoices due", self.html(nadia.get(f"/doc-reviews/{review}")))
        self.pay(nadia, invoice, method="Card")
        self.assertNotIn("Chain demo", self.html(maya.get("/attorney/reviews")))     # paid, unverified: still hidden
        self.assertEqual(maya.get(f"/attorney/reviews/{review}/document").status_code, 404)
        payment = self.payment_for(invoice)[0]
        self.verify(self.login(ADMIN), payment)
        self.assertIn("Chain demo", self.html(maya.get("/attorney/reviews")))        # verified: visible
        self.assertEqual(self.post(maya, f"/attorney/reviews/{review}/accept").status_code, 302)
        self.assertEqual(self.q("SELECT status FROM DOC_REVIEW WHERE review_id = ?", (review,))[0][0], "In Review")

    def test_rejected_payment_keeps_the_review_hidden_until_the_client_pays_again(self):
        nadia = self.login(NADIA)
        invoice = self.invoice_of_review(DEMO_REVIEW)
        self.pay(nadia, invoice, method="Card")
        self.reject(self.login(ADMIN), self.payment_for(invoice)[0])
        maya = self.login(MAYA)
        self.assertNotIn(DEMO_REVIEW, self.html(maya.get("/attorney/reviews")))
        self.pay(nadia, invoice, method="Bank transfer")
        self.verify(self.login(ADMIN), self.payment_for(invoice)[0])
        self.assertIn(DEMO_REVIEW, self.html(maya.get("/attorney/reviews")))

    def test_case_invoice_chain_does_not_change_the_case(self):
        invoice = self.invoice_of_case(RAFIQ_FREE)           # Pending case, invoice Due
        self.pay(self.login(RAFIQ), invoice, method="Card")
        self.verify(self.login(ADMIN), self.payment_for(invoice)[0])
        self.assertEqual(self.invoice_status(invoice), "Paid")
        self.assertEqual(self.q("SELECT status FROM `CASE` WHERE invoice_id = ?", (invoice,))[0][0], "Pending")


if __name__ == "__main__":
    unittest.main()
