import hmac
import os
import re
import secrets
from datetime import date, datetime, timedelta
from functools import wraps

import mysql.connector
from flask import (
    Flask,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from db import get_db_connection, test_database_connection


app = Flask(__name__)

secret_key = os.getenv("FLASK_SECRET_KEY")
if not secret_key:
    raise RuntimeError("Set the FLASK_SECRET_KEY environment variable.")

app.config.update(
    SECRET_KEY=secret_key,
    PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.getenv("SESSION_COOKIE_SECURE", "").lower()
    in {"1", "true", "yes"},
)

PHONE_PATTERN = re.compile(r"^[6-9][0-9]{9}$")
PINCODE_PATTERN = re.compile(r"^[1-9][0-9]{5}$")
INVALID_PHONE_MESSAGE = "Please enter a valid 10-digit Indian mobile number."
INVALID_PINCODE_MESSAGE = "Please enter a valid 6-digit Indian PIN code."
PATIENT_ID_PREFIX = "P"
PATIENT_ID_DIGITS = 3
PATIENT_ROLES = {
    1: "patient",
    2: "doctor",
    3: "receptionist",
    4: "admin",
}


class PatientIdGenerationError(Exception):
    """Raised when a unique sequential Patient ID cannot be reserved."""


def _age_for_date_of_birth(date_of_birth):
    today = date.today()
    return today.year - date_of_birth.year - (
        (today.month, today.day) < (date_of_birth.month, date_of_birth.day)
    )


def _csrf_is_valid():
    expected = session.get("_csrf_token", "")
    submitted = request.form.get("_csrf_token", "")
    return bool(expected) and hmac.compare_digest(expected, submitted)


@app.context_processor
def inject_csrf_token():
    def csrf_token():
        token = session.get("_csrf_token")
        if token is None:
            token = secrets.token_urlsafe(32)
            session["_csrf_token"] = token
        return token

    return {
        "csrf_token": csrf_token,
        "age_for_patient": _age_for_date_of_birth,
    }


def _password_matches(stored_hash, password):
    if not isinstance(stored_hash, str) or not stored_hash:
        return False

    try:
        return check_password_hash(stored_hash, password)
    except (TypeError, ValueError):
        app.logger.exception("An account has an invalid password hash.")
        return False


def _role_required(role_name):
    def decorator(view_function):
        @wraps(view_function)
        def wrapped_view(*args, **kwargs):
            if session.get("role") != role_name:
                flash("Please sign in with the correct account to continue.", "error")
                login_endpoint = {
                    "Patient": "patient_login",
                    "Doctor": "doctor_login",
                    "Admin": "admin_login",
                    "Receptionist": "receptionist_login",
                }.get(role_name, "home")
                return redirect(url_for(login_endpoint))
            return view_function(*args, **kwargs)

        return wrapped_view

    return decorator


def _render_registration(form_data=None, age=None, status_code=200):
    return (
        render_template(
            "Patient/register.html",
            form_data=form_data or {},
            age=age,
            today=date.today().isoformat(),
        ),
        status_code,
    )


def _lock_patient_id_settings(cursor):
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
    if settings is None:
        raise PatientIdGenerationError(
            "The patient ID settings are not configured."
        )
    return settings


def _next_patient_id(cursor, settings):
    try:
        starting_number = int(settings["starting_number"])
        configured_next_number = int(settings["next_number"])
        configured_number_of_digits = int(settings["number_of_digits"])
    except (KeyError, TypeError, ValueError) as error:
        raise PatientIdGenerationError(
            "The patient ID settings are invalid."
        ) from error

    cursor.execute(
        """
        SELECT MAX(CAST(SUBSTRING(patient_id, 2) AS UNSIGNED)) AS max_number
        FROM patients
        WHERE patient_id REGEXP %s
        """,
        (r"^P[0-9]+$",),
    )
    maximum_assigned = cursor.fetchone()["max_number"] or 0
    next_number = max(
        starting_number,
        configured_next_number,
        int(maximum_assigned) + 1,
    )
    if next_number < 1 or next_number > 999:
        raise PatientIdGenerationError(
            "The next patient ID is outside the supported three-digit range."
        )

    if (
        settings["id_prefix"] != PATIENT_ID_PREFIX
        or configured_number_of_digits != PATIENT_ID_DIGITS
    ):
        app.logger.warning(
            "Correcting patient ID settings to the required P plus three-digit format."
        )

    patient_id = f"{PATIENT_ID_PREFIX}{next_number:0{PATIENT_ID_DIGITS}d}"
    cursor.execute(
        """
        UPDATE patient_id_settings
        SET id_prefix = %s, next_number = %s, number_of_digits = %s
        WHERE setting_id = %s
        """,
        (
            PATIENT_ID_PREFIX,
            next_number + 1,
            PATIENT_ID_DIGITS,
            settings["setting_id"],
        ),
    )
    if cursor.rowcount != 1:
        raise PatientIdGenerationError(
            "The patient ID settings could not be updated."
        )
    return patient_id


@app.route("/")
def home():
    return render_template("index.html")


@app.route("/db-test")
@app.route("/test-db")
def database_test():
    try:
        test_database_connection()

    except RuntimeError as error:
        app.logger.warning(
            "Database connection test not configured: %s", error
        )
        return jsonify(status="error", message=str(error)), 503

    except mysql.connector.Error as error:
        app.logger.exception("Actual MySQL connection error: %s", error)
        return (
            jsonify(
                status="error",
                message=f"MySQL connection failed: {error}"
            ),
            503,
        )

    return jsonify(
        status="ok",
        message="Connected to the anukrama database."
    )


@app.route("/patient/register", methods=["GET", "POST"])
def patient_register():
    if request.method == "GET":
        return _render_registration()

    if not _csrf_is_valid():
        flash("This form expired. Please try again.", "error")
        return _render_registration(request.form, status_code=400)

    form_data = {
        "full_name": request.form.get("full_name", "").strip(),
        "date_of_birth": request.form.get("date_of_birth", "").strip(),
        "gender": request.form.get("gender", "").strip(),
        "phone": request.form.get("phone", ""),
        "address": request.form.get("address", "").strip(),
        "district": request.form.get("district", "").strip(),
        "pincode": request.form.get("pincode", ""),
        "guardian_name": request.form.get("guardian_name", "").strip(),
        "guardian_phone": request.form.get("guardian_phone", ""),
    }

    errors = []
    if not form_data["full_name"] or len(form_data["full_name"]) > 100:
        errors.append("Enter a full name of no more than 100 characters.")

    try:
        date_of_birth = date.fromisoformat(form_data["date_of_birth"])
        if date_of_birth >= date.today():
            errors.append("Date of birth must be earlier than today.")
    except ValueError:
        date_of_birth = None
        errors.append("Enter a valid date of birth.")

    if form_data["gender"] and form_data["gender"] not in {"Male", "Female", "Other"}:
        errors.append("Select a valid gender.")

    if not PHONE_PATTERN.fullmatch(form_data["phone"]):
        errors.append(INVALID_PHONE_MESSAGE)

    if not form_data["address"] or len(form_data["address"]) > 150:
        errors.append("Enter a complete address of no more than 150 characters.")

    if not form_data["district"] or len(form_data["district"]) > 100:
        errors.append("Enter a district of no more than 100 characters.")

    if not PINCODE_PATTERN.fullmatch(form_data["pincode"]):
        errors.append(INVALID_PINCODE_MESSAGE)

    if not form_data["guardian_name"] or len(form_data["guardian_name"]) > 100:
        errors.append("Enter a guardian name of no more than 100 characters.")

    if not PHONE_PATTERN.fullmatch(form_data["guardian_phone"]):
        if INVALID_PHONE_MESSAGE not in errors:
            errors.append(INVALID_PHONE_MESSAGE)

    if errors:
        for error in errors:
            flash(error, "error")
        age = _age_for_date_of_birth(date_of_birth) if date_of_birth else None
        return _render_registration(form_data, age)

    password_hash = generate_password_hash(form_data["phone"])
    age = _age_for_date_of_birth(date_of_birth)
    connection = None
    cursor = None

    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)
        connection.start_transaction()
        patient_id_settings = _lock_patient_id_settings(cursor)
        cursor.execute(
            """
            SELECT patient_id
            FROM patients
            WHERE BINARY TRIM(full_name) = BINARY %s
              AND date_of_birth = %s
              AND BINARY COALESCE(NULLIF(TRIM(gender), ''), '') = BINARY %s
              AND BINARY phone = BINARY %s
              AND BINARY TRIM(address) = BINARY %s
              AND BINARY TRIM(district) = BINARY %s
              AND BINARY pincode = BINARY %s
              AND BINARY TRIM(guardian_name) = BINARY %s
              AND BINARY guardian_phone = BINARY %s
            LIMIT 1
            """,
            (
                form_data["full_name"],
                date_of_birth,
                form_data["gender"],
                form_data["phone"],
                form_data["address"],
                form_data["district"],
                form_data["pincode"],
                form_data["guardian_name"],
                form_data["guardian_phone"],
            ),
        )
        existing_patient = cursor.fetchone()
        if existing_patient is not None:
            connection.rollback()
            flash(
                existing_patient["patient_id"],
                "registration_duplicate",
            )
            return _render_registration(form_data, age)

        patient_id = _next_patient_id(cursor, patient_id_settings)

        cursor.execute(
            """
            INSERT INTO users (role_name, created_at, password_hash)
            VALUES (%s, %s, %s)
            """,
            ("Patient", datetime.now(), password_hash),
        )
        user_id = cursor.lastrowid

        cursor.execute(
            """
            INSERT INTO patients (
                patient_id, user_id, full_name, date_of_birth,
                gender, phone, address, district, pincode,
                guardian_name, guardian_phone
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                patient_id,
                user_id,
                form_data["full_name"],
                date_of_birth,
                form_data["gender"] or None,
                form_data["phone"],
                form_data["address"],
                form_data["district"],
                form_data["pincode"],
                form_data["guardian_name"],
                form_data["guardian_phone"],
            ),
        )

        connection.commit()
        flash(patient_id, "registration_success")
        return redirect(url_for("patient_register"))

    except PatientIdGenerationError as error:
        if connection is not None:
            connection.rollback()
        app.logger.warning("Patient ID generation failed: %s", error)
        flash("A Patient ID could not be reserved. Please try again.", "error")
        return _render_registration(form_data, age)
    except mysql.connector.IntegrityError:
        if connection is not None:
            connection.rollback()
        app.logger.warning(
            "Patient registration was rejected by a database uniqueness constraint."
        )
        flash(
            "Registration could not be completed because a record conflicts with existing data. "
            "Please verify your details or try again later.",
            "error",
        )
        return _render_registration(form_data, age, status_code=409)
    except RuntimeError as error:
        if connection is not None:
            connection.rollback()
        app.logger.warning("Patient registration database is not configured: %s", error)
        flash("Registration is temporarily unavailable. Please try again later.", "error")
        return _render_registration(form_data, age, status_code=503)
    except mysql.connector.Error:
        if connection is not None:
            connection.rollback()
        if connection is None:
            app.logger.exception("Patient registration database connection failed.")
            flash(
                "Registration is temporarily unavailable. Please try again later.",
                "error",
            )
        else:
            app.logger.exception("Patient registration failed.")
            flash("Registration could not be completed. Please try again.", "error")
        return _render_registration(form_data, age, status_code=503)
    except Exception:
        if connection is not None:
            connection.rollback()
        app.logger.exception("Unexpected patient registration failure.")
        flash("Registration could not be completed. Please try again.", "error")
        return _render_registration(form_data, age, status_code=503)
    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()


@app.route("/patient/login", methods=["GET", "POST"])
def patient_login():
    if request.method == "POST":
        if not _csrf_is_valid():
            flash("This form expired. Please try again.", "error")
            return render_template("Patient/login.html"), 400

        patient_id = request.form.get("identifier", "").strip().upper()
        password = request.form.get("password", "")

        if not patient_id or not password:
            flash("Enter your Patient ID and phone number.", "error")
            return render_template("Patient/login.html")

        connection = None
        cursor = None
        try:
            connection = get_db_connection()
            cursor = connection.cursor(dictionary=True)
            cursor.execute(
                """
                SELECT p.patient_id, p.full_name, p.phone, p.date_of_birth,
                       p.gender, p.guardian_name, p.guardian_phone,
                       u.user_id, u.role_name, u.password_hash
                FROM patients AS p
                JOIN users AS u ON u.user_id = p.user_id
                WHERE p.patient_id = %s
                  AND LOWER(TRIM(u.role_name)) = 'patient'
                """,
                (patient_id,),
            )
            user = cursor.fetchone()

            if user and _password_matches(user["password_hash"], password):
                session.clear()
                session.permanent = True
                session["user_id"] = user["user_id"]
                session["profile_id"] = user["patient_id"]
                session["patient_name"] = user["full_name"]
                session["patient_phone"] = user["phone"]
                session["patient_email"] = ""
                session["patient_date_of_birth"] = (
                    user["date_of_birth"].isoformat()
                    if user["date_of_birth"] is not None
                    else ""
                )
                session["patient_gender"] = user["gender"]
                session["patient_guardian_name"] = user["guardian_name"]
                session["patient_guardian_phone"] = user["guardian_phone"]
                session["role"] = "Patient"
                return redirect(url_for("patient_dashboard"))

            flash(
                "Patient ID or phone number is incorrect. Please check your details and try again.",
                "error",
            )
        except RuntimeError as error:
            app.logger.warning("Patient login database is not configured: %s", error)
            flash("Login is temporarily unavailable. Please try again later.", "error")
        except mysql.connector.Error:
            app.logger.exception("Patient login query failed.")
            flash("Login is temporarily unavailable. Please try again later.", "error")
        finally:
            if cursor is not None:
                cursor.close()
            if connection is not None:
                connection.close()

    return render_template("Patient/login.html")


@app.route("/patient/dashboard")
@_role_required("Patient")
def patient_dashboard():
    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT guardian_name, guardian_phone
            FROM patients
            WHERE patient_id = %s AND user_id = %s
            LIMIT 1
            """,
            (session.get("profile_id"), session.get("user_id")),
        )
        patient_profile = cursor.fetchone()
        if patient_profile is None:
            app.logger.warning("Patient profile was not found for the authenticated account.")
            return "Patient profile information could not be found.", 404

        return render_template(
            "Patient/dashboard.html",
            profile_id=session.get("profile_id"),
            patient_name=session.get("patient_name"),
            patient_phone=session.get("patient_phone"),
            patient_email=session.get("patient_email"),
            patient_date_of_birth=session.get("patient_date_of_birth"),
            patient_gender=session.get("patient_gender"),
            patient_guardian_name=patient_profile["guardian_name"],
            patient_guardian_phone=patient_profile["guardian_phone"],
        )
    except RuntimeError as error:
        app.logger.warning("Patient dashboard database is not configured: %s", error)
        return "Patient profile information is temporarily unavailable.", 503
    except mysql.connector.Error:
        app.logger.exception("Patient dashboard profile query failed.")
        return "Patient profile information is temporarily unavailable.", 503
    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()


