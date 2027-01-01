"""Create persistence for receptionist bookings without altering existing tables.

Run from the repository root after configuring MYSQL_USER and MYSQL_PASSWORD:
    python migrations\\add_receptionist_appointments.py

The optional --down command removes only this migration's empty appointments
table. Bookings must be retained before a rollback can proceed.
"""

import re
import sys
from pathlib import Path

ROOT_DIRECTORY = str(Path(__file__).resolve().parent.parent)
if ROOT_DIRECTORY not in sys.path:
    sys.path.insert(0, ROOT_DIRECTORY)

from db import get_db_connection


TABLE_COMMENT = "ANUKRAMA receptionist appointment bookings"
TRIGGER_NAME = "trg_anukrama_tokens_sync_appointment_status"
REQUIRED_COLUMNS = {
    "appointment_id",
    "patient_id",
    "department_id",
    "doctor_id",
    "appointment_date",
    "status",
    "created_at",
    "token_id",
    "active_patient_id",
}


def _tables(cursor):
    cursor.execute(
        """
        SELECT TABLE_NAME, ENGINE, TABLE_COMMENT
        FROM information_schema.TABLES
        WHERE TABLE_SCHEMA = DATABASE()
        """
    )
    return {row["TABLE_NAME"]: row for row in cursor.fetchall()}


def _database_charset(cursor):
    cursor.execute(
        """
        SELECT DEFAULT_CHARACTER_SET_NAME, DEFAULT_COLLATION_NAME
        FROM information_schema.SCHEMATA
        WHERE SCHEMA_NAME = DATABASE()
        """
    )
    row = cursor.fetchone()
    if row is None:
        raise RuntimeError("The current database could not be identified.")
    charset = row["DEFAULT_CHARACTER_SET_NAME"]
    collation = row["DEFAULT_COLLATION_NAME"]
    if not re.fullmatch(r"[A-Za-z0-9_]+", charset or "") or not re.fullmatch(
        r"[A-Za-z0-9_]+", collation or ""
    ):
        raise RuntimeError("The current database has an unsupported character set.")
    return charset, collation


def _columns(cursor, table_name):
    cursor.execute(
        """
        SELECT COLUMN_NAME, COLUMN_TYPE, CHARACTER_SET_NAME, COLLATION_NAME
               , EXTRA, GENERATION_EXPRESSION
        FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s
        """,
        (table_name,),
    )
    return {row["COLUMN_NAME"]: row for row in cursor.fetchall()}


def _trigger_exists(cursor):
    cursor.execute(
        """
        SELECT EVENT_OBJECT_TABLE
               , ACTION_TIMING, EVENT_MANIPULATION, ACTION_STATEMENT
        FROM information_schema.TRIGGERS
        WHERE TRIGGER_SCHEMA = DATABASE() AND TRIGGER_NAME = %s
        """,
        (TRIGGER_NAME,),
    )
    row = cursor.fetchone()
    if row is not None and row["EVENT_OBJECT_TABLE"] != "tokens":
        raise RuntimeError(
            f"Trigger name {TRIGGER_NAME} is already used by another table."
        )
    if row is not None and (
        row["ACTION_TIMING"] != "AFTER"
        or row["EVENT_MANIPULATION"] != "UPDATE"
        or "update appointments" not in row["ACTION_STATEMENT"].lower()
        or "new.status" not in row["ACTION_STATEMENT"].lower()
        or "new.token_id" not in row["ACTION_STATEMENT"].lower()
    ):
        raise RuntimeError(
            f"Trigger {TRIGGER_NAME} exists but does not synchronize token status."
        )
    return row is not None


