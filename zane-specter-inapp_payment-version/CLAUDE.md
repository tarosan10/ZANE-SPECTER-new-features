# CLAUDE.md — ZANE-SPECTER Law Firm Management System

CSE370 Database Systems Lab, Fall 2026 group project (teams of 2-3).
Source documents (read these before changing anything): the updated EER (`UPDATED_EER_drawio.png`), the 3NF schema (`SCHEMA_3NF.png`), the feature map (`LAWFIRM_FEATURE_MAP_updated.pdf`), and the lab slides (`CSE370_Lab_Intro_Slide__2_.pdf`).

---

## 1. Project summary

ZANE-SPECTER is a web app for a law firm. It manages users (Admins, Clients, Lawyers), case types and fixed fees, case registration and assignment, paid document reviews, consultations, leave requests, invoices and payments, and client feedback.

Roles:
- **Admin**: manages case types/fees, lawyers and clients; verifies payments.
- **Client** (a company): registers cases, requests doc reviews, books consultations, pays invoices, leaves feedback.
- **Lawyer**, which is exactly one of:
  - **Managing Partner**: assigns cases to General Attorneys; approves/rejects leave.
  - **General Attorney**: handles cases, executes doc reviews, applies for leave, marks a handled case Done.

Grading context (lab slides): Project Simulation 6 marks (3 features per student, 2 marks each), Project Viva 6 marks (focus: SQL queries and how data is stored, fetched and modified). Every team member must be able to explain the SQL behind their own features. Keep queries readable and commented.

---

## 2. HARD RULES (from the course; never violate)

1. All database access uses **raw SQL strings with `%s` placeholders**. No ORM, no query builders, no API frameworks. Never build SQL with f-strings, `%` formatting or concatenation of user input. (Identifiers such as an ORDER BY column cannot be parameterised: pick them from a hard-coded whitelist.)
2. Backend: **Flask + mysql-connector-python**, server-rendered pages. No Flask extensions that wrap the database or auth (no Flask-SQLAlchemy, Flask-Login, etc.).
3. Frontend: **HTML, CSS and JS only.** (Jinja2 templates render the server-side HTML.)
4. **Every SQL query has a comment explaining what it does.** Decided: the comment is a Python `#` comment on the line(s) directly above each `cursor.execute(...)`. In `schema.sql` / `seed.sql`, use `--` comments.

---

## 3. SCOPE (current milestone: the doc review chain, demo on Sunday 13 Dec 2026)

**Build only these three features, in this story order:**
1. **Feature 6: Doc Review Application** (Client submits a document, an invoice is created). **BUILT.**
2. **Feature 12: Invoice Payment** (Client pays in the app (simulated), Admin verifies, invoice becomes Paid, review becomes visible). **BUILT (decision O2 changed from B to nullable `admin_id`, see section 5).** Files: `routes/payments.py`, `templates/payments/`, `tests/test_payments.py`.
3. **Feature 7: Doc Review Execution** (General Attorney accepts a paid review and submits feedback). **BUILT.**

Demo data (in `seed.sql`): 'Non-disclosure agreement' is Pending and paid (ready for an attorney); 'Warehouse insurance policy' is Pending with invoice 9 Due (hidden until it is paid live); 'Freight services agreement' is In Review (Maya); 'Employment contract template' is Completed.

**On hold, not started (specs kept below for later):** Features 3, 4, 8, 9.

**`schema.sql` must still create the FULL schema** (all 17 tables, all constraints in section 6), even though most tables have no code using them yet.

**Everything else is out of scope for now: do not build routes, templates or stubs for it:**
Features 1, 2, 5, 10, 11, 13, and the "mark case Done" action.