@app.route("/patient/api/live-queue")
def patient_live_queue():
    if session.get("role") != "Patient":
        return jsonify(status="error", message="Authentication is required."), 401

    patient_id = session.get("profile_id")
    user_id = session.get("user_id")
    if not patient_id or user_id is None:
        return jsonify(status="error", message="Patient account information is unavailable."), 401

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT patient_id
            FROM patients
            WHERE patient_id = %s AND user_id = %s
            LIMIT 1
            """,
            (patient_id, user_id),
        )
        if cursor.fetchone() is None:
            app.logger.warning("Live queue requested for an invalid patient session.")
            return jsonify(status="error", message="Patient account information is unavailable."), 404

        cursor.execute(
            """
            SELECT token_prefix
            FROM queue_settings
            WHERE setting_id = %s
            LIMIT 1
            """,
            (1,),
        )
        queue_settings = cursor.fetchone()
        if queue_settings is None:
            app.logger.error("Live queue settings are not configured.")
            return jsonify(status="error", message="Queue information is temporarily unavailable."), 503

        token_prefix = queue_settings["token_prefix"]
        if not isinstance(token_prefix, str) or not token_prefix.strip():
            app.logger.error("Live queue token prefix is not configured.")
            return jsonify(status="error", message="Queue information is temporarily unavailable."), 503
        token_prefix = token_prefix.strip()

        if _table_exists(cursor, "appointments"):
            cursor.execute(
                """
                SELECT t.token_id, t.patient_id, t.doctor_id, t.status,
                       d.department_name,
                       CASE WHEN t.patient_id = %s THEN p.full_name ELSE NULL END
                           AS patient_name
                FROM tokens AS t
                INNER JOIN patients AS p ON p.patient_id = t.patient_id
                INNER JOIN departments AS d ON d.department_id = t.department_id
                LEFT JOIN appointments AS a ON a.token_id = t.token_id
                WHERE COALESCE(a.appointment_date, DATE(t.created_at)) = CURDATE()
                  AND t.status <> 'cancelled'
                ORDER BY t.token_id
                """,
                (patient_id,),
            )
        else:
            cursor.execute(
                """
                SELECT t.token_id, t.patient_id, t.doctor_id, t.status,
                       d.department_name,
                       CASE WHEN t.patient_id = %s THEN p.full_name ELSE NULL END
                           AS patient_name
                FROM tokens AS t
                INNER JOIN patients AS p ON p.patient_id = t.patient_id
                INNER JOIN departments AS d ON d.department_id = t.department_id
                WHERE t.created_at >= CURDATE()
                  AND t.created_at < CURDATE() + INTERVAL 1 DAY
                  AND t.status <> 'cancelled'
                ORDER BY t.token_id
                """,
                (patient_id,),
            )
        token_rows = cursor.fetchall()

        def display_token(token_id):
            return token_prefix + str(token_id).zfill(3)

        status_labels = {
            "waiting": "Waiting",
            "called": "Called",
            "in_consultation": "Serving",
            "completed": "Completed",
            "skipped": "Skipped",
        }
        records = []
        for row in token_rows:
            status = row["status"]
            if status not in status_labels:
                app.logger.error("A token has an unsupported status in the live queue.")
                return jsonify(status="error", message="Queue information is temporarily unavailable."), 503
            records.append(
                {
                    "token": display_token(row["token_id"]),
                    "patient_name": row["patient_name"],
                    "department": row["department_name"],
                    "status": status_labels[status],
                    "status_key": status,
                    "patient_id": row["patient_id"],
                    "doctor_id": row["doctor_id"],
                    "token_id": row["token_id"],
                }
            )

        active_statuses = {"waiting", "called", "in_consultation"}
        serving_records = [
            record for record in records if record["status_key"] == "in_consultation"
        ]
        waiting_count = sum(
            record["status_key"] == "waiting" for record in records
        )
        own_active_records = [
            record
            for record in records
            if record["patient_id"] == patient_id
            and record["status_key"] in active_statuses
        ]
        own_active_record = own_active_records[0] if own_active_records else None
        patients_ahead = None
        estimated_wait_minutes = None
        if own_active_record is not None and own_active_record["doctor_id"] is not None:
            if own_active_record["status_key"] == "in_consultation":
                patients_ahead = 0
            else:
                patients_ahead = sum(
                    record["doctor_id"] == own_active_record["doctor_id"]
                    and record["token_id"] < own_active_record["token_id"]
                    and record["status_key"] in active_statuses
                    for record in records
                )

        response_records = [
            {
                "token": record["token"],
                "patient_name": record["patient_name"],
                "department": record["department"],
                "status": record["status"],
                "status_key": record["status_key"],
            }
            for record in records
        ]
        return jsonify(
            status="ok",
            records=response_records,
            summary={
                "currently_serving": [
                    record["token"] for record in serving_records
                ],
                "serving_departments": sorted(
                    {record["department"] for record in serving_records}
                ),
                "waiting_count": waiting_count,
                "patients_ahead": patients_ahead,
                "estimated_wait_minutes": estimated_wait_minutes,
                "record_count": len(response_records),
            },
        )
    except RuntimeError:
        app.logger.exception("Live queue database connection is not configured.")
        return jsonify(status="error", message="Queue information is temporarily unavailable."), 503
    except mysql.connector.Error:
        app.logger.exception("Live queue database query failed.")
        return jsonify(status="error", message="Queue information is temporarily unavailable."), 503
    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()


DISTRICTS = [
    "Bagalkote", "Ballari", "Belagavi", "Bengaluru Rural", "Bengaluru Urban",
    "Bidar", "Chamarajanagar", "Chikkaballapur", "Chikkamagaluru",
    "Chitradurga", "Dakshina Kannada", "Davangere", "Dharwad",
    "Gadag", "Hassan", "Haveri", "Kalaburagi", "Kodagu", "Kolar",
    "Koppal", "Mandya", "Mysuru", "Raichur", "Ramanagara", "Shivamogga",
    "Tumakuru", "Udupi", "Uttara Kannada", "Vijayapura", "Yadgir",
]


def _table_columns(cursor, table_name):
    cursor.execute(
        """
        SELECT COLUMN_NAME
        FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s
        """,
        (table_name,),
    )
    return {row["COLUMN_NAME"] for row in cursor.fetchall()}


def _table_exists(cursor, table_name):
    cursor.execute(
        """
        SELECT 1
        FROM information_schema.TABLES
        WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = %s
        LIMIT 1
        """,
        (table_name,),
    )
    return cursor.fetchone() is not None


def _require_transactional_tables(cursor, table_names):
    placeholders = ", ".join(["%s"] * len(table_names))
    cursor.execute(
        """
        SELECT TABLE_NAME, ENGINE
        FROM information_schema.TABLES
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME IN (""" + placeholders + ")",
        tuple(table_names),
    )
    engines = {
        row["TABLE_NAME"]: row["ENGINE"]
        for row in cursor.fetchall()
    }
    if any(engines.get(table_name) != "InnoDB" for table_name in table_names):
        raise RuntimeError(
            "Patient and queue tables must all use InnoDB to complete registration atomically."
        )


def _doctor_availability_condition(doctor_columns, table_alias=None):
    prefix = table_alias + "." if table_alias else ""
    if "is_available" in doctor_columns:
        return prefix + "is_available = 1"
    if "available" in doctor_columns:
        return prefix + "available = 1"
    if "availability_status" in doctor_columns:
        return (
            "LOWER(TRIM(COALESCE(" + prefix +
            "availability_status, ''))) = 'available'"
        )
    return None


def _receptionist_stats(cursor):
    cursor.execute("SELECT COUNT(*) AS value FROM patients")
    total_patients = cursor.fetchone()["value"]

    doctor_columns = _table_columns(cursor, "doctors")
    doctor_availability = _doctor_availability_condition(doctor_columns)
    if doctor_availability:
        cursor.execute(
            "SELECT COUNT(*) AS value FROM doctors WHERE " + doctor_availability
        )
        doctors_available = cursor.fetchone()["value"]
    else:
        doctors_available = None

    cursor.execute(
        "SELECT COUNT(*) AS value FROM tokens WHERE status = 'completed'"
    )
    patient_served = cursor.fetchone()["value"]

    cursor.execute(
        """
        SELECT COUNT(*) AS value
        FROM patients AS p
        JOIN users AS u ON u.user_id = p.user_id
        WHERE DATE(u.created_at) = CURDATE()
        """
    )
    new_registration = cursor.fetchone()["value"]
    return {
        "total_patients": total_patients,
        "doctors_available": doctors_available,
        "patient_served": patient_served,
        "new_registration": new_registration,
    }


def _queue_token_label(cursor, token_id):
    cursor.execute(
        "SELECT token_prefix FROM queue_settings WHERE setting_id = %s LIMIT 1",
        (1,),
    )
    settings = cursor.fetchone()
    if settings is None or not settings.get("token_prefix"):
        raise RuntimeError("The queue token prefix is not configured.")
    return settings["token_prefix"].strip() + str(token_id).zfill(3)


def _queue_status_label(status):
    return {
        "waiting": "Waiting",
        "called": "Called",
        "in_consultation": "Serving",
        "completed": "Completed",
        "skipped": "Skipped",
        "cancelled": "Cancelled",
    }.get(status, status)


def _receptionist_workspace_data(cursor):
    stats = _receptionist_stats(cursor)
    cursor.execute(
        """
        SELECT patient_id, full_name, phone, date_of_birth,
               gender, district, pincode
        FROM patients
        ORDER BY patient_id DESC
        LIMIT 250
        """
    )
    patients = cursor.fetchall()

    doctor_columns = _table_columns(cursor, "doctors")
    doctor_name_column = next(
        (name for name in ("doctor_name", "full_name", "name") if name in doctor_columns),
        None,
    )
    select_doctor_columns = ["d.doctor_id"]
    if doctor_name_column:
        select_doctor_columns.append("d." + doctor_name_column + " AS name")
    if "department" in doctor_columns:
        select_doctor_columns.append("d.department AS department")
    elif "department_id" in doctor_columns:
        select_doctor_columns.append("dep.department_name AS department")
    else:
        select_doctor_columns.append("NULL AS department")
    doctor_query = "SELECT " + ", ".join(select_doctor_columns) + " FROM doctors AS d"
    if "department" not in doctor_columns and "department_id" in doctor_columns:
        doctor_query += " LEFT JOIN departments AS dep ON dep.department_id = d.department_id"
    availability_condition = _doctor_availability_condition(
        doctor_columns, "d"
    )
    if availability_condition:
        doctor_query += " WHERE " + availability_condition
    doctor_query += " ORDER BY d.doctor_id"
    cursor.execute(doctor_query)
    doctors = cursor.fetchall()

    if _table_exists(cursor, "appointments"):
        cursor.execute(
            """
            SELECT t.token_id, t.patient_id, t.doctor_id, t.department_id,
                   t.status, p.full_name AS patient_name, d.department_name,
                   a.appointment_date
            FROM tokens AS t
            JOIN patients AS p ON p.patient_id = t.patient_id
            JOIN departments AS d ON d.department_id = t.department_id
            LEFT JOIN appointments AS a ON a.token_id = t.token_id
            WHERE COALESCE(a.appointment_date, DATE(t.created_at)) = CURDATE()
              AND t.status <> 'cancelled'
            ORDER BY t.token_id DESC
            LIMIT 100
            """
        )
    else:
        cursor.execute(
            """
            SELECT t.token_id, t.patient_id, t.doctor_id, t.department_id,
                   t.status, p.full_name AS patient_name, d.department_name,
                   DATE(t.created_at) AS appointment_date
            FROM tokens AS t
            JOIN patients AS p ON p.patient_id = t.patient_id
            JOIN departments AS d ON d.department_id = t.department_id
            WHERE t.created_at >= CURDATE()
              AND t.created_at < CURDATE() + INTERVAL 1 DAY
              AND t.status <> 'cancelled'
            ORDER BY t.token_id DESC
            LIMIT 100
            """
        )
    queue = cursor.fetchall()
    for record in queue:
        record["token"] = _queue_token_label(cursor, record["token_id"])
        record["status"] = _queue_status_label(record["status"])
    return stats, patients, doctors, queue


@app.route("/receptionist/login", methods=["GET", "POST"])
def receptionist_login():
    if request.method == "POST":
        if not _csrf_is_valid():
            flash("This form expired. Please try again.", "error")
            return render_template("Receptionist/login.html"), 400

        employee_id = request.form.get("employee_id", "").strip().upper()
        password = request.form.get("password", "")
        if not employee_id or not password:
            flash("Enter your Employee ID and password.", "error")
            return render_template("Receptionist/login.html")

        connection = None
        cursor = None
        try:
            connection = get_db_connection()
            cursor = connection.cursor(dictionary=True)
            receptionist_columns = _table_columns(cursor, "receptionist")
            receptionist_name_column = next(
                (
                    column for column in
                    ("full_name", "receptionist_name", "employee_name", "name")
                    if column in receptionist_columns
                ),
                None,
            )
            name_expression = (
                "r." + receptionist_name_column + " AS full_name"
                if receptionist_name_column
                else "'' AS full_name"
            )
            cursor.execute(
                f"""
                SELECT r.employee_id, r.user_id, {name_expression},
                       u.password_hash
                FROM receptionist AS r
                JOIN users AS u ON u.user_id = r.user_id
                WHERE r.employee_id = %s
                  AND LOWER(TRIM(u.role_name)) = 'receptionist'
                """,
                (employee_id,),
            )
            user = cursor.fetchone()
            if user and _password_matches(user["password_hash"], password):
                session.clear()
                session.permanent = True
                session["user_id"] = user["user_id"]
                session["profile_id"] = user["employee_id"]
                session["role"] = "Receptionist"
                session["receptionist_name"] = user.get("full_name") or "Receptionist"
                return redirect(url_for("receptionist_dashboard"))
            flash("Invalid Employee ID or password.", "error")
        except RuntimeError as error:
            app.logger.warning("Receptionist login database is not configured: %s", error)
            flash("Login is temporarily unavailable. Please try again later.", "error")
        except mysql.connector.Error:
            app.logger.exception("Receptionist login query failed.")
            flash("Login is temporarily unavailable. Please try again later.", "error")
        finally:
            if cursor is not None:
                cursor.close()
            if connection is not None:
                connection.close()
    return render_template("Receptionist/login.html")


@app.route("/receptionist/dashboard")
@_role_required("Receptionist")
def receptionist_dashboard():
    connection = None
    cursor = None
    receptionist_profile = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)
        receptionist_profile = _read_receptionist_profile(
            cursor, session.get("profile_id"), session.get("user_id")
        )
        if receptionist_profile is None:
            app.logger.warning("Receptionist profile was not found for the authenticated account.")
            return "Receptionist profile information could not be found.", 404
        stats, patients, doctors, queue = _receptionist_workspace_data(cursor)
    except RuntimeError as error:
        app.logger.warning("Receptionist dashboard database is not configured: %s", error)
        stats = {"total_patients": 0, "doctors_available": None, "patient_served": 0, "new_registration": 0}
        patients, doctors, queue = [], [], []
        flash("Dashboard data is temporarily unavailable.", "error")
    except mysql.connector.Error:
        app.logger.exception("Receptionist dashboard query failed.")
        stats = {"total_patients": 0, "doctors_available": None, "patient_served": 0, "new_registration": 0}
        patients, doctors, queue = [], [], []
        flash("Dashboard data could not be loaded.", "error")
    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()

    if receptionist_profile is None:
        return "Receptionist profile information could not be loaded.", 503

    return render_template(
        "Receptionist/dashboard.html",
        receptionist_name=session.get("receptionist_name", "Ram"),
        receptionist_id=session.get("profile_id"),
        receptionist_profile=receptionist_profile,
        stats=stats,
        patients=patients,
        doctors=doctors,
        queue=queue,
        districts=DISTRICTS,
        today=date.today().isoformat(),
        registration_result=session.pop("receptionist_registration_result", None),
        initial_page="overview",
        form_data={},
        field_errors={},
    )


def _read_receptionist_profile(cursor, employee_id, user_id):
    cursor.execute(
        """
        SELECT employee_id, full_name, phone, designation, joining_date, address
        FROM receptionist
        WHERE employee_id = %s AND user_id = %s
        LIMIT 1
        """,
        (employee_id, user_id),
    )
    return cursor.fetchone()


@app.route("/receptionist/profile", methods=["POST"])
@_role_required("Receptionist")
def receptionist_profile_update():
    if not _csrf_is_valid():
        return jsonify(error="This form expired. Please reload the dashboard."), 400

    form_data = {
        "full_name": request.form.get("full_name", "").strip(),
        "phone": request.form.get("phone", "").strip(),
        "designation": request.form.get("designation", "").strip(),
        "joining_date": request.form.get("joining_date", "").strip(),
        "address": request.form.get("address", "").strip(),
    }
    if not form_data["full_name"] or len(form_data["full_name"]) > 100:
        return jsonify(error="Enter an employee name of 1 to 100 characters."), 400
    if len(form_data["phone"]) > 20 or (
        form_data["phone"] and not re.fullmatch(r"[0-9+() -]{7,20}", form_data["phone"])
    ):
        return jsonify(error="Enter a valid phone number."), 400
    if len(form_data["designation"]) > 100:
        return jsonify(error="Designation must be 100 characters or fewer."), 400
    if len(form_data["address"]) > 250:
        return jsonify(error="Address must be 250 characters or fewer."), 400
    try:
        joining_date = (
            date.fromisoformat(form_data["joining_date"])
            if form_data["joining_date"]
            else None
        )
    except ValueError:
        return jsonify(error="Enter a valid joining date."), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)
        employee_id = session.get("profile_id")
        user_id = session.get("user_id")
        current_profile = _read_receptionist_profile(cursor, employee_id, user_id)
        if current_profile is None:
            return jsonify(error="Receptionist profile information could not be found."), 404

        cursor.execute(
            """
            UPDATE receptionist
            SET full_name = %s, phone = %s, designation = %s,
                joining_date = %s, address = %s
            WHERE employee_id = %s AND user_id = %s
            """,
            (
                form_data["full_name"],
                form_data["phone"] or None,
                form_data["designation"] or None,
                joining_date,
                form_data["address"] or None,
                employee_id,
                user_id,
            ),
        )
        connection.commit()
        profile = _read_receptionist_profile(cursor, employee_id, user_id)
        if profile is None:
            app.logger.error("Updated receptionist profile could not be reloaded.")
            return jsonify(error="The saved profile could not be reloaded."), 500
        if profile["joining_date"] is not None:
            profile["joining_date"] = (
                profile["joining_date"].isoformat()
                if hasattr(profile["joining_date"], "isoformat")
                else str(profile["joining_date"])
            )
        return jsonify(profile=profile)
    except RuntimeError as error:
        app.logger.warning("Receptionist profile schema is unavailable: %s", error)
        return jsonify(error="Receptionist profile information is unavailable."), 503
    except mysql.connector.Error:
        if connection is not None:
            connection.rollback()
        app.logger.exception("Receptionist profile update failed.")
        return jsonify(error="Profile changes could not be saved."), 503
    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()


@app.route("/receptionist/api/appointments/patients")
@_role_required("Receptionist")
def receptionist_appointment_patients():
    query = request.args.get("q", "").strip()
    if len(query) < 2:
        return jsonify(patients=[])

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)
        search = "%" + query + "%"
        cursor.execute(
            """
            SELECT patient_id, full_name AS name, phone
            FROM patients
            WHERE full_name LIKE %s OR patient_id LIKE %s OR phone LIKE %s
            ORDER BY full_name, patient_id
            LIMIT 10
            """,
            (search, search, search),
        )
        return jsonify(patients=cursor.fetchall())
    except (RuntimeError, mysql.connector.Error):
        app.logger.exception("Receptionist appointment patient search failed.")
        return jsonify(error="Patient search is temporarily unavailable."), 503
    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()


@app.route("/receptionist/api/appointments/departments")
@_role_required("Receptionist")
def receptionist_appointment_departments():
    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT department_id, department_name
            FROM departments
            WHERE LOWER(TRIM(status)) = 'active'
            ORDER BY department_name
            """
        )
        return jsonify(departments=cursor.fetchall())
    except (RuntimeError, mysql.connector.Error):
        app.logger.exception("Appointment department list could not be loaded.")
        return jsonify(error="Departments are temporarily unavailable."), 503
    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()


