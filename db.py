import os
import mysql.connector


def get_db_connection():
    """Connect to the ANUKRAMA database hosted on your friend's laptop."""

    connection = mysql.connector.connect(
        host="100.79.44.107",
        port=3306,
        database="anukrama",
        user=os.getenv("MYSQL_USER", "anukrama_friend"),
        password=os.getenv("MYSQL_PASSWORD"),
        connection_timeout=10
    )

    return connection


def test_database_connection():
    """Test database connection and display the actual error."""

    try:
        connection = get_db_connection()

        try:
            cursor = connection.cursor()
            cursor.execute("SELECT 1")
            result = cursor.fetchone()
            cursor.close()
            return result == (1,)

        finally:
            connection.close()

    except Exception as e:
        print("ACTUAL DATABASE ERROR:", repr(e))
        raise













