"""Database connection. This is the ONLY thing db.py does: open a connection.

All SQL is written as raw strings with %s placeholders inside the route
functions (hard rule 1), so every query is visible where it is used.
Each route opens its own connection and closes it in a finally block:

    conn = get_connection()
    try:
        cur = conn.cursor(dictionary=True)
        # <comment saying what this query does>
        cur.execute("SELECT ... WHERE x = %s", (value,))
        ...
        conn.commit()          # only after writes; call conn.rollback() on failure
    finally:
        conn.close()
"""
import mysql.connector

import config


def get_connection():
    """Open a new MySQL connection. Autocommit is off, so writes need conn.commit()."""
    return mysql.connector.connect(
        host=config.DB_HOST,
        port=config.DB_PORT,
        user=config.DB_USER,
        password=config.DB_PASSWORD,
        database=config.DB_NAME,
        charset="utf8mb4",
        autocommit=False,
        connection_timeout=5,
    )