@app.route("/receptionist/api/appointments/doctors")
@_role_required("Receptionist")
def receptionist_appointment_doctors():
    department_id = request.args.get("department_id", "").strip()
    if not department_id.isdigit():
        return jsonify(error="Select a valid department."), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT department_id, department_name
            FROM departments
            WHERE department_id = %s AND LOWER(TRIM(status)) = 'active'
            LIMIT 1
            """,
            (department_id,),
        )
        department_row = cursor.fetchone()
        if department_row is None:
            return jsonify(error="The selected department is not active."), 404

        doctor_columns = _table_columns(cursor, "doctors")
        doctor_name_column = next(
            (column for column in ("doctor_name", "full_name", "name") if column in doctor_columns),
            None,
        )
        if doctor_name_column is None:
            raise RuntimeError("The doctors table has no doctor name column.")
        availability_condition = _doctor_availability_condition(doctor_columns, "d")
        conditions = []
        values = []
        if "department" in doctor_columns:
            conditions.append("d.department = %s")
            values.append(department_row["department_name"])
        elif "department_id" in doctor_columns:
            conditions.append("d.department_id = %s")
            values.append(department_id)
        else:
            raise RuntimeError("The doctors table has no department relationship.")
        if availability_condition:
            conditions.append(availability_condition)
        cursor.execute(
            "SELECT d.doctor_id, d.`"
            + doctor_name_column
            + "` AS name FROM doctors AS d WHERE "
            + " AND ".join(conditions)
            + " ORDER BY name, d.doctor_id",
            tuple(values),
        )
        return jsonify(doctors=cursor.fetchall())
    except RuntimeError as error:
        app.logger.warning("Appointment doctor list schema is unavailable: %s", error)
        return jsonify(error="Doctors are temporarily unavailable."), 503
    except mysql.connector.Error:
        app.logger.exception("Appointment doctor list could not be loaded.")
        return jsonify(error="Doctors are temporarily unavailable."), 503
    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()


@app.route("/receptionist/appointments", methods=["POST"])
@_role_required("Receptionist")
def receptionist_create_appointment():
    if not _csrf_is_valid():
        return jsonify(error="This form expired. Reload the dashboard and try again."), 400

    patient_id = request.form.get("patient_id", "").strip()
    patient_name = request.form.get("patient_name", "").strip()
    department_id = request.form.get("department_id", "").strip()
    doctor_id = request.form.get("doctor_id", "").strip()
    service = request.form.get("service", "").strip()
    appointment_date_value = request.form.get("appointment_date", "").strip()
    if not all((patient_id, patient_name, department_id, doctor_id, service, appointment_date_value)):
        return jsonify(error="Complete all required appointment fields."), 400
    if not department_id.isdigit():
        return jsonify(error="Select a valid department."), 400
    try:
        appointment_date = date.fromisoformat(appointment_date_value)
    except ValueError:
        return jsonify(error="Choose a valid appointment date."), 400
    if appointment_date <= date.today():
        return jsonify(error="Appointments must be booked for a future date."), 400

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)
        connection.start_transaction()
        if not _table_exists(cursor, "appointments"):
            return jsonify(
                error="Appointment storage is not installed. Ask an administrator to apply the appointment migration."
            ), 503
        _require_transactional_tables(
            cursor, ("patients", "departments", "doctors", "tokens", "appointments")
        )

        cursor.execute(
            """
            SELECT patient_id, full_name
            FROM patients
            WHERE patient_id = %s
            LIMIT 1
            FOR UPDATE
            """,
            (patient_id,),
        )
        patient = cursor.fetchone()
        if patient is None or patient["full_name"] != patient_name:
            connection.rollback()
            return jsonify(error="Select a currently registered patient from the results."), 400

        cursor.execute(
            """
            SELECT department_id, department_name
            FROM departments
            WHERE department_id = %s AND LOWER(TRIM(status)) = 'active'
            LIMIT 1
            FOR UPDATE
            """,
            (department_id,),
        )
        department_row = cursor.fetchone()
        if department_row is None:
            connection.rollback()
            return jsonify(error="The selected department is no longer active."), 400
        if service != department_row["department_name"]:
            connection.rollback()
            return jsonify(error="The service must match the selected department."), 400

        doctor_columns = _table_columns(cursor, "doctors")
        doctor_name_column = next(
            (column for column in ("doctor_name", "full_name", "name") if column in doctor_columns),
            None,
        )
        if doctor_name_column is None:
            raise RuntimeError("The doctors table has no doctor name column.")
        conditions = ["d.doctor_id = %s"]
        values = [doctor_id]
        if "department" in doctor_columns:
            conditions.append("d.department = %s")
            values.append(department_row["department_name"])
        elif "department_id" in doctor_columns:
            conditions.append("d.department_id = %s")
            values.append(department_id)
        else:
            raise RuntimeError("The doctors table has no department relationship.")
        availability_condition = _doctor_availability_condition(doctor_columns, "d")
        if availability_condition:
            conditions.append(availability_condition)
        cursor.execute(
            "SELECT d.doctor_id FROM doctors AS d WHERE "
            + " AND ".join(conditions)
            + " LIMIT 1 FOR UPDATE",
            tuple(values),
        )
        if cursor.fetchone() is None:
            connection.rollback()
            return jsonify(error="Choose an available doctor in the selected department."), 400

        cursor.execute(
            """
            INSERT INTO tokens (patient_id, department_id, doctor_id, status)
            VALUES (%s, %s, %s, 'waiting')
            """,
            (patient_id, department_id, doctor_id),
        )
        token_id = cursor.lastrowid
        cursor.execute(
            """
            INSERT INTO appointments (
                patient_id, department_id, doctor_id, appointment_date,
                status, token_id
            )
            VALUES (%s, %s, %s, %s, 'waiting', %s)
            """,
            (patient_id, department_id, doctor_id, appointment_date, token_id),
        )
        token_label = _queue_token_label(cursor, token_id)
        connection.commit()
        return jsonify(
            status="ok",
            token=token_label,
            token_id=token_id,
            appointment_date=appointment_date.isoformat(),
            patient_name=patient["full_name"],
            department=department_row["department_name"],
        ), 201
    except mysql.connector.IntegrityError as error:
        if connection is not None:
            connection.rollback()
        if getattr(error, "errno", None) == 1062:
            return jsonify(
                error="This patient already has an active appointment with this doctor on that date."
            ), 409
        app.logger.exception("Appointment booking encountered a database constraint error.")
        return jsonify(error="The appointment could not be saved."), 503
    except RuntimeError as error:
        if connection is not None:
            connection.rollback()
        app.logger.warning("Appointment booking schema is unavailable: %s", error)
        return jsonify(error="Appointment booking is temporarily unavailable."), 503
    except mysql.connector.Error:
        if connection is not None:
            connection.rollback()
        app.logger.exception("Appointment booking failed.")
        return jsonify(error="The appointment could not be saved. Please try again."), 503
    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()


@app.route("/receptionist/register", methods=["GET", "POST"])
@_role_required("Receptionist")
def receptionist_register():
    if request.method == "GET":
        stats = {"total_patients": 0, "doctors_available": None, "patient_served": 0, "new_registration": 0}
        patients, doctors, queue = [], [], []
        receptionist_profile = None
        connection = None
        cursor = None
        try:
            connection = get_db_connection()
            cursor = connection.cursor(dictionary=True)
            receptionist_profile = _read_receptionist_profile(
                cursor, session.get("profile_id"), session.get("user_id")
            )
            if receptionist_profile is None:
                app.logger.warning("Receptionist profile was not found for the authenticated account.")
                return "Receptionist profile information could not be found.", 404
            stats, patients, doctors, queue = _receptionist_workspace_data(cursor)
        except (RuntimeError, mysql.connector.Error):
            app.logger.exception("Receptionist registration dashboard data could not be loaded.")
            flash("Dashboard data is temporarily unavailable.", "error")
        finally:
            if cursor is not None:
                cursor.close()
            if connection is not None:
                connection.close()
        if receptionist_profile is None:
            return "Receptionist profile information could not be loaded.", 503
        return render_template(
            "Receptionist/dashboard.html",
            receptionist_name=session.get("receptionist_name", "Ram"),
            receptionist_id=session.get("profile_id"),
            receptionist_profile=receptionist_profile,
            stats=stats,
            patients=patients,
            doctors=doctors,
            queue=queue,
            districts=DISTRICTS,
            today=date.today().isoformat(),
            initial_page="register",
            registration_result=session.pop("receptionist_registration_result", None),
            form_data=session.pop("receptionist_form_data", {}),
            field_errors=session.pop("receptionist_field_errors", {}),
        )

    if not _csrf_is_valid():
        flash("This form expired. Please try again.", "error")
        return redirect(url_for("receptionist_register"))

    form_data = {
        "full_name": request.form.get("full_name", "").strip(),
        "date_of_birth": request.form.get("date_of_birth", "").strip(),
        "gender": request.form.get("gender", "").strip(),
        "phone": request.form.get("phone", "").strip(),
        "address": request.form.get("address", "").strip(),
        "district": request.form.get("district", "").strip(),
        "pincode": request.form.get("pincode", "").strip(),
        "guardian_name": request.form.get("guardian_name", "").strip(),
        "guardian_phone": request.form.get("guardian_phone", "").strip(),
    }

    errors = {}
    if not form_data["full_name"] or len(form_data["full_name"]) > 100:
        errors["full_name"] = "Enter a full name of no more than 100 characters."
    try:
        date_of_birth = date.fromisoformat(form_data["date_of_birth"])
        if date_of_birth >= date.today():
            errors["date_of_birth"] = "Date of birth must be earlier than today."
    except ValueError:
        date_of_birth = None
        errors["date_of_birth"] = "Enter a valid date of birth."
    if form_data["gender"] not in {"Male", "Female", "Other"}:
        errors["gender"] = "Select a valid gender."
    if not PHONE_PATTERN.fullmatch(form_data["phone"]):
        errors["phone"] = INVALID_PHONE_MESSAGE
    if not form_data["address"] or len(form_data["address"]) > 150:
        errors["address"] = "Enter a complete address of no more than 150 characters."
    if form_data["district"] not in DISTRICTS:
        errors["district"] = "Select a valid district."
    if not PINCODE_PATTERN.fullmatch(form_data["pincode"]):
        errors["pincode"] = INVALID_PINCODE_MESSAGE
    if not form_data["guardian_name"] or len(form_data["guardian_name"]) > 100:
        errors["guardian_name"] = "Enter a guardian name of no more than 100 characters."
    if not PHONE_PATTERN.fullmatch(form_data["guardian_phone"]):
        errors["guardian_phone"] = INVALID_PHONE_MESSAGE
    if errors:
        session["receptionist_form_data"] = form_data
        session["receptionist_field_errors"] = errors
        flash("Please correct the highlighted fields.", "error")
        return redirect(url_for("receptionist_register"))

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)
        connection.start_transaction()
        _require_transactional_tables(
            cursor,
            ("users", "patients", "tokens", "patient_id_settings"),
        )
        patient_settings = _lock_patient_id_settings(cursor)

        cursor.execute(
            """
            SELECT patient_id
            FROM patients
            WHERE BINARY TRIM(full_name) = BINARY %s
              AND date_of_birth = %s
              AND BINARY COALESCE(NULLIF(TRIM(gender), ''), '') = BINARY %s
              AND BINARY phone = %s
              AND BINARY TRIM(address) = BINARY %s
              AND BINARY TRIM(district) = BINARY %s
              AND BINARY pincode = %s
              AND BINARY TRIM(guardian_name) = BINARY %s
              AND BINARY guardian_phone = %s
            LIMIT 1
            """,
            (
                form_data["full_name"], date_of_birth, form_data["gender"],
                form_data["phone"], form_data["address"], form_data["district"],
                form_data["pincode"], form_data["guardian_name"],
                form_data["guardian_phone"],
            ),
        )
        existing_patient = cursor.fetchone()
        if existing_patient:
            patient_id = existing_patient["patient_id"]
            cursor.execute(
                "SELECT token_id, status FROM tokens WHERE patient_id = %s ORDER BY token_id DESC LIMIT 1",
                (patient_id,),
            )
            existing_token = cursor.fetchone()
            if existing_token:
                token_number = _queue_token_label(
                    cursor, existing_token["token_id"]
                )
                connection.rollback()
                session.pop("receptionist_form_data", None)
                session.pop("receptionist_field_errors", None)
                result = {
                    "patient_id": patient_id,
                    "patient_name": form_data["full_name"],
                    "token": token_number,
                    "status": _queue_status_label(existing_token["status"]),
                    "registration_date": date.today().isoformat(),
                    "duplicate": True,
                }
                session["receptionist_registration_result"] = result
                return redirect(url_for("receptionist_register"))
        else:
            patient_id = None

        if patient_id is None:
            patient_id = _next_patient_id(cursor, patient_settings)
            password_hash = generate_password_hash(form_data["phone"])
            cursor.execute(
                """
                INSERT INTO users (role_name, created_at, password_hash)
                VALUES (%s, %s, %s)
                """,
                ("Patient", datetime.now(), password_hash),
            )
            user_id = cursor.lastrowid
            cursor.execute(
                """
                INSERT INTO patients (
                    patient_id, user_id, full_name, date_of_birth, gender, phone,
                    address, district, pincode, guardian_name, guardian_phone
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    patient_id, user_id, form_data["full_name"], date_of_birth,
                    form_data["gender"], form_data["phone"], form_data["address"],
                    form_data["district"], form_data["pincode"],
                    form_data["guardian_name"], form_data["guardian_phone"],
                ),
            )

        cursor.execute(
            """
            SELECT department_id
            FROM departments
            WHERE LOWER(TRIM(department_name)) = %s
            ORDER BY department_id
            LIMIT 1
            """,
            ("general medicine",),
        )
        department = cursor.fetchone()
        if department is None:
            raise RuntimeError(
                "The General Medicine department is not configured for receptionist registrations."
            )
        doctor_columns = _table_columns(cursor, "doctors")
        if "department_id" not in doctor_columns:
            raise RuntimeError(
                "Doctors are not linked to departments in the configured database."
            )
        cursor.execute(
            """
            SELECT doctor_id
            FROM doctors
            WHERE department_id = %s
            ORDER BY doctor_id
            LIMIT 1
            """,
            (department["department_id"],),
        )
        doctor = cursor.fetchone()
        if doctor is None:
            raise RuntimeError(
                "No doctor is assigned to the General Medicine department."
            )
        cursor.execute(
            """
            INSERT INTO tokens (
                patient_id, doctor_id, department_id, status, created_at
            ) VALUES (%s, %s, %s, %s, %s)
            """,
            (
                patient_id, doctor["doctor_id"], department["department_id"],
                "waiting", datetime.now(),
            ),
        )
        token_id = cursor.lastrowid
        token_label = _queue_token_label(cursor, token_id)
        connection.commit()

        session.pop("receptionist_form_data", None)
        session.pop("receptionist_field_errors", None)
        result = {
            "patient_id": patient_id,
            "patient_name": form_data["full_name"],
            "token": token_label,
            "status": "Waiting",
            "registration_date": date.today().isoformat(),
            "duplicate": False,
        }
        session["receptionist_registration_result"] = result
        return redirect(url_for("receptionist_register"))
    except (PatientIdGenerationError, mysql.connector.IntegrityError) as error:
        if connection is not None:
            connection.rollback()
        app.logger.warning("Receptionist patient registration failed: %s", error)
        flash("The patient or token could not be created. Please try again.", "error")
    except RuntimeError as error:
        if connection is not None:
            connection.rollback()
        app.logger.warning("Receptionist registration workflow is not configured: %s", error)
        session["receptionist_form_data"] = form_data
        flash(str(error), "error")
    except mysql.connector.Error:
        if connection is not None:
            connection.rollback()
        app.logger.exception("Receptionist patient registration database failure.")
        session["receptionist_form_data"] = form_data
        flash("Registration is temporarily unavailable. Please try again.", "error")
    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()
    return redirect(url_for("receptionist_register"))


