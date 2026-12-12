"""Tests for the doc review chain: Feature 6 (client submits) and Feature 7 (attorney executes).

Feature 12 (payment + verification) is tested in test_payments.py; the chain test here
marks an invoice Paid directly in the database as a shortcut.

Run from the project root:   python -m unittest discover -s tests -v
"""
import re
import unittest

from tests.support import ADMIN, ELENA, MAYA, NADIA, OMAR, PDF_BYTES, RAFIQ, AppTestCase, pdf_upload


def counts(test):
    return (test.q("SELECT COUNT(*) FROM INVOICE")[0][0], test.q("SELECT COUNT(*) FROM DOC_REVIEW")[0][0])


class DocReviewApplicationTests(AppTestCase):
    """Feature 6."""

    def test_submit_creates_due_invoice_and_pending_review(self):
        client = self.login(RAFIQ)
        invoices, reviews = counts(self)
        r = self.post(client, "/doc-reviews/new", {"title": "NDA v2", "document": pdf_upload(), "fee": "1", "amount": "1"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(counts(self), (invoices + 1, reviews + 1))
        row = self.q(
            "SELECT d.status, d.attorney_id, d.feedback, d.client_id, i.amount, i.status "
            "FROM DOC_REVIEW d JOIN INVOICE i ON i.invoice_id = d.invoice_id WHERE d.title = 'NDA v2'")[0]
        self.assertEqual(row[:3], ("Pending", None, None))
        self.assertEqual(row[3], self.uid(RAFIQ))
        self.assertEqual((float(row[4]), row[5]), (50.0, "Due"))  # fee comes from config, not from the form

    def test_post_without_csrf_token_is_rejected(self):
        client = self.login(RAFIQ)
        before = counts(self)
        r = self.post(client, "/doc-reviews/new", {"title": "T", "document": pdf_upload()}, token=False)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(counts(self), before)

    def test_new_review_is_hidden_from_attorneys_until_paid(self):
        client = self.login(NADIA)
        self.post(client, "/doc-reviews/new", {"title": "Lease", "document": pdf_upload()})
        maya = self.login(MAYA)
        self.assertNotIn("Lease", self.html(maya.get("/attorney/reviews")))

    def test_invalid_input_is_rejected_and_nothing_is_written(self):
        client = self.login(RAFIQ)
        bad = [{"title": "", "document": pdf_upload()},
               {"title": "   ", "document": pdf_upload()},
               {"title": "T"},                                                   # no file chosen
               {"title": "T" * 201, "document": pdf_upload()},
               {"title": "T", "document": pdf_upload("notes.txt")},              # wrong extension
               {"title": "T", "document": pdf_upload("fake.pdf", b"just text")}, # named .pdf but not a PDF
               {"title": "T", "document": pdf_upload("empty.pdf", b"")},         # empty file
               {"title": "T", "document": pdf_upload("big.pdf", PDF_BYTES + b"0" * (5 * 1024 * 1024))}]  # over 5 MB
        for data in bad:
            with self.subTest(data=str(data)[:40]):
                before = counts(self)
                self.assertEqual(self.post(client, "/doc-reviews/new", data).status_code, 400)
                self.assertEqual(counts(self), before)

    def test_failed_second_insert_rolls_back_the_invoice(self):
        client = self.app.test_client()
        with client.session_transaction() as s:  # a "client" that does not exist: the review insert breaks a foreign key
            s.update(user_id=9999, role="client", lawyer_type=None, user_name="Ghost", _csrf_token="tok")
        before = counts(self)
        r = client.post("/doc-reviews/new", data={"title": "T", "document": pdf_upload(), "csrf_token": "tok"})
        self.assertEqual(r.status_code, 500)
        self.assertEqual(counts(self), before)  # no orphan invoice

    def test_roles_are_enforced(self):
        self.assertEqual(self.app.test_client().get("/doc-reviews/new").status_code, 302)  # to login
        self.assertEqual(self.login(MAYA).get("/doc-reviews/new").status_code, 403)
        self.assertEqual(self.login(ADMIN).get("/doc-reviews/").status_code, 403)
        maya = self.login(MAYA)
        self.assertEqual(self.post(maya, "/doc-reviews/new", {"title": "T", "document": pdf_upload()}).status_code, 403)

    def test_list_and_detail_only_show_own_reviews(self):
        client = self.login(RAFIQ)
        page = self.html(client.get("/doc-reviews/"))
        self.assertIn("Non-disclosure agreement", page)
        self.assertIn("Employment contract template", page)
        self.assertNotIn("Freight services agreement", page)  # Nadia's
        self.assertEqual(client.get(f"/doc-reviews/{self.review_id('Freight services agreement')}").status_code, 404)

    def test_detail_shows_feedback_when_completed_and_escapes_html(self):
        client = self.login(RAFIQ)
        done = self.review_id("Employment contract template")
        page = self.html(client.get(f"/doc-reviews/{done}"))
        self.assertIn("Clause 4 on termination is ambiguous", page)
        self.assertIn("Omar Farouk", page)
        self.post(client, "/doc-reviews/new", {"title": "<script>alert(1)</script>", "document": pdf_upload("<b>x</b>.pdf")})
        new_id = self.q("SELECT MAX(review_id) FROM DOC_REVIEW")[0][0]
        html = self.html(client.get(f"/doc-reviews/{new_id}"))
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_pages_obey_the_content_security_policy(self):
        client = self.login(RAFIQ)
        for path in ("/doc-reviews/", "/doc-reviews/new", f"/doc-reviews/{self.review_id('Non-disclosure agreement')}"):
            with self.subTest(path=path):
                page = self.html(client.get(path))
                self.assertNotIn("style=", page)
                self.assertIsNone(re.search(r"<script(?![^>]*\ssrc=)", page))


class DocReviewExecutionTests(AppTestCase):
    """Feature 7."""

    def status_of(self, title):
        return self.q("SELECT status, attorney_id, feedback, completed_at FROM DOC_REVIEW WHERE title = ?", (title,))[0]

    def test_available_list_shows_only_paid_pending_reviews(self):
        page = self.html(self.login(MAYA).get("/attorney/reviews"))
        available = page.split("My reviews")[0]
        self.assertIn("Non-disclosure agreement", available)        # Pending + Paid
        self.assertNotIn("Warehouse insurance policy", page)        # Pending but unpaid: hidden everywhere
        self.assertNotIn("Employment contract template", available)  # already Completed

    def test_my_reviews_lists_only_my_own(self):
        maya = self.html(self.login(MAYA).get("/attorney/reviews")).split("My reviews")[1]
        omar = self.html(self.login(OMAR).get("/attorney/reviews")).split("My reviews")[1]
        self.assertIn("Freight services agreement", maya)
        self.assertNotIn("Employment contract template", maya)
        self.assertIn("Employment contract template", omar)
        self.assertNotIn("Freight services agreement", omar)

    def test_unpaid_pending_review_cannot_be_viewed_or_accepted(self):
        maya = self.login(MAYA)
        rid = self.review_id("Warehouse insurance policy")
        self.assertEqual(maya.get(f"/attorney/reviews/{rid}").status_code, 404)
        r = self.post(maya, f"/attorney/reviews/{rid}/accept", follow_redirects=True)
        self.assertIn("no longer available", self.html(r))
        self.assertEqual(self.status_of("Warehouse insurance policy")[:2], ("Pending", None))

    def test_accept_sets_in_review_and_the_attorney(self):
        maya = self.login(MAYA)
        r = self.post(maya, f"/attorney/reviews/{self.review_id('Non-disclosure agreement')}/accept")
        self.assertEqual(r.status_code, 302)
        status, attorney, feedback, completed = self.status_of("Non-disclosure agreement")
        self.assertEqual((status, attorney, feedback, completed), ("In Review", self.uid(MAYA), None, None))

    def test_second_attorney_cannot_accept_the_same_review(self):
        rid = self.review_id("Non-disclosure agreement")
        self.post(self.login(MAYA), f"/attorney/reviews/{rid}/accept")
        r = self.post(self.login(OMAR), f"/attorney/reviews/{rid}/accept", follow_redirects=True)
        self.assertIn("no longer available", self.html(r))
        self.assertEqual(self.status_of("Non-disclosure agreement")[1], self.uid(MAYA))  # still Maya's

    def test_another_attorneys_in_review_document_is_not_visible(self):
        rid = self.review_id("Freight services agreement")  # In Review under Maya
        self.assertEqual(self.login(OMAR).get(f"/attorney/reviews/{rid}").status_code, 404)
        self.assertEqual(self.login(MAYA).get(f"/attorney/reviews/{rid}").status_code, 200)

    def test_complete_sets_status_feedback_and_completion_time_together(self):
        maya = self.login(MAYA)
        rid = self.review_id("Freight services agreement")
        r = self.post(maya, f"/attorney/reviews/{rid}/complete", {"feedback": "Limit liability clause needs a cap."})
        self.assertEqual(r.status_code, 302)
        status, attorney, feedback, completed = self.status_of("Freight services agreement")
        self.assertEqual((status, attorney, feedback), ("Completed", self.uid(MAYA), "Limit liability clause needs a cap."))
        self.assertIsNotNone(completed)

    def test_blank_or_too_long_feedback_is_rejected(self):
        maya = self.login(MAYA)
        rid = self.review_id("Freight services agreement")
        for feedback in ("", "   ", "x" * 10_001):
            with self.subTest(length=len(feedback)):
                self.post(maya, f"/attorney/reviews/{rid}/complete", {"feedback": feedback})
                self.assertEqual(self.status_of("Freight services agreement")[0], "In Review")

    def test_only_the_owner_can_complete_and_only_once(self):
        rid = self.review_id("Freight services agreement")  # Maya's
        r = self.post(self.login(OMAR), f"/attorney/reviews/{rid}/complete", {"feedback": "mine now"}, follow_redirects=True)
        self.assertIn("cannot be completed", self.html(r))
        self.assertEqual(self.status_of("Freight services agreement")[0], "In Review")
        maya = self.login(MAYA)
        self.post(maya, f"/attorney/reviews/{rid}/complete", {"feedback": "first"})
        r = self.post(maya, f"/attorney/reviews/{rid}/complete", {"feedback": "second"}, follow_redirects=True)
        self.assertIn("cannot be completed", self.html(r))
        self.assertEqual(self.status_of("Freight services agreement")[2], "first")

    def test_pending_review_cannot_be_completed_without_accepting(self):
        maya = self.login(MAYA)
        rid = self.review_id("Non-disclosure agreement")
        self.post(maya, f"/attorney/reviews/{rid}/complete", {"feedback": "skipping accept"})
        self.assertEqual(self.status_of("Non-disclosure agreement")[0], "Pending")

    def test_only_general_attorneys_may_use_the_pages(self):
        for who in (RAFIQ, ELENA, ADMIN):
            with self.subTest(who=who):
                self.assertEqual(self.login(who).get("/attorney/reviews").status_code, 403)
        self.assertEqual(self.app.test_client().get("/attorney/reviews").status_code, 302)

    def test_attorney_posts_need_the_csrf_token(self):
        maya = self.login(MAYA)
        rid = self.review_id("Non-disclosure agreement")
        self.assertEqual(self.post(maya, f"/attorney/reviews/{rid}/accept", token=False).status_code, 400)
        self.assertEqual(self.status_of("Non-disclosure agreement")[0], "Pending")

    def test_full_chain_submit_pay_accept_complete_read(self):
        """Feature 6 -> (Feature 12 stand-in) -> Feature 7 -> client reads the feedback."""
        rafiq = self.login(RAFIQ)
        self.post(rafiq, "/doc-reviews/new", {"title": "Chain test", "document": pdf_upload()})
        rid = self.review_id("Chain test")
        maya = self.login(MAYA)
        self.assertNotIn("Chain test", self.html(maya.get("/attorney/reviews")))      # unpaid: hidden
        invoice_id = self.q("SELECT invoice_id FROM DOC_REVIEW WHERE review_id = ?", (rid,))[0][0]
        self.run_sql("UPDATE INVOICE SET status = 'Paid' WHERE invoice_id = ?", (invoice_id,))  # stand-in for Feature 12
        self.assertIn("Chain test", self.html(maya.get("/attorney/reviews")))          # paid: visible
        self.post(maya, f"/attorney/reviews/{rid}/accept")
        self.post(maya, f"/attorney/reviews/{rid}/complete", {"feedback": "Looks good."})
        page = self.html(rafiq.get(f"/doc-reviews/{rid}"))
        self.assertIn("Completed", page)
        self.assertIn("Looks good.", page)
        self.assertIn("Maya Chen", page)


class DocumentFileTests(AppTestCase):
    """The PDF itself: stored in the database, validated, and downloadable only by the right people."""

    def stored(self, title):
        return self.q("SELECT document_name, document_data FROM DOC_REVIEW WHERE title = ?", (title,))[0]

    def test_pdf_is_stored_with_a_safe_name(self):
        rafiq = self.login(RAFIQ)
        self.post(rafiq, "/doc-reviews/new", {"title": "Stored", "document": pdf_upload("My Contract (v2).pdf")})
        name, data = self.stored("Stored")
        self.assertEqual(name, "My_Contract_v2.pdf")  # spaces and brackets cleaned
        self.assertEqual(bytes(data), PDF_BYTES)       # the exact bytes were saved

    def test_path_in_file_name_is_removed(self):
        rafiq = self.login(RAFIQ)
        self.post(rafiq, "/doc-reviews/new", {"title": "Path", "document": pdf_upload("../../etc/passwd.pdf")})
        self.assertEqual(self.stored("Path")[0], "etc_passwd.pdf")

    def test_file_name_is_escaped_on_the_page(self):
        rafiq = self.login(RAFIQ)
        self.post(rafiq, "/doc-reviews/new", {"title": "Names", "document": pdf_upload('<img src=x onerror=alert(1)>.pdf')})
        rid = self.review_id("Names")
        page = self.html(rafiq.get(f"/doc-reviews/{rid}"))
        self.assertNotIn("<img src=x", page)

    def test_oversized_upload_gets_the_too_large_page(self):
        rafiq = self.login(RAFIQ)
        before = counts(self)
        r = self.post(rafiq, "/doc-reviews/new", {"title": "Huge", "document": pdf_upload("huge.pdf", PDF_BYTES + b"0" * (7 * 1024 * 1024))})
        self.assertEqual(r.status_code, 413)
        self.assertEqual(counts(self), before)

    def test_seed_documents_are_real_pdfs(self):
        for name, data in self.q("SELECT document_name, document_data FROM DOC_REVIEW"):
            with self.subTest(name=name):
                self.assertTrue(name.endswith(".pdf"))
                self.assertTrue(bytes(data).startswith(b"%PDF-"))

    def test_upload_form_is_multipart_and_pdf_only(self):
        page = self.html(self.login(RAFIQ).get("/doc-reviews/new"))
        self.assertIn('enctype="multipart/form-data"', page)
        self.assertIn('type="file"', page)
        self.assertIn(".pdf", page)
        self.assertNotIn("<textarea", page)

    def test_client_downloads_only_their_own_document(self):
        rafiq, nadia = self.login(RAFIQ), self.login(NADIA)
        mine = self.review_id("Non-disclosure agreement")  # Rafiq's
        r = rafiq.get(f"/doc-reviews/{mine}/document")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.mimetype, "application/pdf")
        self.assertIn("attachment", r.headers["Content-Disposition"])
        self.assertIn("nda_acme.pdf", r.headers["Content-Disposition"])
        self.assertTrue(r.data.startswith(b"%PDF-"))
        self.assertEqual(nadia.get(f"/doc-reviews/{mine}/document").status_code, 404)   # someone else's
        self.assertEqual(self.app.test_client().get(f"/doc-reviews/{mine}/document").status_code, 302)  # not logged in
        self.assertEqual(self.login(MAYA).get(f"/doc-reviews/{mine}/document").status_code, 403)  # wrong role

    def test_uploaded_file_round_trips(self):
        rafiq = self.login(RAFIQ)
        self.post(rafiq, "/doc-reviews/new", {"title": "Round trip", "document": pdf_upload()})
        rid = self.review_id("Round trip")
        self.assertEqual(rafiq.get(f"/doc-reviews/{rid}/document").data, PDF_BYTES)

    def test_attorney_download_follows_the_visibility_rule(self):
        maya, omar = self.login(MAYA), self.login(OMAR)
        paid_pending = self.review_id("Non-disclosure agreement")   # Pending + Paid
        unpaid = self.review_id("Warehouse insurance policy")       # Pending + Due
        in_review_maya = self.review_id("Freight services agreement")  # In Review, Maya
        done_omar = self.review_id("Employment contract template")  # Completed, Omar
        self.assertEqual(maya.get(f"/attorney/reviews/{paid_pending}/document").status_code, 200)
        self.assertEqual(maya.get(f"/attorney/reviews/{unpaid}/document").status_code, 404)
        self.assertEqual(maya.get(f"/attorney/reviews/{in_review_maya}/document").status_code, 200)
        self.assertEqual(omar.get(f"/attorney/reviews/{in_review_maya}/document").status_code, 404)  # another attorney's
        self.assertEqual(omar.get(f"/attorney/reviews/{done_omar}/document").status_code, 200)
        self.assertEqual(maya.get(f"/attorney/reviews/{done_omar}/document").status_code, 404)
        self.assertEqual(self.login(RAFIQ).get(f"/attorney/reviews/{paid_pending}/document").status_code, 403)

    def test_attorney_pages_link_to_the_pdf_not_text(self):
        maya = self.login(MAYA)
        rid = self.review_id("Non-disclosure agreement")
        page = self.html(maya.get(f"/attorney/reviews/{rid}"))
        self.assertIn("nda_acme.pdf", page)
        self.assertIn(f"/attorney/reviews/{rid}/document", page)


if __name__ == "__main__":
    unittest.main()
