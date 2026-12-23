import getpass
import os

import mysql.connector
from werkzeug.security import check_password_hash, generate_password_hash


mysql_user = os.getenv("MYSQL_USER")
mysql_password = os.getenv("MYSQL_PASSWORD")
if mysql_user is None or mysql_password is None:
    raise RuntimeError("Set MYSQL_USER and MYSQL_PASSWORD before running this.")

connection = mysql.connector.connect(
    host="localhost",
    port=3306,
    database="anukrama",
    user=mysql_user,
    password=mysql_password,
    connection_timeout=5,
    autocommit=False,
)

try:
    cursor = connection.cursor(dictionary=True)
    try:
        mapping_sql = """
        SELECT p.patient_id AS profile_id, p.user_id, u.role_name,
               p.phone AS initial_phone
        FROM patients AS p
        JOIN users AS u ON u.user_id = p.user_id
        WHERE p.patient_id = %s

        UNION ALL

        SELECT d.doctor_id, d.user_id, u.role_name, NULL
        FROM doctors AS d
        JOIN users AS u ON u.user_id = d.user_id
        WHERE d.doctor_id = %s

        UNION ALL

        SELECT r.employee_id, r.user_id, u.role_name, NULL
        FROM receptionist AS r
        JOIN users AS u ON u.user_id = r.user_id
        WHERE r.employee_id = %s

        UNION ALL

        SELECT a.admin_id, a.user_id, u.role_name, NULL
        FROM admins AS a
        JOIN users AS u ON u.user_id = a.user_id
        WHERE a.admin_id = %s
        """

        cursor.execute(
            mapping_sql,
            ("P001", "DOC001", "REC001", "ADM001"),
        )
        rows = cursor.fetchall()

        expected = {
            "P001": (1, "patient"),
            "DOC001": (2, "doctor"),
            "REC001": (3, "receptionist"),
            "ADM001": (4, "admin"),
        }

        if len(rows) != 4:
            raise RuntimeError("Expected exactly four matching profile/account rows.")

        seen_profiles = set()
        for row in rows:
            profile_id = row["profile_id"]
            actual = (
                row["user_id"],
                (row["role_name"] or "").strip().casefold(),
            )
            if expected.get(profile_id) != actual:
                raise RuntimeError(
                    f"Mapping check failed for profile ID {profile_id!r}."
                )
            seen_profiles.add(profile_id)

        if seen_profiles != set(expected):
            raise RuntimeError("One or more expected profile IDs were not found.")

        cursor.execute(
            """
            SELECT user_id, password_hash
            FROM users
            WHERE user_id IN (%s, %s, %s, %s)
            """,
            (1, 2, 3, 4),
        )
        existing_accounts = {
            row["user_id"]: row for row in cursor.fetchall()
        }

        if set(existing_accounts) != {1, 2, 3, 4}:
            raise RuntimeError("Could not find all four expected user accounts.")

        if any(
            row["password_hash"] not in (None, "")
            for row in existing_accounts.values()
        ):
            raise RuntimeError(
                "At least one account already has a hash; no hashes were changed."
            )

        patient = next(row for row in rows if row["profile_id"] == "P001")
        patient_phone = patient["initial_phone"]
        if patient_phone is None or not patient_phone.strip():
            raise RuntimeError(
                "P001 has no registered phone to use as its initial password."
            )

        passwords_by_user_id = {1: patient_phone}

        # PLACEHOLDERS: enter each predefined demonstration password at its prompt.
        for user_id, role_label in (
            (2, "Doctor"),
            (3, "Receptionist"),
            (4, "Admin"),
        ):
            password = getpass.getpass(
                f"{role_label} predefined demonstration password: "
            )
            confirmation = getpass.getpass(
                f"Confirm {role_label} password: "
            )
            if not password or password != confirmation:
                raise RuntimeError(
                    f"{role_label} password was empty or the confirmation did not match."
                )
            passwords_by_user_id[user_id] = password

        hashes_by_user_id = {
            user_id: generate_password_hash(password)
            for user_id, password in passwords_by_user_id.items()
        }

        roles_by_user_id = {
            1: "patient",
            2: "doctor",
            3: "receptionist",
            4: "admin",
        }

        # Finish the read-only checks before beginning the write transaction.
        connection.commit()
        connection.start_transaction()

        for user_id, role in roles_by_user_id.items():
            cursor.execute(
                """
                UPDATE users
                SET password_hash = %s
                WHERE user_id = %s
                  AND LOWER(TRIM(role_name)) = %s
                  AND (password_hash IS NULL OR password_hash = '')
                """,
                (hashes_by_user_id[user_id], user_id, role),
            )
            if cursor.rowcount != 1:
                raise RuntimeError(
                    f"Expected to update exactly one {role} account "
                    f"(user_id={user_id})."
                )

        cursor.execute(
            """
            SELECT user_id, role_name, password_hash
            FROM users
            WHERE user_id IN (%s, %s, %s, %s)
            """,
            (1, 2, 3, 4),
        )
        stored_accounts = {
            row["user_id"]: row for row in cursor.fetchall()
        }

        if set(stored_accounts) != {1, 2, 3, 4}:
            raise RuntimeError("Could not verify all four account hashes.")

        for user_id, password in passwords_by_user_id.items():
            row = stored_accounts[user_id]
            if (row["role_name"] or "").strip().casefold() != roles_by_user_id[user_id]:
                raise RuntimeError(
                    f"Role verification failed for user_id={user_id}."
                )

            stored_hash = row["password_hash"]
            if not isinstance(stored_hash, str) or not stored_hash.strip():
                raise RuntimeError(
                    f"A password hash is missing for user_id={user_id}."
                )

            if not check_password_hash(stored_hash, password):
                raise RuntimeError(
                    f"Hash verification failed for user_id={user_id}."
                )

        connection.commit()
        print("All four hashes were stored and verified.")

    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
finally:
    connection.close()