@app.route("/doctor/login", methods=["GET", "POST"])
def doctor_login():
    if request.method == "POST":
        if not _csrf_is_valid():
            flash("This form expired. Please try again.", "error")
            return render_template("Doctor/login.html"), 400

        doctor_id = request.form.get("doctor_id", "").strip().upper()
        password = request.form.get("password", "")

        if not doctor_id or not password:
            flash("Enter your Doctor ID and password.", "error")
            return render_template("Doctor/login.html")

        connection = None
        cursor = None
        try:
            connection = get_db_connection()
            cursor = connection.cursor(dictionary=True)
            cursor.execute(
                """
                SELECT d.doctor_id, u.user_id, u.role_name, u.password_hash
                FROM doctors AS d
                JOIN users AS u ON u.user_id = d.user_id
                WHERE d.doctor_id = %s
                  AND LOWER(TRIM(u.role_name)) = 'doctor'
                """,
                (doctor_id,),
            )
            user = cursor.fetchone()

            if user and _password_matches(user["password_hash"], password):
                session.clear()
                session.permanent = True
                session["user_id"] = user["user_id"]
                session["profile_id"] = user["doctor_id"]
                session["role"] = "Doctor"
                return redirect(url_for("doctor_dashboard"))

            flash("Invalid Doctor ID or password.", "error")
        except RuntimeError as error:
            app.logger.warning("Doctor login database is not configured: %s", error)
            flash("Login is temporarily unavailable. Please try again later.", "error")
        except mysql.connector.Error:
            app.logger.exception("Doctor login query failed.")
            flash("Login is temporarily unavailable. Please try again later.", "error")
        finally:
            if cursor is not None:
                cursor.close()
            if connection is not None:
                connection.close()

    return render_template("Doctor/login.html")


