-- =====================================================================
-- ZANE-SPECTER Law Firm Management System: FULL schema (17 tables)
-- CSE370 Database Systems Lab, Fall 2026
--
-- Target: MySQL 8.0.16 or newer (CHECK constraints are enforced from
--         8.0.16; MariaDB 10.2.1+ also enforces them).
-- Run:    mysql -u <user> -p < sql/schema.sql
--
-- WARNING: this script DROPS and recreates the database zane_specter.
--
-- Source of truth: SCHEMA_3NF.png and UPDATED_EER_drawio.png, plus the
-- team decisions recorded in CLAUDE.md. Intentional differences from the
-- diagrams:
--   * USER.password_hash added (not shown in the diagrams on purpose).
--   * USER.email is UNIQUE (login identifier).
--   * UNIQUE on CASE.invoice_id, DOC_REVIEW.invoice_id,
--     PAYMENT.invoice_id and FEEDBACK.case_id (the 1:1 relationships).
--   * UNIQUE on CASE_TYPE.type_name (case types are looked up by name).
--   * PAYMENT.admin_id is NULL-able and PAYMENT.verified_at is added
--     (decision O2 changed from "NOT NULL" to "nullable"): the client
--     pays inside the app (simulated, no card data), which saves the
--     payment as unverified (admin_id and verified_at NULL); an Admin
--     verifies it afterwards (both columns set, invoice becomes Paid).
--     A CHECK keeps the two columns NULL together or set together.
--   * CASE.attorney_id, CASE.partner_id, CASE.assigned_date and
--     LEAVE_REQUEST.partner_id are NULL until assigned / decided.
--   * Status columns are ENUMs with the agreed values.
--   * CHECK constraints (enforced from MySQL 8.0.16) keep the data
--     consistent with the business rules:
--       - money columns (fee, invoice/payment amount, salary) > 0
--       - CONSULTATION end_time > start_time
--       - LEAVE_REQUEST end_date >= start_date
--       - FEEDBACK.rating between 1 and 5
--       - CASE: Pending <=> no attorney, partner or assigned_date
--       - LEAVE_REQUEST: Pending <=> no partner
--       - DOC_REVIEW: status matches attorney, feedback and completed_at
--       - PAYMENT: admin_id and verified_at are both NULL or both set
-- No ON DELETE clauses are used (MySQL default: RESTRICT), so a row that
-- is still referenced cannot be deleted. The application must handle
-- that error (for example deleting a CASE_TYPE that has cases).
--
-- Rules the database cannot express and the application must keep:
--   * USER.role matches the one subtype table the user is in.
--   * LAWYER.lawyer_type matches GENERAL_ATTORNEY / MANAGING_PARTNER.
--   * An invoice belongs to a CASE or to a DOC_REVIEW, never both.
--   * A payment is verified exactly when its invoice is Paid: the
--     payment's admin_id/verified_at and the invoice's Paid status are
--     set together in one transaction (Feature 12). A payment and its
--     MAKES rows are also written together in one transaction.
--   * A DOC_REVIEW leaves Pending only when its invoice is Paid.
--   * Overlapping CONSULTATIONs for a lawyer are rejected (Feature 11),
--     checked and inserted in one transaction.
-- sql/seed.sql has verification queries for all of these.
--
-- Names USER and CASE are reserved/ambiguous in MySQL, and `comment` is a
-- keyword, so they are always written with backticks.
-- =====================================================================

-- Start from a clean database so the script can be re-run during development.
DROP DATABASE IF EXISTS zane_specter;
CREATE DATABASE zane_specter CHARACTER SET utf8mb4;
USE zane_specter;


-- ---------------------------------------------------------------------
-- USER: supertype of ADMIN, CLIENT and LAWYER. Holds the login data.
-- ---------------------------------------------------------------------
CREATE TABLE `USER` (
    user_id       INT AUTO_INCREMENT PRIMARY KEY,
    name          VARCHAR(100) NOT NULL,
    email         VARCHAR(255) NOT NULL,
    role          ENUM('admin', 'client', 'lawyer') NOT NULL,
    password_hash VARCHAR(255) NOT NULL,   -- werkzeug hash, never plain text
    CONSTRAINT uq_user_email UNIQUE (email)
) ENGINE = InnoDB;