### What each feature must do
- **F6 Doc Review Application (built).** Client form: title + a PDF file uploaded from their device (`documents.check_pdf`: name ends .pdf, at most `config.DOC_MAX_BYTES` = 5 MB, not empty, starts with `%PDF-`; the stored name is passed through `secure_filename`). In ONE transaction: INSERT `INVOICE` (amount = `config.DOC_REVIEW_FEE`, never from the form; status Due; issued_date today), then INSERT `DOC_REVIEW` (title, document_name, document_data = the PDF bytes, status Pending, client_id = logged-in client, invoice_id). Rollback if the second insert fails. The client sees only their own reviews (list + detail) with the invoice status. Routes: `/doc-reviews/`, `/doc-reviews/new`, `/doc-reviews/<id>`, `/doc-reviews/<id>/document` (download, owner only). Attorneys download via `/attorney/reviews/<id>/document` (same visibility rule as the review page). PDFs are always sent as attachments (never rendered inline, which the CSP `object-src 'none'` would block anyway).
- **F7 Doc Review Execution (built).** General Attorney only. `/attorney/reviews` lists Pending reviews whose invoice is Paid (join on `INVOICE.status = 'Paid'`) plus the attorney's own reviews. Accept = one guarded UPDATE: `SET status='In Review', attorney_id=me WHERE review_id=? AND status='Pending' AND invoice_id IN (SELECT invoice_id FROM INVOICE WHERE status='Paid')` (rowcount 0 means "no longer available"). Complete = one UPDATE setting `status='Completed'`, `feedback` and `completed_at=NOW()` together `WHERE attorney_id=me AND status='In Review'`; the CHECK on `DOC_REVIEW` requires all three together. Unpaid or other attorneys' reviews are a 404.
- **F12 Invoice Payment (BUILT; O2 changed: `PAYMENT.admin_id` nullable).** SIMULATED payment: no card numbers, no external gateway; the client only picks a method (`CLIENT_METHODS` = Card, Bank transfer). (1) **Client pays**, `POST /payments/pay/<invoice_id>` (client only, only the client's OWN Due invoice that has no payment yet), ONE transaction: lock the invoice `FOR UPDATE`, INSERT `PAYMENT` (amount copied from the invoice, `paid_at = NOW()`, method from the form, invoice_id, `admin_id` NULL, `verified_at` NULL), then INSERT `MAKES` for the logged-in client. The invoice stays Due. (2) **Admin verifies**, `POST /payments/admin/<payment_id>/verify`, ONE transaction: `SELECT ... FOR UPDATE` the payment and require `admin_id IS NULL`; `UPDATE PAYMENT SET admin_id = %s, verified_at = NOW() WHERE payment_id = %s AND admin_id IS NULL`; `UPDATE INVOICE SET status = 'Paid' WHERE invoice_id = %s AND status = 'Due'`; if either UPDATE changes 0 rows, roll back. (3) **Admin rejects**, `POST /payments/admin/<payment_id>/reject`, ONE transaction: delete the `MAKES` rows, then the `PAYMENT` (only while `admin_id IS NULL`), so the client can pay again. (4) **Fallback, offline payment**, `/payments/admin/<invoice_id>/record`: inserts an already verified payment (admin_id and verified_at set), one `MAKES` row per paying client (joint payments), and marks the invoice Paid, in one transaction; refused while the invoice has an unverified payment. `UNIQUE(PAYMENT.invoice_id)` means one full payment per invoice. `/payments/due` shows "Pay now" (a method select + button) when an invoice has no payment and "Awaiting verification" (no button) when it has an unverified one. `/payments/admin` lists unverified payments (Verify / Reject) and Due invoices with no payment (Record offline payment). Feature 7 is unchanged: attorneys see a document only once its invoice is Paid.

On hold:
- **F3 Client Registration.** Admin-only form: name, email, temporary password, company_name, company_address, contact_phone. In one transaction: INSERT into `USER` (role = client, `password_hash` of the temporary password) and INSERT into `CLIENT`. Handle duplicate email (UNIQUE) with a friendly error. No password-change feature exists.
- **F4 Case Registration.** Client-only form: title, description, case type (dropdown from `CASE_TYPE`). In one transaction: read the type's fee, INSERT `INVOICE` (amount = fee, status Due, issued_date today), then INSERT `` `CASE` `` (status Pending, filed_date today, client_id = logged-in client, type_id, invoice_id; attorney_id, partner_id, assigned_date NULL). The client can see a list of **their own** cases with case status and invoice status (not the Master Case Dashboard).
- **F8 Leave Application.** General-Attorney-only form: start_date, end_date, one or more reasons. In one transaction: INSERT `LEAVE_REQUEST` (status Pending, attorney_id = logged-in GA, partner_id NULL) and one `LEAVE_REASONS` row per reason. App also rejects `end_date < start_date`. The GA can see their own leave requests with status.
- **F9 Leave Approval/Rejection (stretch).** Managing-Partner-only: list Pending leave requests; approve or reject = UPDATE status and set `partner_id` = logged-in partner, only `WHERE status = 'Pending'`.

### Supporting pieces required to make the scope demonstrable (not graded features)
- Login / logout using `USER.email` + `password_hash`, session-based, with role-based route protection.
- `config.py` (DB settings, `SECRET_KEY`, `DOC_REVIEW_FEE = 50`).
- `seed.sql` (the team's extended version now gives every table rows) containing at least: the first Admin; a few `CASE_TYPE` rows (Feature 1 is out of scope, so F4 needs seeded types); at least one General Attorney and one Managing Partner (Feature 2 is out of scope, so F8/F9 need seeded lawyers). Confirmed: seed includes **two demo clients, each with at least one case** (Rafiq Hasan, Acme Holdings Ltd: 2 cases; Nadia Karim, BrightPath Logistics: 1 case in the original seed), so the ownership filter in F4 can be demonstrated and F4 can be tried before F3 is used. Password hashes must be werkzeug hashes. **`seed.sql` must obey the lawyer_type rule in section 4 and end with verification queries that return zero rows.**

---

## 4. Decisions already made

- `USER` has an extra column `password_hash` (werkzeug hash) and `email` is `UNIQUE NOT NULL`, used for login. `password_hash` is **intentionally absent from the EER and schema diagram** (faculty said it is not needed there). **Add it to the real `schema.sql` anyway.** Do not treat this as drift.
- Passwords hashed with `werkzeug.security.generate_password_hash` / `check_password_hash`. Never store or log plain text.
- Table `CASE` is reserved in MySQL: always backtick it (`` `CASE` ``). Backtick `USER` too. Keep faculty-reviewed table names unchanged.
- **Case payment has no gating:** a case stays Pending with its invoice Due and can be assigned regardless of payment.
- **`PAYMENT.admin_id` is NULL-able, with `PAYMENT.verified_at DATETIME NULL` (decision O2 CHANGED from B to nullable).** The client now pays inside the app (simulated), so the payment row exists before an Admin verifies it: `admin_id` and `verified_at` are NULL while it is awaiting verification and both are set once verified. `CHECK (admin_id and verified_at both NULL or both set)` in `schema.sql`. A payment is verified exactly when its invoice is Paid (seed check 7). See the decision log at the end.
- **General Attorney who handles the case marks it Done** (not built yet).
- **Doc review fee** is the constant `DOC_REVIEW_FEE` in `config.py`, default 50.
- **UNIQUE** on `CASE.invoice_id`, `DOC_REVIEW.invoice_id`, `PAYMENT.invoice_id`, `FEEDBACK.case_id`.
- **Statuses (use ENUM with exactly these values):**
  - case: Pending, Ongoing, Done
  - invoice: Due, Paid
  - doc review: Pending, In Review, Completed
  - leave: Pending, Approved, Rejected
- **Nullable until assigned/decided:** `CASE.attorney_id`, `CASE.partner_id`, `CASE.assigned_date`, `LEAVE_REQUEST.partner_id`.
- Admin enters a **temporary password** when registering a client. No password-change feature for now. The **first admin comes from `seed.sql`**.
- **Clients see only their own cases. Salary (`monthly_salary`) is visible to Admin only.** Never expose `password_hash`.
- **Touching consultation slots are allowed** (overlap means strict overlap).
- **Leave has no effect on assignments or bookings.**
- **lawyer_type must always match the subtype table the lawyer is in:** a General Attorney has a row in `GENERAL_ATTORNEY` only, and a Managing Partner has a row in `MANAGING_PARTNER` only (never both, never neither). `LAWYER.lawyer_type` is `General Attorney` or `Managing Partner` accordingly. Enforced in `seed.sql`.
- Hard rule 4 comment style: Python comments above each execute call.
- **Leave dates are checked twice:** in the app (Feature 8 rejects `end_date < start_date` with a friendly message) AND by `CHECK (end_date >= start_date)` on `LEAVE_REQUEST` in `schema.sql`.
- **CSRF:** hand-written token check (no Flask-WTF). A random token lives in the session; every POST/PUT/PATCH/DELETE must send it as form field `csrf_token` (or header `X-CSRF-Token`); a missing or wrong token gives a 400 page. The token is rotated at login.
- **No triggers.** `lawyer_type` consistency is kept by the way `seed.sql` is written plus its verification queries only.
- **Session contents:** `user_id`, `role`, `lawyer_type` (None unless role is `lawyer`) and `user_name` (display only, for the navbar).
- **Status of the diagrams vs `schema.sql`:** the original `schema.sql` and `seed.sql` (before the team's later revision, see section 13) were run by the user on their own MySQL and passed (user-reported).

### Confirmed working defaults (accepted by the team)
- `USER.role` values: `admin`, `client`, `lawyer`. `LAWYER.lawyer_type` values: `General Attorney`, `Managing Partner`. Lawyer-specific access is decided by `lawyer_type`.
- ON DELETE: no clauses (MySQL default RESTRICT) until deletion behaviour is decided.
- `FEEDBACK.rating`: TINYINT, no range CHECK until the range is decided.
- Types: surrogate ids INT AUTO_INCREMENT (except subtype `user_id`, which copies `USER.user_id`); money DECIMAL(10,2); DATE for filed_date/assigned_date/consult_date/issued_date/leave dates; DATETIME for submitted_at/completed_at/paid_at/given_at; TIME for start_time/end_time; `DOC_REVIEW.document_name` VARCHAR(255) and `DOC_REVIEW.document_data` LONGBLOB (the PDF itself, stored in the database).

## 5. OPEN decisions (do not guess, do not code around them silently)

- **O2: none open. History:** originally `PAYMENT.admin_id` nullable (Option A), then Option B (NOT NULL; the Admin records and verifies the payment in one step, the client only sees what is owed), and now **CHANGED to nullable** because payments are made in the app and verified afterwards. The client's pay step inserts the `PAYMENT` (admin_id NULL, verified_at NULL) + `MAKES`; the Admin's verify step sets `admin_id` and `verified_at` and marks the invoice Paid, both as real screens. Details in the decision log at the end.

Deferred (not needed this milestone; do not act on them):
- Joint-payment shares (`MAKES` has no amount column); whether a payer must be the case's client.
- Exclusive-arc rule so one invoice cannot belong to both a case and a doc review.
- Delete behaviour (ON DELETE) for referenced rows; consultation status/cancel; rating range; leave date overlap rules; feature ownership per student (13 features vs 3 per student).

---

## 6. Schema (3NF) — 17 tables

**Note:** `sql/schema.sql` and `sql/seed.sql` are now the team's revised versions and are authoritative where they differ from the text below (extra CHECKs, UNIQUE `CASE_TYPE.type_name`, `PAYMENT.admin_id` nullable plus `PAYMENT.verified_at`). See section 13.

Source: `SCHEMA_3NF.png`. Bold = primary key. Tags: **[decided]** from the team's decisions, **[inferred]** from the EER (nullability/uniqueness not drawn).

### USER
- Columns: **user_id**, name, email, role, password_hash (added, see section 4)
- PK: user_id
- FK: none
- Constraints: email UNIQUE NOT NULL [decided]; password_hash NOT NULL [decided]

### ADMIN
- Columns: **user_id**
- PK: user_id
- FK: user_id → USER.user_id

### CLIENT
- Columns: **user_id**, company_name, company_address, contact_phone
- PK: user_id
- FK: user_id → USER.user_id

### LAWYER
- Columns: **user_id**, lawyer_type, monthly_salary
- PK: user_id
- FK: user_id → USER.user_id

### LAWYER_EXPERTISE  (multivalued `field_of_expertise`)
- Columns: **user_id**, **field_of_expertise**
- PK: (user_id, field_of_expertise)
- FK: user_id → LAWYER.user_id

### GENERAL_ATTORNEY
- Columns: **user_id**
- PK: user_id
- FK: user_id → LAWYER.user_id

### MANAGING_PARTNER
- Columns: **user_id**
- PK: user_id
- FK: user_id → LAWYER.user_id

### CONSULTATION
- Columns: **consultation_id**, consult_date, start_time, end_time, client_id, lawyer_id
- PK: consultation_id
- FK: client_id → CLIENT.user_id; lawyer_id → LAWYER.user_id
- client_id, lawyer_id NOT NULL [inferred]

### DOC_REVIEW
- Columns: **review_id**, title, document_name, document_data (replaces the old `text` column: Feature 6 is now a PDF upload), status, submitted_at, feedback, completed_at, client_id, attorney_id, invoice_id
- PK: review_id
- FK: client_id → CLIENT.user_id; attorney_id → GENERAL_ATTORNEY.user_id; invoice_id → INVOICE.invoice_id
- status ENUM('Pending','In Review','Completed') [decided]
- client_id, invoice_id NOT NULL [inferred]; invoice_id UNIQUE [decided]; attorney_id, feedback, completed_at NULL until accepted/completed [inferred]
- Note: `feedback` here is the attorney's review feedback, unrelated to the FEEDBACK table.

### CASE_TYPE
- Columns: **type_id**, type_name, fee
- PK: type_id
- FK: none

### CASE  (always write `` `CASE` ``)
- Columns: **case_id**, title, description, status, filed_date, assigned_date, client_id, attorney_id, partner_id, type_id, invoice_id
- PK: case_id
- FK: client_id → CLIENT.user_id; attorney_id → GENERAL_ATTORNEY.user_id; partner_id → MANAGING_PARTNER.user_id; type_id → CASE_TYPE.type_id; invoice_id → INVOICE.invoice_id
- status ENUM('Pending','Ongoing','Done') [decided]
- client_id, type_id, invoice_id NOT NULL [inferred]; invoice_id UNIQUE [decided]; attorney_id, partner_id, assigned_date nullable until assigned [decided]

### FEEDBACK
- Columns: **feedback_id**, rating, comment, given_at, case_id
- PK: feedback_id
- FK: case_id → CASE.case_id
- case_id NOT NULL [inferred], UNIQUE [decided]

### INVOICE
- Columns: **invoice_id**, amount, status, issued_date
- PK: invoice_id
- FK: none (referenced by CASE, DOC_REVIEW, PAYMENT)
- status ENUM('Due','Paid') [decided]

### PAYMENT
- Columns: **payment_id**, amount, paid_at, method, invoice_id, admin_id, verified_at (added, see section 5)
- PK: payment_id
- FK: invoice_id → INVOICE.invoice_id; admin_id → ADMIN.user_id
- invoice_id NOT NULL [inferred], UNIQUE [decided]; **admin_id and verified_at: NULL until an Admin verifies the payment, then both set [decided, O2 changed]; CHECK keeps them NULL together or set together**

### MAKES  (M:N CLIENT–PAYMENT, joint payments)
- Columns: **client_id**, **payment_id**
- PK: (client_id, payment_id)
- FK: client_id → CLIENT.user_id; payment_id → PAYMENT.payment_id

### LEAVE_REQUEST
- Columns: **leave_id**, start_date, end_date, status, attorney_id, partner_id
- PK: leave_id
- FK: attorney_id → GENERAL_ATTORNEY.user_id; partner_id → MANAGING_PARTNER.user_id
- status ENUM('Pending','Approved','Rejected') [decided]
- CHECK (end_date >= start_date) [decided]
- attorney_id NOT NULL [inferred]; partner_id nullable until decided [decided]

### LEAVE_REASONS  (multivalued `reasons`)
- Columns: **leave_id**, **reason**
- PK: (leave_id, reason)
- FK: leave_id → LEAVE_REQUEST.leave_id

Reading note: FK targets were read from the connector routing in the schema image (each arrow lands on a PK). Verify against the image if anything looks off.

---

## 7. EER relationships and cardinalities (from `UPDATED_EER_drawio.png`)

Specialization:
- USER → {ADMIN, CLIENT, LAWYER}: **disjoint**, partial.
- LAWYER → {GENERAL_ATTORNEY, MANAGING_PARTNER}: **disjoint, total**.

Relationships (parent side 1 → child side N unless noted; "total" = every child row must participate):

| Relationship | Entities | Cardinality | Total participation |
|---|---|---|---|
| books | CLIENT – CONSULTATION | 1:N | CONSULTATION |
| attends | LAWYER – CONSULTATION | 1:N | CONSULTATION |
| requests_for | CLIENT – DOC_REVIEW | 1:N | DOC_REVIEW |
| submits | CLIENT – CASE | 1:N | CASE |
| performs | GENERAL_ATTORNEY – DOC_REVIEW | 1:N | none |
| handled by | GENERAL_ATTORNEY – CASE | 1:N | none |
| assigned by | MANAGING_PARTNER – CASE | 1:N | none |
| applies for | GENERAL_ATTORNEY – LEAVE_REQUEST | 1:N | LEAVE_REQUEST |
| manages | MANAGING_PARTNER – LEAVE_REQUEST | 1:N | none |
| classifies | CASE_TYPE – CASE | 1:N | CASE |
| billed by | CASE – INVOICE | 1:1 | CASE |
| billed by | DOC_REVIEW – INVOICE | 1:1 | DOC_REVIEW |
| settled by | INVOICE – PAYMENT | 1:1 | PAYMENT |
| receives | CASE – FEEDBACK | 1:1 | FEEDBACK |
| makes | CLIENT – PAYMENT | M:N | both sides |
| verifies | ADMIN – PAYMENT | 1:N | PAYMENT (relaxed by decision O2: admin_id nullable until verified) |

---

## 8. The 13 features (feature map; 6, 7 and 12 are built; 3, 4, 8, 9 are on hold, see section 3)

1. **Case Type and Fee Management**: Admin creates, edits, deletes case types and sets each type's fixed fee (e.g. Corporate = $5000). Admin can increase/decrease a type's fee.
2. **Lawyer Directory Management**: Admin adds/removes lawyers (General Attorney or Managing Partner), recording lawyer type, monthly salary and one or more fields of expertise.
3. **Client Registration**: Admin registers new clients and their company details.
4. **Case Registration**: Client submits a case with a type; it starts as **Pending** with payment **Due** and an invoice at the type's fixed fee.
5. **Case Assignment**: Managing Partner assigns a Pending case to a General Attorney; the case becomes **Ongoing**. The assigning partner and the assignment date are recorded on the case.
6. **Doc Review Application**: Client uploads a legal document as a PDF from their device (with a title) for review; starts as **Pending**. Payment is **prepaid**: an invoice is generated at submission, and the request only becomes available to General Attorneys once an Admin has verified its payment.
7. **Doc Review Execution**: General Attorney sees Pending doc reviews (those with a verified payment), accepts one, downloads and reviews the PDF, submits feedback; the review becomes **Completed**.
8. **Leave Application**: General Attorney applies for leave with dates and one or more reasons; starts as **Pending**.
9. **Leave Approval or Rejection**: Managing Partner approves or rejects a Pending leave request; the request records which partner handled it.
10. **Master Case Dashboard**: shows each case with its client, lawyer, case status and payment status, so clients see who handles their case and whether they owe money.
11. **Consultation Scheduler**: Client books a consultation slot with a lawyer; overlapping bookings for the same lawyer are rejected. Consultations are free of charge (good faith).
12. **Invoice Payment**: Client pays a **Due** invoice (a case invoice, or a doc review invoice before the review starts) inside the app. The payment is **simulated**: no card number or other payment details are collected and no external gateway is used; the client only chooses a payment method. The payment is saved as **awaiting verification** (no verifying Admin yet) and the invoice stays **Due**. Each invoice is settled by **one full payment**. An Admin then **verifies** the payment (recording who verified it and when); only then is the invoice marked **Paid**. The Admin can instead **reject** a payment so the client can pay again, and can still record an offline payment (which can be made jointly by more than one client) that is saved already verified.
13. **Client Feedback**: Once a case is **Done**, the client leaves feedback (rating and comment) on the case, linked to the General Attorney who handled it.

---

## 9. Business rules

Cases and fees
- R1. Registering a case creates, in one transaction: the INVOICE (amount = CASE_TYPE.fee at that moment, status Due), then the CASE (status Pending) pointing at it. Insert invoice first (`CASE.invoice_id` is NOT NULL).
- R2. Invoice amount is a **snapshot**: later fee changes never change existing invoices.
- R3. Case statuses: Pending → Ongoing → Done. Pending cases have NULL attorney_id, partner_id, assigned_date.
- R4. Assignment (Feature 5, out of scope) is by a Managing Partner to a General Attorney, sets attorney_id, partner_id, assigned_date and status = Ongoing together, only for a Pending case. **Not gated on payment.**
- R4b. The General Attorney handling a case marks it Done (not built yet).

Doc reviews (built: Features 6 and 7)
- R5. Submitting creates an INVOICE (amount = `DOC_REVIEW_FEE` from `config.py`, default 50, status Due) and the DOC_REVIEW (Pending). It stays invisible to General Attorneys until its invoice is Paid.
- R6. A General Attorney accepts one visible Pending review (status In Review, attorney_id set), writes feedback, and it becomes Completed (completed_at set).

Payments (built: Feature 12, in-app simulated payment, O2 changed to nullable `admin_id`)
- R7. One INVOICE is settled by exactly one full PAYMENT (`PAYMENT.invoice_id` UNIQUE, amount = invoice amount, copied from the invoice, never from a form). A client's in-app payment has one MAKES row (the client); an Admin-recorded offline payment may be joint (one MAKES row per paying client).
- R8. A client's payment is saved UNVERIFIED (`admin_id` and `verified_at` NULL) and the invoice stays Due. Only an Admin verifies it (sets `admin_id` and `verified_at`, invoice becomes Paid) or rejects it (MAKES rows and PAYMENT deleted, so the client can pay again). A payment is verified exactly when its invoice is Paid.
- R9. Case invoices are not gated: assignment does not depend on payment. Doc review invoices must be Paid before the review is visible (R5).

Leave
- R10. Only General Attorneys apply; a request has at least one reason (LEAVE_REASONS rows) and starts Pending. A Managing Partner approves/rejects and `partner_id` records who handled it. Approved leave has **no effect** on case assignment or consultation booking.

Consultations (out of scope)
- R11. Free of charge. A booking is rejected if it strictly overlaps another consultation of the same lawyer on the same date: `new.start_time < existing.end_time AND new.end_time > existing.start_time`. Touching slots are allowed. Require start_time < end_time.

Feedback (out of scope)
- R12. Only when the case is Done, one per case, by the case's client. The attorney concerned is `CASE.attorney_id`.

Users and access
- R13. Creating a client always inserts the USER row and the CLIENT row in one transaction (same pattern for any future admin/lawyer creation; a lawyer also needs exactly one of GENERAL_ATTORNEY / MANAGING_PARTNER consistent with `lawyer_type`, see the lawyer_type rule in section 4).
- R14. Role-based access on every route. Clients see only their own cases. `monthly_salary` is visible to Admin only. `password_hash` is never displayed.
- R15. No self-registration. Admin registers clients with a temporary password; no password-change feature. The first admin comes from `seed.sql`.
- R16. Dashboard (out of scope): use LEFT JOIN for lawyer (NULL on Pending cases); payment status = case invoice status.

---

## 10. Working agreements for Claude Code

- **Only build what the user asks for, in the order asked.** Done so far: `schema.sql`, `seed.sql`, `gen_hashes.py`, the Flask skeleton, Feature 6 and Feature 7 (section 12). Feature 12 is built (O2 changed to nullable `admin_id`). Next: whatever the user asks. F3, F4, F8, F9 are on hold.
- Never invent answers to OPEN items; ask.
- Keep each feature's SQL in separate, commented functions so each student can explain theirs at the viva.
- Do not build anything outside the SCOPE section.

---

## 11. Project layout and conventions

```
zane-specter/
├── CLAUDE.md
├── config.py            # settings from environment variables
├── app.py               # create_app(): blueprints, error pages, security setup
├── db.py                # get_connection() only; no query helpers
├── access.py            # session helpers + role decorators
├── documents.py         # PDF upload validation and download response (Features 6 and 7)
├── security.py          # hand-written CSRF check + security headers (added after the layout was approved)
├── gen_hashes.py        # demo password hashes for seed.sql (--check verifies them)
├── requirements.txt     # Flask, mysql-connector-python
├── sql/
│   ├── schema.sql       # FULL schema, 17 tables
│   └── seed.sql         # demo data + verification queries
├── routes/
│   ├── auth.py          # /, /login, /logout
│   ├── doc_reviews.py   # /doc-reviews/  (Feature 6, client side)
│   ├── payments.py      # /payments/     (Feature 12: client pays in the app, Admin verifies/rejects, offline record fallback)
│   ├── attorney.py      # /attorney/     (home + Feature 7 reviews; Feature 8 later)
│   ├── admin.py         # /admin/        (home; Feature 12 admin side and Feature 3 later)
│   ├── client.py        # /client/       (home; Feature 12 client side and Feature 4 later)
│   └── partner.py       # /partner/      (home; Feature 9 later)
├── templates/           # base.html, login.html, error.html, <role>/home.html,
│                        # doc_reviews/{index,new,detail}.html, attorney/{reviews,review}.html
├── static/              # css/style.css, js/app.js
├── tests/               # support.py (SQLite stand-in for MySQL), test_doc_chain.py, test_payments.py
└── docs/                # design/ (EER, schema diagram, feature map), reference/ (lab requirements)
```

Conventions every new route and template must follow:
- **Roles:** put a decorator from `access.py` under `@bp.route`: `admin_required`, `client_required`, `attorney_required` (lawyer + General Attorney), `partner_required` (lawyer + Managing Partner). Not logged in redirects to login; wrong role gives a 403 page.
- **SQL:** raw strings with `%s` placeholders, inside the route function, with a `#` comment directly above each `cursor.execute`. Open the connection with `get_connection()` and close it in `finally`; call `conn.commit()` after writes and `conn.rollback()` on failure. Autocommit is off. Multi-step writes (F3, F4, F8) are one transaction.
- **Forms:** every `<form method="post">` must contain `<input type="hidden" name="csrf_token" value="{{ csrf_token() }}">`, otherwise the POST is rejected with a 400.
- **No inline code:** the Content-Security-Policy allows scripts and styles only from this site. No `<script>` blocks, no `style="..."` attributes, no external fonts or libraries. Use `static/css/style.css` and `static/js/`.
- **Errors:** `abort(403)`, `abort(404)` etc. render `templates/error.html`; unexpected exceptions render a generic 500 page and are logged on the server only.
- Flash categories: `error`, `info`, `success`.
- If `schema.sql` has CHECK constraints that tie several columns together (see section 13), update those columns in **one** UPDATE statement.

## 12. How to run, and status

Settings come from environment variables: `SECRET_KEY` (required, 16+ characters), and optional `DB_HOST` (localhost), `DB_PORT` (3306), `DB_USER` (root), `DB_PASSWORD` (empty), `DB_NAME` (zane_specter), `COOKIE_SECURE` (set to 1 only when served over HTTPS), `DOC_REVIEW_FEE` (50), `FLASK_DEBUG`.

```
pip install -r requirements.txt
mysql -u root -p < sql/schema.sql
mysql -u root -p < sql/seed.sql
python -c "import secrets; print(secrets.token_hex(32))"     # use the output as SECRET_KEY
export SECRET_KEY=<that value>  DB_USER=root  DB_PASSWORD=<your mysql password>     # PowerShell: $env:SECRET_KEY="..."
flask --app app run                                          # then open http://127.0.0.1:5000
```

Demo logins (password for all: `ChangeMe123!`): `admin@zanespecter.test`, `rafiq@acmeholdings.test`, `nadia@brightpath.test`, `maya.chen@zanespecter.test` (General Attorney), `omar.farouk@zanespecter.test` (General Attorney), `elena.marsh@zanespecter.test` (Managing Partner).

Tests (no MySQL needed; they use a SQLite stand-in): `python -m unittest discover -s tests -v` (pytest also works). 80 tests cover Features 6, 7 and 12: transactions and rollback (forced failures via SQLite triggers), ownership, visibility of unpaid reviews, the guarded UPDATEs, the in-app pay / verify / reject flow, the offline fallback, the PAYMENT CHECK and UNIQUE rules, the seed verification queries, PDF upload validation and download access, CSRF, roles, CSP. The Feature 12 tests were mutation-checked (10 deliberate bugs, all caught).

Status: skeleton and Features 6, 7 and 12 are built and pass their tests in the SQLite stand-in. The skeleton also passed a 75-check suite. Nothing has been run against a real MySQL server by Claude (`mysql-connector-python` could not be installed in the build sandbox): the first real run is the user's. 

## 13. Reconciliation of the team's uploads (Dec 11)

Resolved:
- `sql/schema.sql` and `sql/seed.sql` in this project are now the team's versions (byte-identical to the uploads). `gen_hashes.py --check` passes on that seed; all 18 verification queries return 0 rows (check 7 now means: a payment is verified exactly when its invoice is Paid) in the SQLite stand-in.
- Feature 6 (`doc_reviews.py` and its three templates) was merged into the skeleton: per-route connections, a `#` comment above every query, CSRF field in the form, no inline style, `access.client_required`, files moved to `routes/` and `templates/doc_reviews/`. The old `tests/test_doc_reviews.py` (which assumed `db.get_db`) is replaced by `tests/test_doc_chain.py`.
- Feature 6 and Feature 7 are now in scope (section 3).

Still open: nothing. O2 was later decided as Option B and then changed to nullable `admin_id` (see section 5 and the decision log at the end); Feature 12 is built.

Schema differences from the original design, now in `sql/schema.sql`: UNIQUE `CASE_TYPE.type_name`; index `idx_consultation_lawyer_slot`; CHECKs on salary/fee/invoice/payment amounts > 0, consultation `end_time > start_time`, `FEEDBACK.rating` 1-5, `CASE` (Pending means no attorney/partner/assigned_date, otherwise all three; `assigned_date >= filed_date`), `LEAVE_REQUEST` (Pending means no partner, otherwise a partner; `end_date >= start_date`), `DOC_REVIEW` (status matches attorney/feedback/completed_at; `completed_at >= submitted_at`). Because of these CHECKs, update tied columns in ONE statement.


## Decision log: O2 changed from B to nullable `admin_id` (Feature 12, in-app payment)
- **What changed:** payments are now made inside the app (SIMULATED: no card numbers, no external gateway) and verified by an Admin afterwards. So `PAYMENT.admin_id` is no longer NOT NULL; this reverses the earlier O2 = B decision. `PAYMENT.verified_at DATETIME NULL` was added, and `CHECK ((admin_id IS NULL AND verified_at IS NULL) OR (admin_id IS NOT NULL AND verified_at IS NOT NULL))`. `UNIQUE(PAYMENT.invoice_id)` is kept.
- **Meaning:** a payment with `admin_id IS NULL` is awaiting verification and its invoice is still Due; a payment with `admin_id` set is verified and its invoice is Paid (seed check 7).
- **Client:** `/payments/due` lists the client's own Due invoices: "Pay now" (method select + button) if there is no payment, "Awaiting verification" (no button) if there is an unverified one. `POST /payments/pay/<invoice_id>`: own Due invoice with no payment only; one transaction inserts PAYMENT (admin_id NULL, verified_at NULL, amount from the invoice, `paid_at = NOW()`) and the client's MAKES row; the invoice stays Due.
- **Admin:** `/payments/admin` lists unverified payments (Verify / Reject) and Due invoices with no payment (Record offline payment). Verify: lock the payment `FOR UPDATE`, require `admin_id IS NULL`, `UPDATE PAYMENT SET admin_id, verified_at = NOW() WHERE ... AND admin_id IS NULL`, `UPDATE INVOICE SET status = 'Paid' WHERE ... AND status = 'Due'`, roll back if either changes 0 rows. Reject: delete MAKES rows then the PAYMENT in one transaction (only while unverified), so the client can pay again. Fallback `/payments/admin/<invoice_id>/record` stays: it inserts an already verified payment (any paying clients, joint allowed) and marks the invoice Paid; it is refused while the invoice has an unverified payment.
- **Seed:** payments 1-4 are verified (verified_at set). Payment 5 is UNVERIFIED, made by Rafiq on case invoice 2 ('Trademark infringement claim', Ongoing case), with its MAKES row. Invoice 9 ('Warehouse insurance policy') is deliberately left with no payment for the live demo.
- **Feature 7 is unchanged:** attorneys see a document only once its invoice is Paid, so a paid-but-unverified review stays hidden.
- **Diagrams:** the EER (PAYMENT total participation in "verifies") and the 3NF schema (no `verified_at`) are out of date for PAYMENT; the real database is authoritative.

## Earlier decision log (superseded): O2 = B (Feature 12)
- (Superseded) `PAYMENT.admin_id` stayed NOT NULL. The client pays outside the system; the Admin verifies and records the payment in ONE transaction (lock invoice FOR UPDATE, require Due, INSERT PAYMENT with amount copied from the invoice and admin_id = session user, INSERT one MAKES row per paying client, UPDATE INVOICE to Paid WHERE status = 'Due', roll back if that updates 0 rows).
- Client side is read-only: `/payments/due` lists the client's own Due invoices. Admin side: `/payments/admin` and `/payments/admin/<invoice_id>/record`.
- Live demo: invoice for 'Warehouse insurance policy' (Nadia's doc review, Due).


## Decision log: Feature 6 is a PDF upload
- The client uploads a PDF from their device instead of typing the document text. `DOC_REVIEW.text` was replaced by `document_name` + `document_data` (LONGBLOB). The file lives in the database (not on disk), so the file, its invoice and its review are saved in one transaction and `schema.sql` + `seed.sql` reset everything.
- Limits: PDF only, at most 5 MB (`DOC_MAX_BYTES`); requests over 6 MB get the 413 page. MySQL 8 (default `max_allowed_packet` 64 MB) is required; a very old MySQL with a 4 MB packet limit would reject large files.
- `seed.sql` stores four small demo PDFs as hex literals. Check 18 in `seed.sql` verifies every stored file starts with `%PDF-`.
- The EER attribute `text` and the 3NF schema column `text` on DOC_REVIEW are now out of date in the diagrams; the real database is authoritative.
