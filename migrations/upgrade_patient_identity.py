"""Upgrade patient identity storage before deploying the registration changes.

Run from the repository root after setting MYSQL_USER and MYSQL_PASSWORD:
    python migrations\\upgrade_patient_identity.py

This migration keeps patient_id unique while replacing a single-column unique
phone index with a non-unique index so family members can share a phone number.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from db import get_db_connection


REQUIRED_TABLES = ("patients", "users", "patient_id_settings")
PATIENT_ID_PATTERN = r"^P[0-9]+$"


def _table_metadata(cursor):
    cursor.execute(
        """
        SELECT TABLE_NAME, ENGINE
        FROM information_schema.TABLES
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME IN (%s, %s, %s)
        """,
        REQUIRED_TABLES,
    )
    return {row["TABLE_NAME"]: row["ENGINE"] for row in cursor.fetchall()}


def _columns(cursor, table_name):
    cursor.execute(
        """
        SELECT COLUMN_NAME, DATA_TYPE, COLUMN_TYPE, CHARACTER_MAXIMUM_LENGTH,
               CHARACTER_SET_NAME, COLLATION_NAME, NUMERIC_PRECISION
        FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s
        """,
        (table_name,),
    )
    return {row["COLUMN_NAME"]: row for row in cursor.fetchall()}


def _unique_indexes(cursor):
    cursor.execute(
        """
        SELECT INDEX_NAME, NON_UNIQUE, COLUMN_NAME, SEQ_IN_INDEX
        FROM information_schema.STATISTICS
        WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'patients'
        ORDER BY INDEX_NAME, SEQ_IN_INDEX
        """
    )
    indexes = {}
    for row in cursor.fetchall():
        indexes.setdefault(row["INDEX_NAME"], []).append(
            (row["COLUMN_NAME"], row["NON_UNIQUE"])
        )
    return indexes


def _has_single_column_unique_index(indexes, column_name):
    return any(
        len(columns) == 1
        and columns[0][0] == column_name
        and columns[0][1] == 0
        for columns in indexes.values()
    )


def _duplicate_group_count(cursor, expression, where_clause=""):
    cursor.execute(
        f"""
        SELECT COUNT(*) AS duplicate_groups
        FROM (
            SELECT {expression}
            FROM patients
            {where_clause}
            GROUP BY {expression}
            HAVING COUNT(*) > 1
        ) AS duplicate_values
        """
    )
    return cursor.fetchone()["duplicate_groups"]


def _index_name(indexes, base_name):
    if base_name not in indexes:
        return base_name
    suffix = 2
    while f"{base_name}_{suffix}" in indexes:
        suffix += 1
    return f"{base_name}_{suffix}"


def _widen_patient_id_if_needed(cursor, columns):
    patient_id = columns["patient_id"]
    length = patient_id["CHARACTER_MAXIMUM_LENGTH"]
    if patient_id["DATA_TYPE"] not in {"char", "varchar"}:
        raise RuntimeError("patients.patient_id must use a CHAR or VARCHAR column.")
    if length is None or length >= 9:
        return

    cursor.execute(
        """
        SELECT COUNT(*) AS references_count
        FROM information_schema.KEY_COLUMN_USAGE
        WHERE REFERENCED_TABLE_SCHEMA = DATABASE()
          AND REFERENCED_TABLE_NAME = 'patients'
          AND REFERENCED_COLUMN_NAME = 'patient_id'
        """
    )
    if cursor.fetchone()["references_count"]:
        raise RuntimeError(
            "patients.patient_id is too short and is referenced by a foreign key. "
            "Widen the related key columns together before running this migration."
        )
    cursor.execute(
        "SELECT COUNT(*) AS null_count FROM patients WHERE patient_id IS NULL"
    )
    if cursor.fetchone()["null_count"]:
        raise RuntimeError(
            "Resolve patient rows without IDs before widening patients.patient_id."
        )

    character_clause = ""
    if patient_id["CHARACTER_SET_NAME"]:
        character_clause = " CHARACTER SET " + patient_id["CHARACTER_SET_NAME"]
    if patient_id["COLLATION_NAME"]:
        character_clause += " COLLATE " + patient_id["COLLATION_NAME"]
    cursor.execute(
        "ALTER TABLE patients MODIFY COLUMN patient_id VARCHAR(32)"
        + character_clause
        + " NOT NULL"
    )


def migrate():
    connection = get_db_connection()
    cursor = None
    try:
        cursor = connection.cursor(dictionary=True)
        tables = _table_metadata(cursor)
        missing_tables = set(REQUIRED_TABLES) - set(tables)
        if missing_tables:
            raise RuntimeError(
                "Required database tables are missing: "
                + ", ".join(sorted(missing_tables))
            )

        patient_columns = _columns(cursor, "patients")
        counter_columns = _columns(cursor, "patient_id_settings")
        if not {"patient_id", "phone", "full_name"}.issubset(patient_columns):
            raise RuntimeError("The patients table is missing required identity columns.")
        required_counter_columns = {
            "setting_id",
            "id_prefix",
            "starting_number",
            "next_number",
            "number_of_digits",
        }
        if not required_counter_columns.issubset(counter_columns):
            raise RuntimeError(
                "patient_id_settings does not match the expected counter schema."
            )

        for table_name, engine in tables.items():
            if engine != "InnoDB":
                cursor.execute(
                    f"ALTER TABLE `{table_name}` ENGINE=InnoDB"
                )

        _widen_patient_id_if_needed(cursor, patient_columns)

        patient_columns = _columns(cursor, "patients")
        if "email" not in patient_columns:
            cursor.execute(
                "ALTER TABLE patients ADD COLUMN email VARCHAR(254) NULL"
            )
        else:
            email_column = patient_columns["email"]
            if (
                email_column["DATA_TYPE"] not in {"char", "varchar"}
                or email_column["CHARACTER_MAXIMUM_LENGTH"] is None
                or email_column["CHARACTER_MAXIMUM_LENGTH"] < 254
            ):
                raise RuntimeError(
                    "patients.email must be a CHAR or VARCHAR column of at least 254 characters."
                )

        patient_columns = _columns(cursor, "patients")
        phone_column = patient_columns["phone"]
        if (
            phone_column["DATA_TYPE"] not in {"char", "varchar"}
            or phone_column["CHARACTER_MAXIMUM_LENGTH"] is None
            or phone_column["CHARACTER_MAXIMUM_LENGTH"] < 15
        ):
            raise RuntimeError(
                "patients.phone must be a CHAR or VARCHAR column of at least 15 characters."
            )
        if patient_columns["email"]["CHARACTER_MAXIMUM_LENGTH"] < 254:
            raise RuntimeError("patients.email cannot store a complete email address.")

        for column_name in ("patient_id",):
            duplicates = _duplicate_group_count(
                cursor,
                f"`{column_name}`",
                f"WHERE `{column_name}` IS NOT NULL",
            )
            if duplicates:
                raise RuntimeError(
                    f"Resolve duplicate patients.{column_name} values before adding its unique constraint."
                )
        duplicate_emails = _duplicate_group_count(
            cursor,
            "LOWER(TRIM(email))",
            "WHERE email IS NOT NULL",
        )
        if duplicate_emails:
            raise RuntimeError(
                "Resolve duplicate patient email addresses before adding the unique constraint."
            )

        indexes = _unique_indexes(cursor)
        for index_name, columns in list(indexes.items()):
            if (
                len(columns) == 1
                and columns[0][0] == "phone"
                and columns[0][1] == 0
            ):
                cursor.execute(
                    f"ALTER TABLE patients DROP INDEX `{index_name}`"
                )
                del indexes[index_name]

        for column_name in ("patient_id", "email"):
            if not _has_single_column_unique_index(indexes, column_name):
                index_name = _index_name(indexes, "uq_patients_" + column_name)
                cursor.execute(
                    f"ALTER TABLE patients ADD UNIQUE INDEX `{index_name}` (`{column_name}`)"
                )
                indexes[index_name] = [(column_name, 0)]

        has_non_unique_phone_index = any(
            len(columns) == 1
            and columns[0][0] == "phone"
            and columns[0][1] == 1
            for columns in indexes.values()
        )
        if not has_non_unique_phone_index:
            index_name = _index_name(indexes, "ix_patients_phone")
            cursor.execute(
                f"ALTER TABLE patients ADD INDEX `{index_name}` (`phone`)"
            )
            indexes[index_name] = [("phone", 1)]

        counter_columns = _columns(cursor, "patient_id_settings")
        if (
            counter_columns["id_prefix"]["CHARACTER_MAXIMUM_LENGTH"] is None
            or counter_columns["id_prefix"]["CHARACTER_MAXIMUM_LENGTH"] < 5
        ):
            cursor.execute(
                "ALTER TABLE patient_id_settings MODIFY COLUMN id_prefix VARCHAR(16) NOT NULL"
            )
        next_number_column = counter_columns["next_number"]
        if (
            next_number_column["NUMERIC_PRECISION"] is not None
            and next_number_column["NUMERIC_PRECISION"] < 5
        ):
            cursor.execute(
                "ALTER TABLE patient_id_settings MODIFY COLUMN next_number INT NOT NULL"
            )

        connection.start_transaction()
        cursor.execute(
            """
            SELECT setting_id, id_prefix, starting_number, next_number,
                   number_of_digits
            FROM patient_id_settings
            WHERE setting_id = %s
            FOR UPDATE
            """,
            (1,),
        )
        settings = cursor.fetchone()
        cursor.execute(
            """
            SELECT MAX(CAST(SUBSTRING(patient_id, 2) AS UNSIGNED)) AS max_number
            FROM patients
            WHERE patient_id REGEXP %s
            """,
            (PATIENT_ID_PATTERN,),
        )
        maximum_assigned = cursor.fetchone()["max_number"] or 0

        configured_next_number = (
            int(settings["next_number"])
            if settings is not None and settings["next_number"] is not None
            else 1
        )
        configured_starting_number = (
            int(settings["starting_number"]) if settings is not None else 1
        )
        next_number = max(
            configured_starting_number,
            configured_next_number,
            maximum_assigned + 1,
            1,
        )

        if settings is None:
            cursor.execute(
                """
                INSERT INTO patient_id_settings (
                    setting_id, id_prefix, starting_number, next_number,
                    number_of_digits
                )
                VALUES (%s, %s, %s, %s, %s)
                """,
                (1, "P", 1, next_number, 3),
            )
        else:
            cursor.execute(
                """
                UPDATE patient_id_settings
                SET id_prefix = %s, starting_number = %s, next_number = %s,
                    number_of_digits = %s
                WHERE setting_id = %s
                """,
                ("P", configured_starting_number, next_number, 3, 1),
            )
            if cursor.rowcount != 1:
                raise RuntimeError("The patient ID counter could not be updated.")

        connection.commit()
        print(
            "Patient identity migration complete. "
            "New IDs will use P followed by three digits."
        )
    except Exception:
        connection.rollback()
        raise
    finally:
        if cursor is not None:
            cursor.close()
        connection.close()


if __name__ == "__main__":
    migrate()