-- ADMIN: subtype of USER (no extra attributes).
CREATE TABLE ADMIN (
    user_id INT PRIMARY KEY,
    CONSTRAINT fk_admin_user FOREIGN KEY (user_id) REFERENCES `USER` (user_id)
) ENGINE = InnoDB;

-- CLIENT: subtype of USER, a company that hires the firm.
CREATE TABLE CLIENT (
    user_id         INT PRIMARY KEY,
    company_name    VARCHAR(150) NOT NULL,
    company_address VARCHAR(255) NOT NULL,
    contact_phone   VARCHAR(30)  NOT NULL,
    CONSTRAINT fk_client_user FOREIGN KEY (user_id) REFERENCES `USER` (user_id)
) ENGINE = InnoDB;

-- LAWYER: subtype of USER. lawyer_type must always match the subtype
-- table the lawyer is in (GENERAL_ATTORNEY or MANAGING_PARTNER only).
CREATE TABLE LAWYER (
    user_id        INT PRIMARY KEY,
    lawyer_type    ENUM('General Attorney', 'Managing Partner') NOT NULL,
    monthly_salary DECIMAL(10, 2) NOT NULL,
    CONSTRAINT chk_lawyer_salary CHECK (monthly_salary > 0),
    CONSTRAINT fk_lawyer_user FOREIGN KEY (user_id) REFERENCES `USER` (user_id)
) ENGINE = InnoDB;

-- LAWYER_EXPERTISE: the multivalued attribute field_of_expertise of LAWYER.
CREATE TABLE LAWYER_EXPERTISE (
    user_id            INT NOT NULL,
    field_of_expertise VARCHAR(100) NOT NULL,
    PRIMARY KEY (user_id, field_of_expertise),
    CONSTRAINT fk_expertise_lawyer FOREIGN KEY (user_id) REFERENCES LAWYER (user_id)
) ENGINE = InnoDB;

-- GENERAL_ATTORNEY: subtype of LAWYER (handles cases, doc reviews, applies for leave).
CREATE TABLE GENERAL_ATTORNEY (
    user_id INT PRIMARY KEY,
    CONSTRAINT fk_ga_lawyer FOREIGN KEY (user_id) REFERENCES LAWYER (user_id)
) ENGINE = InnoDB;

-- MANAGING_PARTNER: subtype of LAWYER (assigns cases, decides leave requests).
CREATE TABLE MANAGING_PARTNER (
    user_id INT PRIMARY KEY,
    CONSTRAINT fk_mp_lawyer FOREIGN KEY (user_id) REFERENCES LAWYER (user_id)
) ENGINE = InnoDB;


-- ---------------------------------------------------------------------
-- CASE_TYPE: kinds of cases with their fixed fee (Feature 1 manages it).
-- ---------------------------------------------------------------------
CREATE TABLE CASE_TYPE (
    type_id   INT AUTO_INCREMENT PRIMARY KEY,
    type_name VARCHAR(100) NOT NULL,
    fee       DECIMAL(10, 2) NOT NULL,
    CONSTRAINT uq_case_type_name UNIQUE (type_name),
    CONSTRAINT chk_case_type_fee CHECK (fee > 0)
) ENGINE = InnoDB;

-- INVOICE: one bill, for either one case or one doc review.
-- Status Due -> Paid.
CREATE TABLE INVOICE (
    invoice_id  INT AUTO_INCREMENT PRIMARY KEY,
    amount      DECIMAL(10, 2) NOT NULL,   -- snapshot of the fee when issued
    status      ENUM('Due', 'Paid') NOT NULL DEFAULT 'Due',
    issued_date DATE NOT NULL,
    CONSTRAINT chk_invoice_amount CHECK (amount > 0)
) ENGINE = InnoDB;


-- ---------------------------------------------------------------------
-- CONSULTATION: free consultation slot between a client and a lawyer.
-- ---------------------------------------------------------------------
CREATE TABLE CONSULTATION (
    consultation_id INT AUTO_INCREMENT PRIMARY KEY,
    consult_date    DATE NOT NULL,
    start_time      TIME NOT NULL,
    end_time        TIME NOT NULL,
    client_id       INT NOT NULL,
    lawyer_id       INT NOT NULL,
    CONSTRAINT chk_consultation_times CHECK (end_time > start_time),
    CONSTRAINT fk_consultation_client FOREIGN KEY (client_id) REFERENCES CLIENT (user_id),
    CONSTRAINT fk_consultation_lawyer FOREIGN KEY (lawyer_id) REFERENCES LAWYER (user_id)
) ENGINE = InnoDB;

