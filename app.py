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
        app.logger.warning("Database connection test not configured: %s", error)
        return jsonify(status="error", message=str(error)), 503
    except mysql.connector.Error:
        app.logger.exception("Database connection test failed.")
        return (
            jsonify(
                status="error",
                message="Could not connect. Check the local MySQL service and credentials.",
            ),
            503,
        )

    return jsonify(status="ok", message="Connected to the anukrama database.")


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
            estimated_wait_minutes = patients_ahead * 15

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
    return render_template(
        "Doctor/dashboard.html",
        profile_id=session.get("profile_id"),
        doctor_name=session.get("doctor_name", "Dr. Kiran"),
    )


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


@app.route("/admin/dashboard")
@_role_required("Admin")
def admin_dashboard():
    search_query = request.args.get("q", "").strip()
    selected_id = request.args.get("patient", "").strip().upper()
    if len(search_query) > 100 or len(selected_id) > 32:
        flash("Search text is too long.", "error")
        return redirect(url_for("admin_dashboard"))

    connection = None
    cursor = None
    try:
        connection = get_db_connection()
        cursor = connection.cursor(dictionary=True)
        select_columns = """
            patient_id, full_name, '' AS email, phone, date_of_birth,
            gender, address, district, pincode, guardian_name, guardian_phone
        """
        if search_query:
            search_pattern = "%" + search_query + "%"
            cursor.execute(
                f"""
                SELECT {select_columns}
                FROM patients
                WHERE patient_id LIKE %s
                   OR full_name LIKE %s
                   OR phone LIKE %s
                   OR district LIKE %s
                   OR pincode LIKE %s
                   OR guardian_name LIKE %s
                   OR guardian_phone LIKE %s
                ORDER BY full_name, patient_id
                """,
                (search_pattern,) * 7,
            )
        else:
            cursor.execute(
                f"""
                SELECT {select_columns}
                FROM patients
                ORDER BY full_name, patient_id
                LIMIT 250
                """
            )
        patients = cursor.fetchall()

        selected_patient = None
        if selected_id:
            cursor.execute(
                f"SELECT {select_columns} FROM patients WHERE patient_id = %s",
                (selected_id,),
            )
            selected_patient = cursor.fetchone()
            if selected_patient is None:
                flash("No patient was found with that Patient ID.", "error")

        return render_template(
            "Admin/dashboard.html",
            admin_id=session.get("profile_id"),
            patients=patients,
            selected_patient=selected_patient,
            search_query=search_query,
        )
    except RuntimeError as error:
        app.logger.warning("Admin patient list database is not configured: %s", error)
        flash("Patient records are temporarily unavailable. Please try again later.", "error")
        return render_template(
            "Admin/dashboard.html",
            admin_id=session.get("profile_id"),
            patients=[],
            selected_patient=None,
            search_query=search_query,
        ), 503
    except mysql.connector.Error:
        app.logger.exception("Admin patient list query failed.")
        flash("Patient records are temporarily unavailable. Please try again later.", "error")
        return render_template(
            "Admin/dashboard.html",
            admin_id=session.get("profile_id"),
            patients=[],
            selected_patient=None,
            search_query=search_query,
        ), 503
    finally:
        if cursor is not None:
            cursor.close()
        if connection is not None:
            connection.close()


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