@app.route("/doctor/dashboard")
@_role_required("Doctor")
def doctor_dashboard():
    connection = None
    cursor = None
    doctor_id = session.get("profile_id")
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)
        doctor_profile = _read_doctor_profile(cursor, doctor_id)
        if doctor_profile is None:
            app.logger.warning("Doctor profile was not found for the authenticated account.")
            return "Doctor profile information could not be found.", 404

        return render_template(
            "Doctor/dashboard.html",
            profile_id=doctor_profile["doctor_id"],
            doctor_name=doctor_profile["name"] or "",
            doctor_profile=doctor_profile,
        )
    except RuntimeError as error:
        app.logger.warning("Doctor profile database is not configured: %s", error)
        return "Doctor profile information is temporarily unavailable.", 503
    except mysql.connector.Error:
        app.logger.exception("Doctor profile query failed.")
        return "Doctor profile information is temporarily unavailable.", 503
    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()


@app.route("/doctor/api/queue")
@_role_required("Doctor")
def doctor_queue_data():
    connection = None
    cursor = None
    doctor_id = session.get("profile_id")
    status_labels = {
        "waiting": "Waiting",
        "called": "Waiting",
        "in_consultation": "Serving",
        "completed": "Completed",
        "skipped": "Skipped",
        "cancelled": "Cancelled",
    }
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)
        doctor_profile = _read_doctor_profile(cursor, doctor_id)
        if doctor_profile is None:
            return jsonify(error="Doctor profile information could not be found."), 404
        cursor.execute(
            """
            SELECT token_prefix
            FROM queue_settings
            WHERE setting_id = %s
            LIMIT 1
            """,
            (1,),
        )
        queue_settings = cursor.fetchone()
        if queue_settings is None or not queue_settings.get("token_prefix"):
            raise RuntimeError("The queue token prefix is not configured.")
        token_prefix = queue_settings["token_prefix"].strip()

        if _table_exists(cursor, "appointments"):
            cursor.execute(
                """
                SELECT t.token_id, t.patient_id, t.doctor_id, t.status,
                       p.full_name AS patient_name, p.date_of_birth,
                       dep.department_name,
                       COALESCE(a.appointment_date, DATE(t.created_at)) AS appointment_date
                FROM tokens AS t
                INNER JOIN patients AS p ON p.patient_id = t.patient_id
                INNER JOIN departments AS dep ON dep.department_id = t.department_id
                LEFT JOIN appointments AS a ON a.token_id = t.token_id
                WHERE t.doctor_id = %s
                ORDER BY
                    CASE WHEN t.status IN ('waiting', 'called', 'in_consultation')
                         THEN 0 ELSE 1 END,
                    appointment_date ASC, t.token_id ASC
                LIMIT 500
                """,
                (doctor_id,),
            )
        else:
            cursor.execute(
                """
                SELECT t.token_id, t.patient_id, t.doctor_id, t.status,
                       p.full_name AS patient_name, p.date_of_birth,
                       dep.department_name,
                       DATE(t.created_at) AS appointment_date
                FROM tokens AS t
                INNER JOIN patients AS p ON p.patient_id = t.patient_id
                INNER JOIN departments AS dep ON dep.department_id = t.department_id
                WHERE t.doctor_id = %s
                ORDER BY
                    CASE WHEN t.status IN ('waiting', 'called', 'in_consultation')
                         THEN 0 ELSE 1 END,
                    appointment_date ASC, t.token_id ASC
                LIMIT 500
                """,
                (doctor_id,),
            )
        records = []
        for row in cursor.fetchall():
            status = row["status"]
            appointment_day = row["appointment_date"]
            if status not in status_labels or appointment_day is None:
                app.logger.error("A doctor queue record contains invalid status or date data.")
                return jsonify(error="Doctor queue data is temporarily unavailable."), 503
            date_of_birth = row.get("date_of_birth")
            records.append(
                {
                    "token_id": row["token_id"],
                    "token": token_prefix + str(row["token_id"]).zfill(3),
                    "patientId": row["patient_id"],
                    "patientName": row["patient_name"] or "Patient",
                    "department": row["department_name"],
                    "service": row["department_name"],
                    "doctor": doctor_profile["name"] or "",
                    "date": appointment_day.isoformat(),
                    "status": status_labels[status],
                    "age": (
                        _age_for_date_of_birth(date_of_birth)
                        if date_of_birth is not None
                        else None
                    ),
                }
            )
        return jsonify(status="ok", records=records)
    except RuntimeError as error:
        app.logger.warning("Doctor queue data is unavailable: %s", error)
        return jsonify(error="Doctor queue data is temporarily unavailable."), 503
    except mysql.connector.Error:
        app.logger.exception("Doctor queue query failed.")
        return jsonify(error="Doctor queue data is temporarily unavailable."), 503
    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()