-- Speeds up the Feature 11 overlap check (same lawyer, same day).
CREATE INDEX idx_consultation_lawyer_slot
    ON CONSULTATION (lawyer_id, consult_date, start_time);

-- DOC_REVIEW: a legal document a client submits for review (prepaid).
-- attorney_id, feedback and completed_at stay NULL until the review is
-- accepted / completed. Each review has exactly one invoice (UNIQUE).
-- Note: DOC_REVIEW.feedback is the attorney's review, unrelated to FEEDBACK.
CREATE TABLE DOC_REVIEW (
    review_id    INT AUTO_INCREMENT PRIMARY KEY,
    title        VARCHAR(200) NOT NULL,
    document_name VARCHAR(255) NOT NULL,   -- original file name, e.g. contract.pdf
    document_data LONGBLOB NOT NULL,       -- the PDF file itself (the app accepts up to 5 MB)
    status       ENUM('Pending', 'In Review', 'Completed') NOT NULL DEFAULT 'Pending',
    submitted_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    feedback     TEXT NULL,
    completed_at DATETIME NULL,
    client_id    INT NOT NULL,
    attorney_id  INT NULL,
    invoice_id   INT NOT NULL,
    CONSTRAINT uq_docreview_invoice UNIQUE (invoice_id),
    CONSTRAINT chk_docreview_state CHECK (
        (status = 'Pending'   AND attorney_id IS NULL     AND feedback IS NULL     AND completed_at IS NULL)
     OR (status = 'In Review' AND attorney_id IS NOT NULL AND feedback IS NULL     AND completed_at IS NULL)
     OR (status = 'Completed' AND attorney_id IS NOT NULL AND feedback IS NOT NULL AND completed_at IS NOT NULL)),
    CONSTRAINT chk_docreview_dates CHECK (completed_at IS NULL OR completed_at >= submitted_at),
    CONSTRAINT fk_docreview_client   FOREIGN KEY (client_id)   REFERENCES CLIENT (user_id),
    CONSTRAINT fk_docreview_attorney FOREIGN KEY (attorney_id) REFERENCES GENERAL_ATTORNEY (user_id),
    CONSTRAINT fk_docreview_invoice  FOREIGN KEY (invoice_id)  REFERENCES INVOICE (invoice_id)
) ENGINE = InnoDB;

-- CASE: a legal case a client submits. Starts Pending with its invoice Due.
-- attorney_id, partner_id and assigned_date are NULL until a Managing
-- Partner assigns a General Attorney. Each case has exactly one invoice (UNIQUE).
CREATE TABLE `CASE` (
    case_id       INT AUTO_INCREMENT PRIMARY KEY,
    title         VARCHAR(200) NOT NULL,
    description   TEXT NOT NULL,
    status        ENUM('Pending', 'Ongoing', 'Done') NOT NULL DEFAULT 'Pending',
    filed_date    DATE NOT NULL,
    assigned_date DATE NULL,
    client_id     INT NOT NULL,
    attorney_id   INT NULL,
    partner_id    INT NULL,
    type_id       INT NOT NULL,
    invoice_id    INT NOT NULL,
    CONSTRAINT uq_case_invoice UNIQUE (invoice_id),
    CONSTRAINT chk_case_assignment CHECK (
        (status = 'Pending'  AND attorney_id IS NULL     AND partner_id IS NULL     AND assigned_date IS NULL)
     OR (status <> 'Pending' AND attorney_id IS NOT NULL AND partner_id IS NOT NULL AND assigned_date IS NOT NULL)),
    CONSTRAINT chk_case_dates CHECK (assigned_date IS NULL OR assigned_date >= filed_date),
    CONSTRAINT fk_case_client   FOREIGN KEY (client_id)   REFERENCES CLIENT (user_id),
    CONSTRAINT fk_case_attorney FOREIGN KEY (attorney_id) REFERENCES GENERAL_ATTORNEY (user_id),
    CONSTRAINT fk_case_partner  FOREIGN KEY (partner_id)  REFERENCES MANAGING_PARTNER (user_id),
    CONSTRAINT fk_case_type     FOREIGN KEY (type_id)     REFERENCES CASE_TYPE (type_id),
    CONSTRAINT fk_case_invoice  FOREIGN KEY (invoice_id)  REFERENCES INVOICE (invoice_id)
) ENGINE = InnoDB;

