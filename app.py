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

PHONE_PATTERN = re.compile(r"^[0-9]{7,15}$")
PINCODE_PATTERN = re.compile(r"^[0-9]{6}$")
PATIENT_ID_LOCK_NAME = "anukrama_patient_id_sequence"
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


def _next_patient_id(cursor):
    cursor.execute(
        """
        SELECT COALESCE(
            MAX(CAST(SUBSTRING(patient_id, 2) AS UNSIGNED)),
            0
        ) AS last_number
        FROM patients
        WHERE patient_id REGEXP '^P[0-9]+$'
        """
    )
    last_number = cursor.fetchone()["last_number"] or 0
    return f"P{int(last_number) + 1:03d}"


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
        "phone": request.form.get("phone", "").strip(),
        "address": request.form.get("address", "").strip(),
        "district": request.form.get("district", "").strip(),
        "pincode": request.form.get("pincode", "").strip(),
        "guardian_name": request.form.get("guardian_name", "").strip(),
        "guardian_phone": request.form.get("guardian_phone", "").strip(),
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
        errors.append("Enter a phone number containing 7 to 15 digits.")

    if not form_data["address"] or len(form_data["address"]) > 150:
        errors.append("Enter a complete address of no more than 150 characters.")

    if not form_data["district"] or len(form_data["district"]) > 100:
        errors.append("Enter a district of no more than 100 characters.")

    if not PINCODE_PATTERN.fullmatch(form_data["pincode"]):
        errors.append("Enter a valid 6-digit PIN code.")

    if not form_data["guardian_name"] or len(form_data["guardian_name"]) > 100:
        errors.append("Enter a guardian name of no more than 100 characters.")

    if not PHONE_PATTERN.fullmatch(form_data["guardian_phone"]):
        errors.append("Enter a guardian phone number containing 7 to 15 digits.")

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
        cursor.execute(
            "SELECT GET_LOCK(%s, %s) AS lock_acquired",
            (PATIENT_ID_LOCK_NAME, 10),
        )
        lock_result = cursor.fetchone()
        if lock_result is None or lock_result["lock_acquired"] != 1:
            raise PatientIdGenerationError(
                "A Patient ID is currently being assigned. Please try again."
            )

        cursor.execute(
            """
            SELECT patient_id, phone
            FROM patients
            WHERE phone = %s
            LIMIT 1
            """,
            (form_data["phone"],),
        )
        existing_contact = cursor.fetchone()
        if existing_contact is not None:
            connection.rollback()
            flash("This phone number is already registered.", "error")
            return _render_registration(form_data, age)

        patient_id = _next_patient_id(cursor)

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
                gender, phone, address, district, pin_code,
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
        flash(
            "Your registration was successful! "
            f"Your Patient ID is {patient_id}. "
            "Please save your Patient ID for future login.",
            "success",
        )
        return redirect(url_for("patient_login"))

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
            "The Patient ID or phone number is already in use. "
            "Please verify your details and try again.",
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
        app.logger.exception("Patient registration failed.")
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
                       p.gender, u.user_id, u.role_name, u.password_hash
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
    return render_template(
        "Patient/dashboard.html",
        profile_id=session.get("profile_id"),
        patient_name=session.get("patient_name"),
        patient_phone=session.get("patient_phone"),
        patient_email=session.get("patient_email"),
        patient_date_of_birth=session.get("patient_date_of_birth"),
        patient_gender=session.get("patient_gender"),
    )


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
            gender, address, district, pin_code, guardian_name, guardian_phone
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
                   OR pin_code LIKE %s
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

    session.clear()
    flash("You have been signed out.", "success")
    return redirect(url_for("home"))


if __name__ == "__main__":
    app.run(debug=True)
