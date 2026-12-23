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
PATIENT_ROLES = {
    1: "patient",
    2: "doctor",
    3: "receptionist",
    4: "admin",
}


class PatientIdConfigurationError(Exception):
    """Raised when the configured patient ID sequence is not ready to use."""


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

    return {"csrf_token": csrf_token}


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
                login_endpoint = (
                    "patient_login" if role_name == "Patient" else "doctor_login"
                )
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


def _reserve_patient_id(cursor):
    cursor.execute(
        """
        SELECT setting_id, id_prefix, starting_number,
               next_number, number_of_digits
        FROM patient_id_settings
        WHERE setting_id = %s
        FOR UPDATE
        """,
        (1,),
    )
    settings = cursor.fetchone()

    if settings is None:
        raise PatientIdConfigurationError(
            "Patient ID settings are missing. Ask an administrator to configure them."
        )

    if (
        settings["id_prefix"] != "P"
        or settings["starting_number"] != 1
        or settings["next_number"] is None
        or settings["next_number"] < 2
        or settings["number_of_digits"] != 3
    ):
        raise PatientIdConfigurationError(
            "Patient ID settings must use prefix P, 3 digits, and next number 2 or higher."
        )

    patient_id = (
        settings["id_prefix"]
        + str(settings["next_number"]).zfill(settings["number_of_digits"])
    )
    cursor.execute(
        "SELECT 1 FROM patients WHERE patient_id = %s LIMIT 1",
        (patient_id,),
    )
    if cursor.fetchone() is not None:
        raise PatientIdConfigurationError(
            "The next Patient ID is already in use. Ask an administrator to review the ID settings."
        )

    return settings["setting_id"], settings["next_number"], patient_id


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

    if form_data["gender"] not in {"Male", "Female", "Other"}:
        errors.append("Select a valid gender.")

    if not PHONE_PATTERN.fullmatch(form_data["phone"]):
        errors.append("Enter a phone number containing 7 to 15 digits.")

    if not form_data["address"] or len(form_data["address"]) > 150:
        errors.append("Enter a complete address of no more than 150 characters.")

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

        setting_id, next_number, patient_id = _reserve_patient_id(cursor)

        cursor.execute(
            """
            SELECT patient_id
            FROM patients
            WHERE LOWER(TRIM(full_name)) = LOWER(%s)
              AND date_of_birth = %s
            LIMIT 1
            """,
            (form_data["full_name"], date_of_birth),
        )
        if cursor.fetchone() is not None:
            connection.rollback()
            flash(
                "A patient with this name and date of birth may already be registered. "
                "Please contact reception to verify before creating another account.",
                "error",
            )
            return _render_registration(form_data, age)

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
                gender, phone, address, guardian_name, guardian_phone
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                patient_id,
                user_id,
                form_data["full_name"],
                date_of_birth,
                form_data["gender"],
                form_data["phone"],
                form_data["address"],
                form_data["guardian_name"],
                form_data["guardian_phone"],
            ),
        )

        cursor.execute(
            """
            UPDATE patient_id_settings
            SET next_number = %s
            WHERE setting_id = %s
            """,
            (next_number + 1, setting_id),
        )
        if cursor.rowcount != 1:
            raise PatientIdConfigurationError(
                "Patient ID settings could not be updated."
            )

        connection.commit()
        flash(
            f"Registration successful. Your Patient ID is {patient_id}. "
            "Your registered phone number is your initial password.",
            "success",
        )
        return redirect(url_for("patient_login"))

    except PatientIdConfigurationError as error:
        if connection is not None:
            connection.rollback()
        app.logger.warning("Patient ID configuration problem: %s", error)
        flash(str(error), "error")
        return _render_registration(form_data, age)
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

        patient_id = request.form.get("patient_id", "").strip().upper()
        password = request.form.get("password", "")

        if not patient_id or not password:
            flash("Enter your Patient ID and password.", "error")
            return render_template("Patient/login.html")

        connection = None
        cursor = None
        try:
            connection = get_db_connection()
            cursor = connection.cursor(dictionary=True)
            cursor.execute(
                """
                SELECT p.patient_id, u.user_id, u.role_name, u.password_hash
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
                session["role"] = "Patient"
                return redirect(url_for("patient_dashboard"))

            flash("Invalid Patient ID or password.", "error")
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
    )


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