@app.route("/doctor/api/queue/<int:token_id>/action", methods=["POST"])
@_role_required("Doctor")
def doctor_queue_action(token_id):
    if not _csrf_is_valid():
        return jsonify(error="This form expired. Reload the dashboard and try again."), 400
    action = request.form.get("action", "").strip().lower()
    if action not in ("call", "complete"):
        return jsonify(error="Unsupported queue action."), 400

    connection = None
    cursor = None
    doctor_id = session.get("profile_id")
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)
        connection.start_transaction()
        _require_transactional_tables(cursor, ("tokens",))
        has_appointments = _table_exists(cursor, "appointments")
        date_expression = (
            "COALESCE(a.appointment_date, DATE(t.created_at))"
            if has_appointments
            else "DATE(t.created_at)"
        )
        appointment_join = (
            " LEFT JOIN appointments AS a ON a.token_id = t.token_id"
            if has_appointments
            else ""
        )

        if action == "call":
            cursor.execute(
                """
                SELECT t.token_id
                FROM tokens AS t
                """
                + appointment_join
                + f"""
                WHERE t.doctor_id = %s
                  AND {date_expression} = CURDATE()
                  AND t.status = 'in_consultation'
                LIMIT 1
                FOR UPDATE
                """,
                (doctor_id,),
            )
            if cursor.fetchone() is not None:
                connection.rollback()
                return jsonify(error="Complete the current consultation before calling another patient."), 409
            cursor.execute(
                """
                SELECT t.token_id
                FROM tokens AS t
                """
                + appointment_join
                + f"""
                WHERE t.doctor_id = %s
                  AND {date_expression} = CURDATE()
                  AND t.status IN ('waiting', 'called')
                ORDER BY t.token_id
                LIMIT 1
                FOR UPDATE
                """,
                (doctor_id,),
            )
            next_row = cursor.fetchone()
            if next_row is None or next_row["token_id"] != token_id:
                connection.rollback()
                return jsonify(error="That token is no longer next in today's queue."), 409
            cursor.execute(
                """
                UPDATE tokens
                SET status = 'in_consultation'
                WHERE token_id = %s AND doctor_id = %s
                  AND status IN ('waiting', 'called')
                """,
                (token_id, doctor_id),
            )
            updated_rows = cursor.rowcount
            message = "The next patient is now being served."
        else:
            cursor.execute(
                """
                SELECT t.token_id
                FROM tokens AS t
                """
                + appointment_join
                + f"""
                WHERE t.token_id = %s
                  AND t.doctor_id = %s
                  AND {date_expression} = CURDATE()
                  AND t.status = 'in_consultation'
                LIMIT 1
                FOR UPDATE
                """,
                (token_id, doctor_id),
            )
            if cursor.fetchone() is None:
                connection.rollback()
                return jsonify(error="That token is not currently being served today."), 409
            cursor.execute(
                """
                UPDATE tokens
                SET status = 'completed'
                WHERE token_id = %s AND doctor_id = %s
                  AND status = 'in_consultation'
                """,
                (token_id, doctor_id),
            )
            updated_rows = cursor.rowcount
            current_token = _queue_token_label(cursor, token_id)
            cursor.execute(
                """
                SELECT t.token_id
                FROM tokens AS t
                """
                + appointment_join
                + f"""
                WHERE t.doctor_id = %s
                  AND {date_expression} = CURDATE()
                  AND t.status IN ('waiting', 'called')
                ORDER BY t.token_id
                LIMIT 1
                FOR UPDATE
                """,
                (doctor_id,),
            )
            next_row = cursor.fetchone()
            if next_row is not None:
                cursor.execute(
                    """
                    UPDATE tokens
                    SET status = 'in_consultation'
                    WHERE token_id = %s AND doctor_id = %s
                      AND status IN ('waiting', 'called')
                    """,
                    (next_row["token_id"], doctor_id),
                )
                if cursor.rowcount != 1:
                    connection.rollback()
                    return jsonify(error="The next queue token changed before it could be served."), 409
                next_token = _queue_token_label(cursor, next_row["token_id"])
                message = current_token + " completed. " + next_token + " is now being served."
            else:
                message = current_token + " consultation completed. No patients are waiting."

        if updated_rows != 1:
            connection.rollback()
            return jsonify(error="The queue changed before this action could be saved."), 409
        connection.commit()
        return jsonify(status="ok", message=message)
    except RuntimeError as error:
        if connection is not None:
            connection.rollback()
        app.logger.warning("Doctor queue action schema is unavailable: %s", error)
        return jsonify(error="Queue actions are temporarily unavailable."), 503
    except mysql.connector.Error:
        if connection is not None:
            connection.rollback()
        app.logger.exception("Doctor queue action failed.")
        return jsonify(error="The queue action could not be saved."), 503
    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()


