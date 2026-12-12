"""Helpers for the PDF documents clients upload for review (Features 6 and 7).

The PDF itself is stored in the database (DOC_REVIEW.document_data, a LONGBLOB), so
the file, its invoice and its review are saved in one transaction: all or nothing.
"""
import io

from flask import send_file
from werkzeug.utils import secure_filename

import config

NAME_MAX = 255  # DOC_REVIEW.document_name is VARCHAR(255)


def check_pdf(upload):
    """Validate an uploaded file. Returns (file_name, data, error_message).

    Accepted: a non-empty file named *.pdf, at most config.DOC_MAX_BYTES, whose first
    bytes are the PDF signature "%PDF-". When something is wrong, file_name and data
    are None and error_message says what to fix.
    """
    if upload is None or not upload.filename:
        return None, None, "Please choose a PDF file to upload."
    # secure_filename strips paths and odd characters, so the stored name is always safe to show
    name = secure_filename(upload.filename) or "document.pdf"
    if not name.lower().endswith(".pdf"):
        return None, None, "Only PDF files are accepted."
    if len(name) > NAME_MAX:
        name = name[: NAME_MAX - 4] + ".pdf"
    limit = config.DOC_MAX_BYTES
    data = upload.read(limit + 1)  # read one byte past the limit so "too big" is detectable
    if len(data) > limit:
        return None, None, f"The file is too large. The limit is {limit // (1024 * 1024)} MB."
    if not data:
        return None, None, "The file is empty."
    if not data.startswith(b"%PDF-"):
        return None, None, "That file is not a valid PDF."
    return name, data, None


def pdf_download(name, data):
    """A response that downloads the stored PDF (never shown inline in the browser)."""
    return send_file(
        io.BytesIO(bytes(data)),  # MySQL returns bytes or bytearray depending on the driver
        mimetype="application/pdf",
        as_attachment=True,
        download_name=name,
    )