def _validate_parent_schema(cursor, tables):
    required_tables = ("patients", "departments", "doctors", "tokens")
    missing = [name for name in required_tables if name not in tables]
    if missing:
        raise RuntimeError(
            "Required booking tables are missing: " + ", ".join(missing)
        )
    nontransactional = [
        name for name in required_tables if tables[name]["ENGINE"] != "InnoDB"
    ]
    if nontransactional:
        raise RuntimeError(
            "Booking tables must use InnoDB: " + ", ".join(nontransactional)
        )

    expected = {
        "patients": {"patient_id": "varchar(10)"},
        "departments": {"department_id": "int"},
        "doctors": {"doctor_id": "varchar(10)"},
        "tokens": {"token_id": "int"},
    }
    for table_name, expected_columns in expected.items():
        columns = _columns(cursor, table_name)
        for column_name, expected_type in expected_columns.items():
            column = columns.get(column_name)
            actual_type = column["COLUMN_TYPE"].lower() if column else ""
            if actual_type.startswith("int(") and actual_type.endswith(")"):
                actual_type = "int"
            if column is None or actual_type != expected_type:
                raise RuntimeError(
                    f"{table_name}.{column_name} must have type {expected_type}; "
                    "no schema changes were made."
                )
        if table_name in ("patients", "doctors"):
            for column_name in expected_columns:
                column = columns[column_name]
                if not column["CHARACTER_SET_NAME"] or not column["COLLATION_NAME"]:
                    raise RuntimeError(
                        f"{table_name}.{column_name} must use a character collation."
                    )


def _verify_existing_appointments(cursor, table):
    columns = _columns(cursor, "appointments")
    missing = REQUIRED_COLUMNS - set(columns)
    if missing:
        raise RuntimeError(
            "An appointments table already exists but is not compatible; "
            "it was left unchanged. Missing columns: " + ", ".join(sorted(missing))
        )
    if table["ENGINE"] != "InnoDB":
        raise RuntimeError("The existing appointments table must use InnoDB.")
    active_column = columns["active_patient_id"]
    if "generated" not in active_column["EXTRA"].lower():
        raise RuntimeError(
            "The existing appointments table has no generated active booking key."
        )
    cursor.execute(
        """
        SELECT INDEX_NAME, COLUMN_NAME, SEQ_IN_INDEX, NON_UNIQUE
        FROM information_schema.STATISTICS
        WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'appointments'
        ORDER BY INDEX_NAME, SEQ_IN_INDEX
        """
    )
    indexes = {}
    for row in cursor.fetchall():
        indexes.setdefault(row["INDEX_NAME"], []).append(
            (row["COLUMN_NAME"], row["NON_UNIQUE"])
        )
    expected_unique_indexes = (
        ("token_id",),
        ("active_patient_id", "doctor_id", "appointment_date"),
    )
    for expected_columns in expected_unique_indexes:
        if not any(
            tuple(column for column, _ in indexed_columns) == expected_columns
            and all(not non_unique for _, non_unique in indexed_columns)
            for indexed_columns in indexes.values()
        ):
            raise RuntimeError(
                "The existing appointments table is missing a required unique index."
            )
    if not _trigger_exists(cursor):
        raise RuntimeError(
            "An appointments table already exists without the required token-status "
            "synchronization trigger; it was left unchanged."
        )