def _doctor_profile_layout(cursor):
    doctor_columns = {
        column.lower(): column
        for column in _table_columns(cursor, "doctors")
    }

    profile_fields = (
        "doctor_id",
        "name",
        "qualification",
        "experience_years",
        "contact_no",
        "address",
        "department",
    )
    layout = {field: doctor_columns.get(field) for field in profile_fields}
    missing_columns = [field for field in profile_fields if layout[field] is None]
    if missing_columns:
        raise RuntimeError(
            "The doctors table is missing profile columns for: "
            + ", ".join(missing_columns)
        )
    return layout


def _read_doctor_profile(cursor, doctor_id, layout=None):
    layout = layout or _doctor_profile_layout(cursor)
    select_parts = [
        f"d.`{layout[field]}` AS `{field}`"
        for field in (
            "doctor_id",
            "name",
            "qualification",
            "experience_years",
            "contact_no",
            "address",
            "department",
        )
    ]
    cursor.execute(
        "SELECT "
        + ", ".join(select_parts)
        + " FROM doctors AS d"
        + " WHERE d.doctor_id = %s LIMIT 1",
        (doctor_id,),
    )
    row = cursor.fetchone()
    if row is None:
        return None
    return {
        "doctor_id": row.get("doctor_id"),
        "name": row.get("name"),
        "qualification": row.get("qualification"),
        "experience_years": row.get("experience_years"),
        "contact_no": row.get("contact_no"),
        "department": row.get("department"),
        "address": row.get("address"),
    }