-- FEEDBACK: the client's rating of a finished case; at most one per case (UNIQUE).
CREATE TABLE FEEDBACK (
    feedback_id INT AUTO_INCREMENT PRIMARY KEY,
    rating      TINYINT NOT NULL,
    `comment`   TEXT NULL,
    given_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    case_id     INT NOT NULL,
    CONSTRAINT uq_feedback_case UNIQUE (case_id),
    CONSTRAINT chk_feedback_rating CHECK (rating BETWEEN 1 AND 5),
    CONSTRAINT fk_feedback_case FOREIGN KEY (case_id) REFERENCES `CASE` (case_id)
) ENGINE = InnoDB;

-- PAYMENT: the single full payment that settles one invoice (UNIQUE).
-- The client pays inside the app (simulated): the row is saved with
-- admin_id and verified_at NULL ("awaiting verification") and the
-- invoice stays Due. When an Admin verifies it, admin_id and
-- verified_at are set and the invoice becomes Paid. An offline payment
-- recorded by an Admin is inserted already verified.
CREATE TABLE PAYMENT (
    payment_id  INT AUTO_INCREMENT PRIMARY KEY,
    amount      DECIMAL(10, 2) NOT NULL,
    paid_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,   -- when the client paid
    method      VARCHAR(50) NOT NULL,
    invoice_id  INT NOT NULL,
    admin_id    INT NULL,        -- the verifying Admin; NULL until verified
    verified_at DATETIME NULL,   -- when it was verified; NULL until verified
    CONSTRAINT uq_payment_invoice UNIQUE (invoice_id),
    CONSTRAINT chk_payment_amount CHECK (amount > 0),
    CONSTRAINT chk_payment_verification CHECK (
        (admin_id IS NULL AND verified_at IS NULL)
     OR (admin_id IS NOT NULL AND verified_at IS NOT NULL)),
    CONSTRAINT fk_payment_invoice FOREIGN KEY (invoice_id) REFERENCES INVOICE (invoice_id),
    CONSTRAINT fk_payment_admin   FOREIGN KEY (admin_id)   REFERENCES ADMIN (user_id)
) ENGINE = InnoDB;

-- MAKES: which clients paid a payment (M:N, allows joint payments).
CREATE TABLE MAKES (
    client_id  INT NOT NULL,
    payment_id INT NOT NULL,
    PRIMARY KEY (client_id, payment_id),
    CONSTRAINT fk_makes_client  FOREIGN KEY (client_id)  REFERENCES CLIENT (user_id),
    CONSTRAINT fk_makes_payment FOREIGN KEY (payment_id) REFERENCES PAYMENT (payment_id)
) ENGINE = InnoDB;


-- ---------------------------------------------------------------------
-- LEAVE_REQUEST: a General Attorney's leave application.
-- partner_id is NULL until a Managing Partner approves or rejects it.
-- ---------------------------------------------------------------------
CREATE TABLE LEAVE_REQUEST (
    leave_id    INT AUTO_INCREMENT PRIMARY KEY,
    start_date  DATE NOT NULL,
    end_date    DATE NOT NULL,
    status      ENUM('Pending', 'Approved', 'Rejected') NOT NULL DEFAULT 'Pending',
    attorney_id INT NOT NULL,
    partner_id  INT NULL,
    CONSTRAINT chk_leave_dates CHECK (end_date >= start_date),
    CONSTRAINT chk_leave_decision CHECK (
        (status = 'Pending'  AND partner_id IS NULL)
     OR (status <> 'Pending' AND partner_id IS NOT NULL)),
    CONSTRAINT fk_leave_attorney FOREIGN KEY (attorney_id) REFERENCES GENERAL_ATTORNEY (user_id),
    CONSTRAINT fk_leave_partner  FOREIGN KEY (partner_id)  REFERENCES MANAGING_PARTNER (user_id)
) ENGINE = InnoDB;

-- LEAVE_REASONS: the multivalued attribute reasons of LEAVE_REQUEST.
CREATE TABLE LEAVE_REASONS (
    leave_id INT NOT NULL,
    reason   VARCHAR(255) NOT NULL,
    PRIMARY KEY (leave_id, reason),
    CONSTRAINT fk_reasons_leave FOREIGN KEY (leave_id) REFERENCES LEAVE_REQUEST (leave_id)
) ENGINE = InnoDB;
