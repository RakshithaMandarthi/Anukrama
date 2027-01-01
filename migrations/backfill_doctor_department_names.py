"""Backfill blank doctor department names from verified department IDs.

Run from the repository root after configuring MYSQL_USER and MYSQL_PASSWORD:
    python migrations\\backfill_doctor_department_names.py

This updates only blank doctors.department values with a unique matching
departments.department_name. It does not alter the database schema.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db import get_db_connection


def _columns(cursor, table_name):
    cursor.execute(
        """
        SELECT COLUMN_NAME
        FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s
        """,
        (table_name,),
    )
    return {row["COLUMN_NAME"] for row in cursor.fetchall()}


def backfill():
    connection = get_db_connection()
    cursor = None
    try:
        cursor = connection.cursor(dictionary=True)
        doctor_columns = _columns(cursor, "doctors")
        if not {"doctor_id", "department"}.issubset(doctor_columns):
            raise RuntimeError(
                "The doctors table must contain doctor_id and department."
            )

        department_columns = _columns(cursor, "departments")
        has_verified_department_source = (
            "department_id" in doctor_columns
            and {"department_id", "department_name"}.issubset(department_columns)
        )
        if has_verified_department_source:
            cursor.execute(
                """
                SELECT d.doctor_id, d.department,
                       (
                           SELECT COUNT(*)
                           FROM departments AS matches
                           WHERE matches.department_id = d.department_id
                       ) AS department_match_count,
                       (
                           SELECT MIN(matches.department_name)
                           FROM departments AS matches
                           WHERE matches.department_id = d.department_id
                       ) AS matched_department
                FROM doctors AS d
                WHERE d.department IS NULL OR TRIM(d.department) = ''
                ORDER BY d.doctor_id
                """
            )
        else:
            cursor.execute(
                """
                SELECT doctor_id, department, 0 AS department_match_count,
                       NULL AS matched_department
                FROM doctors
                WHERE department IS NULL OR TRIM(department) = ''
                ORDER BY doctor_id
                """
            )

        unresolved = []
        updated = 0
        for row in cursor.fetchall():
            candidate = row.get("matched_department")
            if (
                row.get("department_match_count") != 1
                or not isinstance(candidate, str)
                or not candidate.strip()
            ):
                unresolved.append(row["doctor_id"])
                continue

            cursor.execute(
                """
                UPDATE doctors
                SET department = %s
                WHERE doctor_id = %s
                  AND (department IS NULL OR TRIM(department) = '')
                """,
                (candidate.strip(), row["doctor_id"]),
            )
            updated += cursor.rowcount

        connection.commit()
        print("Doctor department names updated:", updated)
        print("Unresolved doctor IDs:", ", ".join(unresolved) if unresolved else "none")
    except Exception:
        connection.rollback()
        raise
    finally:
        if cursor is not None:
            cursor.close()
        connection.close()


if __name__ == "__main__":
    backfill()