def migrate():
    connection = get_db_connection()
    cursor = None
    created_table = False
    try:
        cursor = connection.cursor(dictionary=True)
        tables = _tables(cursor)
        _validate_parent_schema(cursor, tables)
        if "appointments" in tables:
            _verify_existing_appointments(cursor, tables["appointments"])
            print("Compatible appointments table already exists; no changes made.")
            return

        cursor.execute(
            """
            SELECT TABLE_NAME
            FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = DATABASE()
              AND COLUMN_NAME IN (
                  'patient_id', 'doctor_id', 'appointment_date', 'token_id'
              )
            GROUP BY TABLE_NAME
            HAVING COUNT(DISTINCT COLUMN_NAME) = 4
            """
        )
        equivalent_tables = [row["TABLE_NAME"] for row in cursor.fetchall()]
        if equivalent_tables:
            raise RuntimeError(
                "An existing table may already store appointments: "
                + ", ".join(equivalent_tables)
                + ". Review it before creating another table."
            )
        if _trigger_exists(cursor):
            raise RuntimeError(
                f"Trigger name {TRIGGER_NAME} is already in use; no schema changes were made."
            )

        patient = _columns(cursor, "patients")["patient_id"]
        doctor = _columns(cursor, "doctors")["doctor_id"]
        database_charset, database_collation = _database_charset(cursor)
        for metadata in (patient, doctor):
            if not re.fullmatch(r"[A-Za-z0-9_]+", metadata["CHARACTER_SET_NAME"] or ""):
                raise RuntimeError("Unsupported character set in booking foreign keys.")
            if not re.fullmatch(r"[A-Za-z0-9_]+", metadata["COLLATION_NAME"] or ""):
                raise RuntimeError("Unsupported collation in booking foreign keys.")

        cursor.execute(
            f"""
            CREATE TABLE appointments (
                appointment_id INT NOT NULL AUTO_INCREMENT,
                patient_id VARCHAR(10) CHARACTER SET {patient['CHARACTER_SET_NAME']}
                    COLLATE {patient['COLLATION_NAME']} NOT NULL,
                department_id INT NOT NULL,
                doctor_id VARCHAR(10) CHARACTER SET {doctor['CHARACTER_SET_NAME']}
                    COLLATE {doctor['COLLATION_NAME']} NOT NULL,
                appointment_date DATE NOT NULL,
                status ENUM(
                    'waiting', 'called', 'in_consultation',
                    'completed', 'skipped', 'cancelled'
                ) NOT NULL DEFAULT 'waiting',
                created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                token_id INT NOT NULL,
                active_patient_id VARCHAR(10)
                    CHARACTER SET {patient['CHARACTER_SET_NAME']}
                    COLLATE {patient['COLLATION_NAME']}
                    GENERATED ALWAYS AS (
                        CASE
                            WHEN status IN ('waiting', 'called', 'in_consultation')
                            THEN patient_id
                            ELSE NULL
                        END
                    ) STORED,
                PRIMARY KEY (appointment_id),
                UNIQUE KEY uq_appointments_token (token_id),
                UNIQUE KEY uq_active_patient_doctor_date (
                    active_patient_id, doctor_id, appointment_date
                ),
                KEY ix_appointments_date_doctor (appointment_date, doctor_id, status),
                CONSTRAINT fk_appointments_patient
                    FOREIGN KEY (patient_id) REFERENCES patients (patient_id),
                CONSTRAINT fk_appointments_department
                    FOREIGN KEY (department_id) REFERENCES departments (department_id),
                CONSTRAINT fk_appointments_doctor
                    FOREIGN KEY (doctor_id) REFERENCES doctors (doctor_id),
                CONSTRAINT fk_appointments_token
                    FOREIGN KEY (token_id) REFERENCES tokens (token_id)
                    ON DELETE CASCADE
            ) ENGINE=InnoDB DEFAULT CHARSET={database_charset}
              COLLATE={database_collation}
              COMMENT='{TABLE_COMMENT}'
            """
        )
        created_table = True
        cursor.execute(
            f"""
            CREATE TRIGGER {TRIGGER_NAME}
            AFTER UPDATE ON tokens
            FOR EACH ROW
            UPDATE appointments
            SET status = NEW.status
            WHERE token_id = NEW.token_id
            """
        )
        connection.commit()
        print("Appointment booking table and token-status trigger created.")
    except Exception:
        connection.rollback()
        if created_table and cursor is not None:
            cursor.execute(f"DROP TRIGGER IF EXISTS {TRIGGER_NAME}")
            cursor.execute("DROP TABLE IF EXISTS appointments")
        raise
    finally:
        if cursor is not None:
            cursor.close()
        connection.close()


def rollback():
    connection = get_db_connection()
    cursor = None
    try:
        cursor = connection.cursor(dictionary=True)
        tables = _tables(cursor)
        table = tables.get("appointments")
        if table is None:
            print("Appointments table does not exist; no changes made.")
            return
        if table["TABLE_COMMENT"] != TABLE_COMMENT:
            raise RuntimeError(
                "Refusing to remove an appointments table not created by this migration."
            )
        cursor.execute("SELECT COUNT(*) AS row_count FROM appointments")
        if cursor.fetchone()["row_count"]:
            raise RuntimeError(
                "Appointments contain data; export/remove it explicitly before rollback."
            )
        if _trigger_exists(cursor):
            cursor.execute(f"DROP TRIGGER {TRIGGER_NAME}")
        cursor.execute("DROP TABLE appointments")
        connection.commit()
        print("Empty appointment table and its status trigger removed.")
    except Exception:
        connection.rollback()
        raise
    finally:
        if cursor is not None:
            cursor.close()
        connection.close()


if __name__ == "__main__":
    if sys.argv[1:] == ["--down"]:
        rollback()
    elif not sys.argv[1:]:
        migrate()
    else:
        raise SystemExit("Usage: python migrations\\add_receptionist_appointments.py [--down]")
