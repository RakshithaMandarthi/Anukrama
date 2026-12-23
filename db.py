import os

import mysql.connector


def test_database_connection():
    """Connect to the configured database and run a read-only health check."""
    user = os.getenv("MYSQL_USER")
    password = os.getenv("MYSQL_PASSWORD")
    missing_settings = [
        name
        for name, value in (
            ("MYSQL_USER", user),
            ("MYSQL_PASSWORD", password),
        )
        if value is None
    ]
    if missing_settings:
        raise RuntimeError(
            "Set the following environment variables before testing: "
            + ", ".join(missing_settings)
        )

    connection = mysql.connector.connect(
        host="localhost",
        port=3306,
        database="anukrama",
        user=user,
        password=password,
        connection_timeout=5,
    )
    try:
        cursor = connection.cursor()
        try:
            cursor.execute("SELECT 1")
            cursor.fetchone()
        finally:
            cursor.close()
    finally:
        connection.close()
def get_db_connection():
    """Create and return a database connection."""

    user = os.getenv("MYSQL_USER")
    password = os.getenv("MYSQL_PASSWORD")

    if not user or not password:
        raise RuntimeError(
            "Set MYSQL_USER and MYSQL_PASSWORD before connecting."
        )

    connection = mysql.connector.connect(
        host="localhost",
        port=3306,
        database="anukrama",
        user=user,
        password=password,
        connection_timeout=5
    )

    return connection