@app.route("/doctor/profile", methods=["POST"])
@_role_required("Doctor")
def doctor_profile_update():
    if not _csrf_is_valid():
        return jsonify(error="This form expired. Please reload the dashboard."), 400

    form_data = {
        "name": request.form.get("name", "").strip(),
        "qualification": request.form.get("qualification", "").strip(),
        "department": request.form.get("department", "").strip(),
        "contact_no": request.form.get("contact_no", "").strip(),
        "address": request.form.get("address", "").strip(),
    }
    if not form_data["name"] or len(form_data["name"]) > 100:
        return jsonify(error="Enter a doctor name of 1 to 100 characters."), 400
    if len(form_data["qualification"]) > 120:
        return jsonify(error="Qualification must be 120 characters or fewer."), 400
    if not form_data["department"] or len(form_data["department"]) > 100:
        return jsonify(error="Enter a department of 1 to 100 characters."), 400
    if form_data["contact_no"] and not re.fullmatch(r"[0-9+() -]{7,20}", form_data["contact_no"]):
        return jsonify(error="Enter a valid contact number."), 400
    if len(form_data["address"]) > 250:
        return jsonify(error="Address must be 250 characters or fewer."), 400

    connection = None
    cursor = None
    doctor_id = session.get("profile_id")
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)
        layout = _doctor_profile_layout(cursor)
        if layout["name"] is None:
            raise RuntimeError("The doctors table has no editable doctor name column.")
        current_profile = _read_doctor_profile(cursor, doctor_id, layout)
        if current_profile is None:
            return jsonify(error="Doctor profile information could not be found."), 404

        updates = [
            f"`{layout['name']}` = %s",
            f"`{layout['qualification']}` = %s",
            f"`{layout['contact_no']}` = %s",
            f"`{layout['address']}` = %s",
            f"`{layout['department']}` = %s",
        ]
        values = [
            form_data["name"] or None,
            form_data["qualification"] or None,
            form_data["contact_no"] or None,
            form_data["address"] or None,
            form_data["department"] or None,
        ]

        values.append(doctor_id)
        cursor.execute(
            "UPDATE doctors SET "
            + ", ".join(updates)
            + " WHERE doctor_id = %s",
            tuple(values),
        )
        connection.commit()
        doctor_profile = _read_doctor_profile(cursor, doctor_id, layout)
        if doctor_profile is None:
            app.logger.error("Updated doctor profile could not be reloaded for the authenticated account.")
            return jsonify(error="The saved doctor profile could not be reloaded."), 500
        return jsonify(profile=doctor_profile)
    except RuntimeError as error:
        app.logger.warning("Doctor profile schema is unavailable: %s", error)
        return jsonify(error="Doctor profile fields are unavailable in the current database schema."), 503
    except mysql.connector.Error:
        if connection is not None:
            connection.rollback()
        app.logger.exception("Doctor profile update failed.")
        return jsonify(error="Doctor profile changes could not be saved."), 503
    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        if not _csrf_is_valid():
            flash("This form expired. Please try again.", "error")
            return render_template("Admin/login.html"), 400

        admin_id = request.form.get("admin_id", "").strip().upper()
        password = request.form.get("password", "")
        if not admin_id or not password:
            flash("Enter your Admin ID and password.", "error")
            return render_template("Admin/login.html")

        connection = None
        cursor = None
        try:
            connection = get_db_connection()
            cursor = connection.cursor(dictionary=True)
            cursor.execute(
                """
                SELECT a.admin_id, u.user_id, u.role_name, u.password_hash
                FROM admins AS a
                JOIN users AS u ON u.user_id = a.user_id
                WHERE a.admin_id = %s
                  AND LOWER(TRIM(u.role_name)) = 'admin'
                """,
                (admin_id,),
            )
            user = cursor.fetchone()
            if user and _password_matches(user["password_hash"], password):
                session.clear()
                session.permanent = True
                session["user_id"] = user["user_id"]
                session["profile_id"] = user["admin_id"]
                session["role"] = "Admin"
                return redirect(url_for("admin_dashboard"))

            flash("Invalid Admin ID or password.", "error")
        except RuntimeError as error:
            app.logger.warning("Admin login database is not configured: %s", error)
            flash("Login is temporarily unavailable. Please try again later.", "error")
        except mysql.connector.Error:
            app.logger.exception("Admin login query failed.")
            flash("Login is temporarily unavailable. Please try again later.", "error")
        finally:
            if cursor is not None:
                cursor.close()
            if connection is not None:
                connection.close()

    return render_template("Admin/login.html")


from admin_panel import register_admin_routes
register_admin_routes(app, get_db_connection, _role_required)


@app.route("/logout", methods=["POST"])
def logout():
    if not _csrf_is_valid():
        flash("This form expired. Please try again.", "error")
        return redirect(url_for("home"))

    patient_logout = session.get("role") == "Patient"
    session.clear()
    flash("You have been signed out.", "success")
    if patient_logout:
        return redirect(url_for("patient_login"))
    return redirect(url_for("home"))


if __name__ == "__main__":
    app.run(debug=True)
