# ZANE-SPECTER Law Firm Management System

CSE370 Database Systems Lab project (Fall 2026). Flask + MySQL, raw SQL only (no ORM),
plain HTML/CSS/JS front end.

## Features built so far

| # | Feature | Who | Where |
|---|---------|-----|-------|
| 6 | Doc Review Application (PDF upload) | Client | `/doc-reviews/` |
| 12 | Invoice Payment (simulated in-app payment, Admin verifies) | Client, Admin | `/payments/due`, `/payments/admin` |
| 7 | Doc Review Execution | General Attorney | `/attorney/reviews` |

Not built yet: 1-5, 8-11, 13 (see `docs/design/feature_map_updated.pdf`).

## Setup

Requires Python 3.10+ and MySQL 8.0.16+ (CHECK constraints are enforced from 8.0.16).

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt

mysql -u root -p < sql/schema.sql    # creates the zane_specter database (17 tables)
mysql -u root -p < sql/seed.sql      # demo data; prints nothing when all checks pass
python gen_hashes.py --check         # confirms the demo password hashes are valid

python -c "import secrets; print(secrets.token_hex(32))"   # use as SECRET_KEY
export SECRET_KEY=<that value> DB_USER=root DB_PASSWORD=<your mysql password>
flask --app app run                  # http://127.0.0.1:5000
```

See `.env.example` for every setting.

## Demo logins (password for all: `ChangeMe123!`)

| Email | Role |
|-------|------|
| admin@zanespecter.test | Admin |
| rafiq@acmeholdings.test | Client (Acme Holdings) |
| nadia@brightpath.test | Client (BrightPath Logistics) |
| maya.chen@zanespecter.test | General Attorney |
| omar.farouk@zanespecter.test | General Attorney |
| elena.marsh@zanespecter.test | Managing Partner |

## Demo script (Features 6, 12, 7)

1. Log in as Nadia, open **Doc reviews**, enter a title and upload a PDF from your device (max 5 MB). An invoice for $50 is created (Due).
2. Open **Invoices due**: the invoice has a method select and a **Pay now** button. Pick a method and
   click it. This is a simulated payment (no card details are asked for). The row now shows
   **Awaiting verification** with no button, and the invoice is still Due.
3. Log in as the Admin, open **Payments**. The payment is listed under *Payments awaiting
   verification*: click **Verify** (the invoice becomes Paid) or **Reject** (the client can pay again).
4. Log in as Maya. The review now appears under **Doc reviews** (it stayed hidden while the payment
   was unverified). Download the PDF, accept the review and submit feedback.

Fallback: if a client paid outside the app, the Admin can use **Record offline payment** (under
*Invoices due with no payment*). It is saved already verified, any number of paying clients, and the
invoice becomes Paid.

For the ready-made case, use Nadia's "Warehouse insurance policy" (invoice 9, Due, no payment in the
seed). The seed also has one payment already awaiting verification: Rafiq's payment on the
"Trademark infringement claim" case (invoice 2), so the Admin screen has something to verify right away.
Re-run `schema.sql` then `seed.sql` to reset the demo data.

## Tests

```bash
python -m unittest discover -s tests -v
```

The tests run the real app against an in-memory SQLite copy of the schema and seed. SQLite is a
stand-in, so also run the app once against real MySQL.

## Project layout

```
zane-specter/
├── README.md
├── CLAUDE.md               # project spec, decisions and conventions (read this first)
├── requirements.txt
├── .env.example            # settings the app reads from the environment
├── .gitignore
├── app.py                  # create_app(): blueprints and error pages
├── config.py               # settings from environment variables
├── db.py                   # get_connection() only; no query helpers
├── access.py               # session helpers and role decorators
├── security.py             # hand-written CSRF check and security headers
├── documents.py            # PDF upload validation and download (Features 6 and 7)
├── gen_hashes.py           # demo password hashes for seed.sql
├── sql/
│   ├── schema.sql          # full 3NF schema, 17 tables
│   └── seed.sql            # demo data and verification queries
├── routes/                 # one file per area; raw SQL lives here
│   ├── auth.py             # login, logout
│   ├── doc_reviews.py      # Feature 6
│   ├── payments.py         # Feature 12
│   ├── attorney.py         # Feature 7
│   ├── admin.py  client.py  partner.py   # role home pages
├── templates/              # Jinja pages, one folder per area
├── static/
│   ├── css/style.css
│   └── js/app.js
├── tests/                  # support.py (SQLite stand-in), test_doc_chain.py, test_payments.py
└── docs/
    ├── design/             # EER, 3NF schema diagram, feature map
    └── reference/          # CSE370 lab requirements
```

## Design notes

- Doc review documents are PDFs uploaded from the client's device and stored in the database
  (`DOC_REVIEW.document_data`, a LONGBLOB), so the file, its invoice and its review are saved
  in one transaction. Limit: 5 MB. Use MySQL 8 (its default `max_allowed_packet` is 64 MB).
  Files are downloaded, never shown inline.

- `USER.password_hash` exists in the real database for login but is intentionally left out of the
  EER and schema diagrams (faculty said it is not needed there).
- `PAYMENT.admin_id` is NULL-able and `PAYMENT.verified_at` was added (decision O2 changed from
  "NOT NULL" to "nullable"): the client pays inside the app (simulated, no card data), which saves the
  payment as unverified (`admin_id` and `verified_at` NULL) while the invoice stays Due. An Admin then
  verifies it (both columns set, invoice Paid in the same transaction) or rejects it (the payment and its
  MAKES rows are deleted so the client can pay again). A CHECK keeps the two columns NULL together or set
  together. The EER and 3NF diagrams still show the old PAYMENT; the real database is authoritative.
