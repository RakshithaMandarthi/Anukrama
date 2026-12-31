"""ANUKRAMA Admin Panel routes and schema-aware database helpers.

Registered onto the existing Flask application from app.py without creating
a new Flask app or modifying existing database credentials/schema.

Excluded by design: Reports and Feedback modules.
Settings is strictly a navigation-only placeholder page.
"""

import hmac
import math
import re
from datetime import date, datetime, timedelta

import mysql.connector
from flask import (
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import generate_password_hash

PHONE_PATTERN = re.compile(r"^[6-9][0-9]{9}$")
PINCODE_PATTERN = re.compile(r"^[1-9][0-9]{5}$")
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

TOKEN_STATUS_OPTIONS = (
    ("waiting", "Waiting"),
    ("called", "Called"),
    ("in_consultation", "In Progress"),
    ("completed", "Completed"),
    ("skipped", "Skipped"),
    ("cancelled", "Cancelled"),
)
TOKEN_STATUS_MAP = dict(TOKEN_STATUS_OPTIONS)

# Mapping of friendly Appointment status labels to DB token status values
APPOINTMENT_STATUS_BADGE = {
    "scheduled": "info",
    "confirmed": "info",
    "waiting": "warning",
    "called": "info",
    "in_consultation": "royal",
    "in progress": "royal",
    "completed": "success",
    "skipped": "neutral",
    "cancelled": "danger",
}

DOCTOR_NAME_CANDIDATES = ("doctor_name", "full_name", "name")
DOCTOR_OPTIONAL_COLUMN_CANDIDATES = {
    "experience": ("experience_years",),
    "phone": ("contact_no",),
}
DOCTOR_AVAIL_CANDIDATES = ("is_available", "available", "availability_status")
DOCTOR_STATUS_CANDIDATES = ("account_status", "status", "is_active")
RECEP_NAME_CANDIDATES = ("full_name", "receptionist_name", "employee_name", "name")
RECEP_STATUS_CANDIDATES = ("account_status", "status", "is_active")
ADMIN_NAME_CANDIDATES = ("full_name", "admin_name", "name")
DEPT_STATUS_CANDIDATES = ("status", "is_active")


def _first_col(cols, candidates):
    return next((c for c in candidates if c in cols), None)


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


def _age_from_dob(dob):
    if not dob:
        return None
    if isinstance(dob, str):
        try:
            dob = date.fromisoformat(dob)
        except ValueError:
            return None
    today = date.today()
    return today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))


def _csrf_valid():
    expected = session.get("_csrf_token", "")
    submitted = request.form.get("_csrf_token") or request.headers.get("X-CSRF-Token", "")
    return bool(expected) and bool(submitted) and hmac.compare_digest(expected, submitted)


def _open_db(get_db_connection, app):
    """Attempt to open a DB connection using the existing db.py configuration."""
    try:
        conn = get_db_connection()
        return conn, conn.cursor(dictionary=True), None
    except RuntimeError as error:
        app.logger.warning("Admin DB not configured: %s", error)
        return None, None, str(error)
    except mysql.connector.Error as error:
        app.logger.warning("Admin DB connection failed: %s", error)
        return (
            None,
            None,
            "Could not connect to MySQL using the existing configuration in db.py.",
        )


def _close_db(conn, cursor):
    if cursor is not None:
        try:
            cursor.close()
        except Exception:
            pass
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass


def _token_prefix(cursor):
    if not _table_exists(cursor, "queue_settings"):
        return "T-"
    cursor.execute("SELECT token_prefix FROM queue_settings WHERE setting_id = 1 LIMIT 1")
    row = cursor.fetchone()
    prefix = (row or {}).get("token_prefix")
    return prefix.strip() if isinstance(prefix, str) and prefix.strip() else "T-"


def _format_token(prefix, token_id):
    return f"{prefix}{str(token_id).zfill(3)}"


def _get_admin_header_info(cursor):
    admin_id = session.get("profile_id")
    user_id = session.get("user_id")
    info = {
        "admin_id": admin_id,
        "admin_display_name": admin_id or "Administrator",
        "admin_profile_photo": None,
        "unread_notifications_count": 0,
    }
    if cursor is None or not admin_id:
        return info
    try:
        if _table_exists(cursor, "admins"):
            cols = _table_columns(cursor, "admins")
            name_col = _first_col(cols, ADMIN_NAME_CANDIDATES)
            photo_col = "profile_photo" if "profile_photo" in cols else None
            select_parts = ["admin_id"]
            if name_col:
                select_parts.append(f"`{name_col}` AS display_name")
            if photo_col:
                select_parts.append(f"`{photo_col}` AS profile_photo")
            sql = f"SELECT {', '.join(select_parts)} FROM admins WHERE admin_id = %s"
            params = [admin_id]
            if "user_id" in cols and user_id is not None:
                sql += " AND user_id = %s"
                params.append(user_id)
            sql += " LIMIT 1"
            cursor.execute(sql, tuple(params))
            row = cursor.fetchone()
            if row:
                if row.get("display_name"):
                    info["admin_display_name"] = row["display_name"]
                if row.get("profile_photo"):
                    info["admin_profile_photo"] = row["profile_photo"]
        notifs = _fetch_notifications(cursor, limit=25)
        info["unread_notifications_count"] = sum(1 for n in notifs if not n["is_read"])
    except mysql.connector.Error:
        pass
    return info


def _read_notification_ids():
    return set(session.get("admin_read_notif_ids", []))


def _save_read_notification_ids(ids):
    # Keep session cookie bounded
    session["admin_read_notif_ids"] = sorted(ids)[-200:]


def _fetch_notifications(cursor, limit=40):
    """Return real system events from MySQL (never fake notifications)."""
    if cursor is None:
        return []
    read_ids = _read_notification_ids()
    items = []

    if _table_exists(cursor, "notifications"):
        cols = _table_columns(cursor, "notifications")
        id_col = _first_col(cols, ("notification_id", "id"))
        title_col = _first_col(cols, ("title", "notification_type", "type"))
        msg_col = _first_col(cols, ("message", "body", "description"))
        ts_col = _first_col(cols, ("created_at", "timestamp"))
        read_col = _first_col(cols, ("is_read", "read_status"))
        if id_col and msg_col:
            parts = [f"`{id_col}` AS nid", f"`{msg_col}` AS msg"]
            parts.append(f"`{title_col}` AS title" if title_col else "'System Notification' AS title")
            parts.append(f"`{ts_col}` AS ts" if ts_col else "NULL AS ts")
            parts.append(f"`{read_col}` AS is_read" if read_col else "0 AS is_read")
            order = f"ORDER BY `{ts_col}` DESC" if ts_col else f"ORDER BY `{id_col}` DESC"
            cursor.execute(f"SELECT {', '.join(parts)} FROM notifications {order} LIMIT %s", (limit,))
            for row in cursor.fetchall():
                nid = f"db-{row['nid']}"
                ts_val = row["ts"]
                items.append({
                    "id": nid,
                    "type": "System Notification",
                    "title": row["title"] or "System Notification",
                    "message": row["msg"] or "",
                    "timestamp": ts_val.strftime("%d %b %Y, %I:%M %p") if hasattr(ts_val, "strftime") else str(ts_val or ""),
                    "sort_key": ts_val.isoformat() if hasattr(ts_val, "isoformat") else "",
                    "is_read": bool(row["is_read"]) or (nid in read_ids),
                    "category": "info",
                })
            return items

    # Derive real events from existing patients/users/tokens tables
    if _table_exists(cursor, "patients") and _table_exists(cursor, "users"):
        cursor.execute(
            """
            SELECT p.patient_id, p.full_name, u.created_at
            FROM patients AS p
            JOIN users AS u ON u.user_id = p.user_id
            ORDER BY u.created_at DESC
            LIMIT 12
            """
        )
        for row in cursor.fetchall():
            nid = f"pat-{row['patient_id']}"
            ts = row.get("created_at")
            items.append({
                "id": nid,
                "type": "New Patient Registration",
                "title": "New Patient Registered",
                "message": f"{row['full_name']} ({row['patient_id']}) registered.",
                "timestamp": ts.strftime("%d %b %Y, %I:%M %p") if hasattr(ts, "strftime") else str(ts or ""),
                "sort_key": ts.isoformat() if hasattr(ts, "isoformat") else "",
                "is_read": nid in read_ids,
                "category": "success",
            })

    if _table_exists(cursor, "tokens") and _table_exists(cursor, "patients"):
        prefix = _token_prefix(cursor)
        dept_join = ""
        dept_select = "'' AS department_name"
        if _table_exists(cursor, "departments"):
            dept_join = "LEFT JOIN departments AS d ON d.department_id = t.department_id"
            dept_select = "COALESCE(d.department_name, '') AS department_name"
        cursor.execute(
            f"""
            SELECT t.token_id, t.status, t.created_at, p.full_name, {dept_select}
            FROM tokens AS t
            LEFT JOIN patients AS p ON p.patient_id = t.patient_id
            {dept_join}
            ORDER BY t.created_at DESC, t.token_id DESC
            LIMIT 18
            """
        )
        for row in cursor.fetchall():
            status = (row.get("status") or "").lower()
            token_label = _format_token(prefix, row["token_id"])
            dept_txt = f" ({row['department_name']})" if row.get("department_name") else ""
            if status == "cancelled":
                n_type, title, cat = "Appointment Cancellation", "Token Cancelled", "danger"
                msg = f"Token {token_label} for {row.get('full_name') or 'patient'}{dept_txt} was cancelled."
            elif status == "in_consultation":
                n_type, title, cat = "Queue Status Update", "Consultation In Progress", "info"
                msg = f"Token {token_label} ({row.get('full_name') or 'patient'}) is now in consultation{dept_txt}."
            elif status == "called":
                n_type, title, cat = "Patient Approaching Queue Turn", "Patient Called", "warning"
                msg = f"Token {token_label} ({row.get('full_name') or 'patient'}) has been called{dept_txt}."
            elif status == "completed":
                n_type, title, cat = "Queue Status Update", "Consultation Completed", "success"
                msg = f"Token {token_label} ({row.get('full_name') or 'patient'}) completed{dept_txt}."
            else:
                n_type, title, cat = "New Appointment Booking", "New Queue Booking", "info"
                msg = f"Token {token_label} booked for {row.get('full_name') or 'patient'}{dept_txt}."
            nid = f"tok-{row['token_id']}-{status}"
            ts = row.get("created_at")
            items.append({
                "id": nid,
                "type": n_type,
                "title": title,
                "message": msg,
                "timestamp": ts.strftime("%d %b %Y, %I:%M %p") if hasattr(ts, "strftime") else str(ts or ""),
                "sort_key": ts.isoformat() if hasattr(ts, "isoformat") else "",
                "is_read": nid in read_ids,
                "category": cat,
            })

    items.sort(key=lambda x: x["sort_key"], reverse=True)
    return items[:limit]


def _render_admin(template_name, active_page, cursor=None, db_error=None, status_code=200, **ctx):
    header_info = _get_admin_header_info(cursor)
    context = {
        "active_page": active_page,
        "db_unavailable": db_error is not None,
        "db_error_message": db_error,
        "age_for_patient": _age_from_dob,
        "status_badge_map": APPOINTMENT_STATUS_BADGE,
        "token_status_map": TOKEN_STATUS_MAP,
        "token_status_options": TOKEN_STATUS_OPTIONS,
        **header_info,
        **ctx,
    }
    return render_template(template_name, **context), status_code


def _doctor_rows(cursor):
    if cursor is None or not _table_exists(cursor, "doctors"):
        return [], set()
    cols = _table_columns(cursor, "doctors")
    name_col = _first_col(cols, DOCTOR_NAME_CANDIDATES)
    avail_col = _first_col(cols, DOCTOR_AVAIL_CANDIDATES)
    status_col = _first_col(cols, DOCTOR_STATUS_CANDIDATES)

    select_parts = ["d.doctor_id", "d.user_id" if "user_id" in cols else "NULL AS user_id"]
    select_parts.append(f"d.`{name_col}` AS doctor_name" if name_col else "d.doctor_id AS doctor_name")
    select_parts.append("d.department_id" if "department_id" in cols else "NULL AS department_id")
    if "department_id" in cols and _table_exists(cursor, "departments"):
        select_parts.append("COALESCE(dep.department_name, '') AS department_name")
        dep_join = "LEFT JOIN departments AS dep ON dep.department_id = d.department_id"
    else:
        select_parts.append("'' AS department_name")
        dep_join = ""
    for opt in (
        "specialization", "qualification", "experience", "phone", "email",
        "gender", "date_of_birth", "consultation_fees", "available_days",
        "available_time", "profile_photo",
    ):
        column = _first_col(
            cols,
            DOCTOR_OPTIONAL_COLUMN_CANDIDATES.get(opt, (opt,)),
        )
        if column:
            select_parts.append(f"d.`{column}` AS `{opt}`")
        else:
            select_parts.append(f"NULL AS `{opt}`")
    select_parts.append(f"d.`{avail_col}` AS availability_raw" if avail_col else "NULL AS availability_raw")
    select_parts.append(f"d.`{status_col}` AS status_raw" if status_col else "NULL AS status_raw")

    cursor.execute(f"SELECT {', '.join(select_parts)} FROM doctors AS d {dep_join} ORDER BY d.doctor_id")
    rows = cursor.fetchall()
    for row in rows:
        raw_avail = row.get("availability_raw")
        if raw_avail in (1, True) or (isinstance(raw_avail, str) and raw_avail.strip().lower() in ("available", "1", "yes", "true")):
            row["availability_label"] = "Available"
        elif raw_avail in (0, False) or (isinstance(raw_avail, str) and raw_avail.strip().lower() in ("unavailable", "on leave", "leave", "0", "no", "false")):
            row["availability_label"] = "On Leave" if isinstance(raw_avail, str) and "leave" in raw_avail.lower() else "Unavailable"
        elif raw_avail:
            row["availability_label"] = str(raw_avail)
        else:
            row["availability_label"] = "Not tracked"

        raw_status = row.get("status_raw")
        if raw_status in (1, True) or (isinstance(raw_status, str) and raw_status.strip().lower() in ("active", "1", "true")):
            row["status_label"] = "Active"
        elif raw_status in (0, False) or (isinstance(raw_status, str) and raw_status.strip().lower() in ("inactive", "0", "false", "disabled")):
            row["status_label"] = "Inactive"
        elif raw_status:
            row["status_label"] = str(raw_status)
        else:
            row["status_label"] = "Active"
    return rows, cols


def _department_rows(cursor):
    if cursor is None or not _table_exists(cursor, "departments"):
        return [], set()
    cols = _table_columns(cursor, "departments")
    status_col = _first_col(cols, DEPT_STATUS_CANDIDATES)
    select_parts = ["d.department_id", "d.department_name"]
    select_parts.append("d.description" if "description" in cols else "NULL AS description")
    select_parts.append("d.icon" if "icon" in cols else "NULL AS icon")
    select_parts.append(f"d.`{status_col}` AS status_raw" if status_col else "NULL AS status_raw")
    cursor.execute(f"SELECT {', '.join(select_parts)} FROM departments AS d ORDER BY d.department_name")
    rows = cursor.fetchall()

    doc_counts = {}
    if _table_exists(cursor, "doctors") and "department_id" in _table_columns(cursor, "doctors"):
        cursor.execute("SELECT department_id, COUNT(*) AS cnt FROM doctors GROUP BY department_id")
        doc_counts = {r["department_id"]: r["cnt"] for r in cursor.fetchall()}

    pat_counts = {}
    appt_counts = {}
    if _table_exists(cursor, "tokens"):
        cursor.execute("SELECT department_id, COUNT(DISTINCT patient_id) AS pat_cnt, COUNT(*) AS appt_cnt FROM tokens GROUP BY department_id")
        for r in cursor.fetchall():
            pat_counts[r["department_id"]] = r["pat_cnt"]
            appt_counts[r["department_id"]] = r["appt_cnt"]

    for row in rows:
        did = row["department_id"]
        row["doctor_count"] = doc_counts.get(did, 0)
        row["patient_count"] = pat_counts.get(did, 0)
        row["appointment_count"] = appt_counts.get(did, 0)
        raw_st = row.get("status_raw")
        if raw_st in (0, False) or (isinstance(raw_st, str) and raw_st.strip().lower() in ("inactive", "0", "false")):
            row["status_label"] = "Inactive"
        else:
            row["status_label"] = "Active"
    return rows, cols


def _build_analytics(cursor, period="weekly"):
    """Build real bar-chart series from tokens.created_at (zero fabricated numbers)."""
    if cursor is None or not _table_exists(cursor, "tokens"):
        return []
    today = date.today()
    labels_and_counts = []
    if period == "yearly":
        year = today.year
        cursor.execute(
            """
            SELECT MONTH(created_at) AS bucket, COUNT(*) AS cnt
            FROM tokens
            WHERE YEAR(created_at) = %s
            GROUP BY MONTH(created_at)
            """,
            (year,),
        )
        counts = {r["bucket"]: r["cnt"] for r in cursor.fetchall()}
        months = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
        for idx, name in enumerate(months, start=1):
            labels_and_counts.append((name, counts.get(idx, 0)))
    elif period == "monthly":
        start = today - timedelta(days=29)
        cursor.execute(
            """
            SELECT DATE(created_at) AS bucket, COUNT(*) AS cnt
            FROM tokens
            WHERE created_at >= %s AND created_at < %s
            GROUP BY DATE(created_at)
            """,
            (start, today + timedelta(days=1)),
        )
        counts = {r["bucket"]: r["cnt"] for r in cursor.fetchall()}
        # Group into 6 five-day buckets for clean visual bars
        for i in range(6):
            b_start = start + timedelta(days=i * 5)
            b_end = min(b_start + timedelta(days=4), today)
            total = sum(counts.get(b_start + timedelta(days=d), 0) for d in range((b_end - b_start).days + 1))
            labels_and_counts.append((b_start.strftime("%d %b"), total))
    else:
        start = today - timedelta(days=6)
        cursor.execute(
            """
            SELECT DATE(created_at) AS bucket, COUNT(*) AS cnt
            FROM tokens
            WHERE created_at >= %s AND created_at < %s
            GROUP BY DATE(created_at)
            """,
            (start, today + timedelta(days=1)),
        )
        counts = {r["bucket"]: r["cnt"] for r in cursor.fetchall()}
        for i in range(7):
            d = start + timedelta(days=i)
            labels_and_counts.append((d.strftime("%a %d"), counts.get(d, 0)))

    max_val = max((c for _, c in labels_and_counts), default=0)
    return [
        {"label": lbl, "count": cnt, "pct": round((cnt / max_val) * 100) if max_val > 0 else 0}
        for lbl, cnt in labels_and_counts
    ]


def _build_queue_monitor_data(cursor):
    """Build live department-wise queue summary and rows from MySQL tokens."""
    if cursor is None or not _table_exists(cursor, "tokens"):
        return [], {}
    prefix = _token_prefix(cursor)
    depts, _ = _department_rows(cursor)
    doc_cols = _table_columns(cursor, "doctors") if _table_exists(cursor, "doctors") else set()
    doc_name_col = _first_col(doc_cols, DOCTOR_NAME_CANDIDATES)
    doc_expr = f"COALESCE(doc.`{doc_name_col}`, t.doctor_id)" if doc_name_col else "COALESCE(t.doctor_id, '—')"

    cursor.execute(
        f"""
        SELECT t.token_id, t.patient_id, t.doctor_id, t.department_id,
               t.status, t.created_at,
               COALESCE(p.full_name, t.patient_id) AS patient_name,
               COALESCE(dep.department_name, 'Unassigned') AS department_name,
               {doc_expr} AS doctor_name
        FROM tokens AS t
        LEFT JOIN patients AS p ON p.patient_id = t.patient_id
        LEFT JOIN departments AS dep ON dep.department_id = t.department_id
        LEFT JOIN doctors AS doc ON doc.doctor_id = t.doctor_id
        WHERE t.created_at >= CURDATE()
          AND t.created_at < CURDATE() + INTERVAL 1 DAY
        ORDER BY t.token_id ASC
        """
    )
    rows = cursor.fetchall()
    now = datetime.now()
    grouped = {}
    for row in rows:
        dept_id = row["department_id"]
        created_at = row.get("created_at")
        wait_min = None
        if created_at and row["status"] in ("waiting", "called", "in_consultation"):
            wait_min = max(0, int((now - created_at).total_seconds() // 60))
        item = {
            "token_id": row["token_id"],
            "token_label": _format_token(prefix, row["token_id"]),
            "patient_id": row["patient_id"],
            "patient_name": row["patient_name"],
            "doctor_id": row["doctor_id"],
            "doctor_name": row["doctor_name"],
            "department_id": dept_id,
            "department_name": row["department_name"],
            "status": row["status"],
            "status_label": TOKEN_STATUS_MAP.get(row["status"], row["status"]),
            "waiting_minutes": wait_min,
            "created_at": created_at.strftime("%I:%M %p") if hasattr(created_at, "strftime") else "—",
        }
        grouped.setdefault(dept_id, []).append(item)

    cards = []
    for dept in depts:
        did = dept["department_id"]
        d_rows = grouped.get(did, [])
        waiting = [r for r in d_rows if r["status"] == "waiting"]
        serving = [r for r in d_rows if r["status"] == "in_consultation"]
        called = [r for r in d_rows if r["status"] == "called"]
        wait_vals = [r["waiting_minutes"] for r in waiting if r["waiting_minutes"] is not None]
        avg_wait = round(sum(wait_vals) / len(wait_vals)) if wait_vals else 0
        next_tok = called[0]["token_label"] if called else (waiting[0]["token_label"] if waiting else "—")
        cards.append({
            "department_id": did,
            "department_name": dept["department_name"],
            "waiting_count": len(waiting),
            "avg_wait_minutes": avg_wait,
            "currently_serving": serving[0]["token_label"] if serving else "—",
            "next_token": next_tok,
            "rows": d_rows,
        })
    return cards, grouped


def register_admin_routes(app, get_db_connection, role_required):
    """Register all ANUKRAMA Admin Panel routes on the existing Flask app."""

    # ==================== 1. DASHBOARD ====================
    @app.route("/admin/dashboard")
    @role_required("Admin")
    def admin_dashboard():
        period = request.args.get("period", "weekly").lower()
        if period not in ("weekly", "monthly", "yearly"):
            period = "weekly"

        conn, cursor, db_err = _open_db(get_db_connection, app)
        stats = {"total_patients": 0, "total_doctors": 0, "total_bookings": 0, "waiting_patients": 0}
        today_summary = {"total": 0, "waiting": 0, "in_progress": 0, "completed": 0, "cancelled": 0}
        departments = []
        recent_appointments = []
        recent_patients = []
        recent_notifications = []
        analytics = []
        header_info = {}
        try:
            if cursor is not None:
                if _table_exists(cursor, "patients"):
                    cursor.execute("SELECT COUNT(*) AS c FROM patients")
                    stats["total_patients"] = cursor.fetchone()["c"]
                    cursor.execute(
                        """
                        SELECT p.patient_id, p.full_name, p.phone, u.created_at
                        FROM patients AS p
                        LEFT JOIN users AS u ON u.user_id = p.user_id
                        ORDER BY u.created_at DESC, p.patient_id DESC
                        LIMIT 6
                        """
                    )
                    recent_patients = cursor.fetchall()

                if _table_exists(cursor, "doctors"):
                    cursor.execute("SELECT COUNT(*) AS c FROM doctors")
                    stats["total_doctors"] = cursor.fetchone()["c"]

                departments, _ = _department_rows(cursor)

                if _table_exists(cursor, "tokens"):
                    prefix = _token_prefix(cursor)
                    cursor.execute("SELECT COUNT(*) AS c FROM tokens")
                    stats["total_bookings"] = cursor.fetchone()["c"]
                    cursor.execute(
                        """
                        SELECT COUNT(*) AS c FROM tokens
                        WHERE status = 'waiting'
                          AND created_at >= CURDATE()
                          AND created_at < CURDATE() + INTERVAL 1 DAY
                        """
                    )
                    stats["waiting_patients"] = cursor.fetchone()["c"]

                    cursor.execute(
                        """
                        SELECT status, COUNT(*) AS cnt
                        FROM tokens
                        WHERE created_at >= CURDATE()
                          AND created_at < CURDATE() + INTERVAL 1 DAY
                        GROUP BY status
                        """
                    )
                    for r in cursor.fetchall():
                        st = r["status"]
                        cnt = r["cnt"]
                        today_summary["total"] += cnt
                        if st == "waiting":
                            today_summary["waiting"] += cnt
                        elif st in ("called", "in_consultation"):
                            today_summary["in_progress"] += cnt
                        elif st == "completed":
                            today_summary["completed"] += cnt
                        elif st == "cancelled":
                            today_summary["cancelled"] += cnt

                    doc_cols = _table_columns(cursor, "doctors") if _table_exists(cursor, "doctors") else set()
                    doc_name_col = _first_col(doc_cols, DOCTOR_NAME_CANDIDATES)
                    doc_expr = f"COALESCE(doc.`{doc_name_col}`, t.doctor_id)" if doc_name_col else "COALESCE(t.doctor_id, '—')"
                    cursor.execute(
                        f"""
                        SELECT t.token_id, t.patient_id, t.status, t.created_at,
                               COALESCE(p.full_name, t.patient_id) AS patient_name,
                               COALESCE(dep.department_name, '—') AS department_name,
                               {doc_expr} AS doctor_name
                        FROM tokens AS t
                        LEFT JOIN patients AS p ON p.patient_id = t.patient_id
                        LEFT JOIN departments AS dep ON dep.department_id = t.department_id
                        LEFT JOIN doctors AS doc ON doc.doctor_id = t.doctor_id
                        ORDER BY t.created_at DESC, t.token_id DESC
                        LIMIT 6
                        """
                    )
                    for r in cursor.fetchall():
                        r["token_label"] = _format_token(prefix, r["token_id"])
                        r["status_label"] = TOKEN_STATUS_MAP.get(r["status"], r["status"])
                        recent_appointments.append(r)

                analytics = _build_analytics(cursor, period)
                recent_notifications = _fetch_notifications(cursor, limit=6)
                header_info = _get_admin_header_info(cursor)
        except mysql.connector.Error:
            app.logger.exception("Admin dashboard query failed.")
            db_err = "Dashboard records could not be loaded from the database."
        finally:
            _close_db(conn, cursor)

        return _render_admin(
            "Admin/dashboard.html",
            "dashboard",
            cursor=None,
            db_error=db_err,
            admin_id=header_info.get("admin_id") or session.get("profile_id"),
            admin_display_name=header_info.get("admin_display_name") or session.get("profile_id") or "Administrator",
            admin_profile_photo=header_info.get("admin_profile_photo"),
            stats=stats,
            today_summary=today_summary,
            departments=departments,
            recent_appointments=recent_appointments,
            recent_patients=recent_patients,
            recent_notifications=recent_notifications,
            analytics=analytics,
            period=period,
        )

    # ==================== 2. MANAGE PATIENTS ====================
    @app.route("/admin/patients")
    @role_required("Admin")
    def admin_patients():
        q = request.args.get("q", "").strip()
        gender = request.args.get("gender", "").strip()
        dept_filter = request.args.get("department", "").strip()
        reg_date = request.args.get("reg_date", "").strip()
        selected_id = request.args.get("patient", "").strip().upper()
        try:
            page = max(1, int(request.args.get("page", 1)))
        except ValueError:
            page = 1
        per_page = 15

        conn, cursor, db_err = _open_db(get_db_connection, app)
        stats = {"total": 0, "new_today": 0, "active": 0}
        patients = []
        total_rows = 0
        total_pages = 1
        departments = []
        selected_patient = None
        patient_history = []
        has_email = False

        try:
            if cursor is not None and _table_exists(cursor, "patients"):
                p_cols = _table_columns(cursor, "patients")
                has_email = "email" in p_cols
                departments, _ = _department_rows(cursor)

                cursor.execute("SELECT COUNT(*) AS c FROM patients")
                stats["total"] = cursor.fetchone()["c"]
                stats["active"] = stats["total"]
                if _table_exists(cursor, "users"):
                    cursor.execute(
                        """
                        SELECT COUNT(*) AS c
                        FROM patients AS p
                        JOIN users AS u ON u.user_id = p.user_id
                        WHERE DATE(u.created_at) = CURDATE()
                        """
                    )
                    stats["new_today"] = cursor.fetchone()["c"]

                where = []
                params = []
                if q:
                    pat = f"%{q}%"
                    sub = ["p.patient_id LIKE %s", "p.full_name LIKE %s", "p.phone LIKE %s"]
                    params.extend([pat, pat, pat])
                    if has_email:
                        sub.append("p.email LIKE %s")
                        params.append(pat)
                    where.append("(" + " OR ".join(sub) + ")")
                if gender in ("Male", "Female", "Other"):
                    where.append("p.gender = %s")
                    params.append(gender)
                if reg_date:
                    try:
                        date.fromisoformat(reg_date)
                        where.append("DATE(u.created_at) = %s")
                        params.append(reg_date)
                    except ValueError:
                        reg_date = ""
                if dept_filter and dept_filter.isdigit() and _table_exists(cursor, "tokens"):
                    where.append(
                        "EXISTS (SELECT 1 FROM tokens AS tf WHERE tf.patient_id = p.patient_id AND tf.department_id = %s)"
                    )
                    params.append(int(dept_filter))

                where_sql = (" WHERE " + " AND ".join(where)) if where else ""
                cursor.execute(
                    f"""
                    SELECT COUNT(*) AS c
                    FROM patients AS p
                    LEFT JOIN users AS u ON u.user_id = p.user_id
                    {where_sql}
                    """,
                    tuple(params),
                )
                total_rows = cursor.fetchone()["c"]
                total_pages = max(1, math.ceil(total_rows / per_page))
                page = min(page, total_pages)
                offset = (page - 1) * per_page

                email_expr = "p.email" if has_email else "NULL AS email"
                dept_expr = "'' AS department_name"
                doc_expr = "'' AS doctor_name"
                if _table_exists(cursor, "tokens"):
                    dept_expr = (
                        "(SELECT d2.department_name FROM tokens AS t2 "
                        "LEFT JOIN departments AS d2 ON d2.department_id = t2.department_id "
                        "WHERE t2.patient_id = p.patient_id ORDER BY t2.token_id DESC LIMIT 1) AS department_name"
                    )
                    doc_cols = _table_columns(cursor, "doctors") if _table_exists(cursor, "doctors") else set()
                    dname_col = _first_col(doc_cols, DOCTOR_NAME_CANDIDATES)
                    dlabel = f"COALESCE(doc2.`{dname_col}`, doc2.doctor_id)" if dname_col else "doc2.doctor_id"
                    doc_expr = (
                        f"(SELECT {dlabel} FROM tokens AS t3 "
                        "LEFT JOIN doctors AS doc2 ON doc2.doctor_id = t3.doctor_id "
                        "WHERE t3.patient_id = p.patient_id ORDER BY t3.token_id DESC LIMIT 1) AS doctor_name"
                    )

                cursor.execute(
                    f"""
                    SELECT p.patient_id, p.full_name, p.date_of_birth, p.gender, p.phone,
                           {email_expr}, p.address, p.district, p.pincode,
                           p.guardian_name, p.guardian_phone, u.created_at AS registration_date,
                           {dept_expr}, {doc_expr}
                    FROM patients AS p
                    LEFT JOIN users AS u ON u.user_id = p.user_id
                    {where_sql}
                    ORDER BY u.created_at DESC, p.patient_id DESC
                    LIMIT %s OFFSET %s
                    """,
                    tuple(params) + (per_page, offset),
                )
                patients = cursor.fetchall()

                if selected_id:
                    cursor.execute(
                        f"""
                        SELECT p.patient_id, p.user_id, p.full_name, p.date_of_birth, p.gender, p.phone,
                               {email_expr}, p.address, p.district, p.pincode,
                               p.guardian_name, p.guardian_phone, u.created_at AS registration_date,
                               {dept_expr}, {doc_expr}
                        FROM patients AS p
                        LEFT JOIN users AS u ON u.user_id = p.user_id
                        WHERE p.patient_id = %s
                        LIMIT 1
                        """,
                        (selected_id,),
                    )
                    selected_patient = cursor.fetchone()
                    if selected_patient and _table_exists(cursor, "tokens"):
                        prefix = _token_prefix(cursor)
                        doc_cols = _table_columns(cursor, "doctors") if _table_exists(cursor, "doctors") else set()
                        dname_col = _first_col(doc_cols, DOCTOR_NAME_CANDIDATES)
                        dexpr = f"COALESCE(doc.`{dname_col}`, t.doctor_id)" if dname_col else "COALESCE(t.doctor_id, '—')"
                        cursor.execute(
                            f"""
                            SELECT t.token_id, t.status, t.created_at,
                                   COALESCE(dep.department_name, '—') AS department_name,
                                   {dexpr} AS doctor_name
                            FROM tokens AS t
                            LEFT JOIN departments AS dep ON dep.department_id = t.department_id
                            LEFT JOIN doctors AS doc ON doc.doctor_id = t.doctor_id
                            WHERE t.patient_id = %s
                            ORDER BY t.token_id DESC
                            LIMIT 50
                            """,
                            (selected_id,),
                        )
                        for h in cursor.fetchall():
                            h["token_label"] = _format_token(prefix, h["token_id"])
                            h["status_label"] = TOKEN_STATUS_MAP.get(h["status"], h["status"])
                            patient_history.append(h)
        except mysql.connector.Error:
            app.logger.exception("Admin patients query failed.")
            db_err = "Patient records could not be loaded."
        finally:
            _close_db(conn, cursor)

        return _render_admin(
            "Admin/patients.html",
            "patients",
            db_error=db_err,
            stats=stats,
            patients=patients,
            departments=departments,
            selected_patient=selected_patient,
            patient_history=patient_history,
            has_email=has_email,
            q=q,
            gender=gender,
            dept_filter=dept_filter,
            reg_date=reg_date,
            page=page,
            total_pages=total_pages,
            total_rows=total_rows,
            today=date.today().isoformat(),
        )

    @app.route("/admin/patients/<patient_id>/edit", methods=["POST"])
    @role_required("Admin")
    def admin_patient_edit(patient_id):
        if not _csrf_valid():
            flash("This form expired. Please try again.", "error")
            return redirect(url_for("admin_patients"))

        patient_id = patient_id.strip().upper()
        full_name = request.form.get("full_name", "").strip()
        dob_str = request.form.get("date_of_birth", "").strip()
        gender = request.form.get("gender", "").strip()
        phone = request.form.get("phone", "").strip()
        email = request.form.get("email", "").strip()
        address = request.form.get("address", "").strip()
        district = request.form.get("district", "").strip()
        pincode = request.form.get("pincode", "").strip()
        guardian_name = request.form.get("guardian_name", "").strip()
        guardian_phone = request.form.get("guardian_phone", "").strip()

        errors = []
        if not full_name or len(full_name) > 100:
            errors.append("Full name must be between 1 and 100 characters.")
        try:
            dob = date.fromisoformat(dob_str)
            if dob >= date.today():
                errors.append("Date of birth must be before today.")
        except ValueError:
            dob = None
            errors.append("Enter a valid date of birth.")
        if gender and gender not in ("Male", "Female", "Other"):
            errors.append("Select a valid gender.")
        if not PHONE_PATTERN.fullmatch(phone):
            errors.append("Enter a valid 10-digit Indian mobile number.")
        if email and not EMAIL_PATTERN.fullmatch(email):
            errors.append("Enter a valid email address.")
        if not address or len(address) > 150:
            errors.append("Address must be between 1 and 150 characters.")
        if pincode and not PINCODE_PATTERN.fullmatch(pincode):
            errors.append("Enter a valid 6-digit Indian PIN code.")
        if guardian_phone and not PHONE_PATTERN.fullmatch(guardian_phone):
            errors.append("Enter a valid 10-digit guardian mobile number.")
        if errors:
            for e in errors:
                flash(e, "error")
            return redirect(url_for("admin_patients", patient=patient_id))

        conn, cursor, db_err = _open_db(get_db_connection, app)
        if db_err:
            flash(db_err, "error")
            return redirect(url_for("admin_patients", patient=patient_id))
        try:
            p_cols = _table_columns(cursor, "patients")
            set_clauses = [
                "full_name = %s",
                "date_of_birth = %s",
                "gender = %s",
                "phone = %s",
                "address = %s",
                "district = %s",
                "pincode = %s",
                "guardian_name = %s",
                "guardian_phone = %s",
            ]
            params = [
                full_name, dob, gender or None, phone, address,
                district or None, pincode or None,
                guardian_name or None, guardian_phone or None,
            ]
            if "email" in p_cols:
                set_clauses.append("email = %s")
                params.append(email or None)
            params.append(patient_id)
            cursor.execute(f"UPDATE patients SET {', '.join(set_clauses)} WHERE patient_id = %s", tuple(params))
            conn.commit()
            flash(f"Patient {patient_id} updated successfully.", "success")
        except mysql.connector.IntegrityError:
            conn.rollback()
            flash("Update failed because the email or value conflicts with another record.", "error")
        except mysql.connector.Error:
            conn.rollback()
            app.logger.exception("Admin patient update failed.")
            flash("Could not update patient record.", "error")
        finally:
            _close_db(conn, cursor)
        return redirect(url_for("admin_patients", patient=patient_id))

    @app.route("/admin/patients/<patient_id>/delete", methods=["POST"])
    @role_required("Admin")
    def admin_patient_delete(patient_id):
        if not _csrf_valid():
            flash("This form expired. Please try again.", "error")
            return redirect(url_for("admin_patients"))
        patient_id = patient_id.strip().upper()
        conn, cursor, db_err = _open_db(get_db_connection, app)
        if db_err:
            flash(db_err, "error")
            return redirect(url_for("admin_patients"))
        try:
            conn.start_transaction()
            if _table_exists(cursor, "tokens"):
                cursor.execute("SELECT COUNT(*) AS c FROM tokens WHERE patient_id = %s", (patient_id,))
                tok_count = cursor.fetchone()["c"]
                if tok_count > 0:
                    conn.rollback()
                    flash(
                        f"Cannot delete {patient_id}: {tok_count} queue/appointment record(s) depend on this patient.",
                        "error",
                    )
                    return redirect(url_for("admin_patients", patient=patient_id))
            cursor.execute("SELECT user_id FROM patients WHERE patient_id = %s LIMIT 1", (patient_id,))
            row = cursor.fetchone()
            if not row:
                conn.rollback()
                flash("Patient not found.", "error")
                return redirect(url_for("admin_patients"))
            cursor.execute("DELETE FROM patients WHERE patient_id = %s", (patient_id,))
            if row.get("user_id") is not None:
                cursor.execute("DELETE FROM users WHERE user_id = %s AND LOWER(TRIM(role_name)) = 'patient'", (row["user_id"],))
            conn.commit()
            flash(f"Patient {patient_id} deleted successfully.", "success")
        except mysql.connector.IntegrityError:
            conn.rollback()
            flash("Cannot delete this patient because related records exist.", "error")
        except mysql.connector.Error:
            conn.rollback()
            app.logger.exception("Admin patient delete failed.")
            flash("Could not delete patient record.", "error")
        finally:
            _close_db(conn, cursor)
        return redirect(url_for("admin_patients"))

    # ==================== 3. MANAGE DOCTORS ====================
    @app.route("/admin/doctors")
    @role_required("Admin")
    def admin_doctors():
        q = request.args.get("q", "").strip().lower()
        dept_filter = request.args.get("department", "").strip()
        avail_filter = request.args.get("availability", "").strip().lower()
        status_filter = request.args.get("status", "").strip().lower()
        selected_id = request.args.get("doctor", "").strip().upper()

        conn, cursor, db_err = _open_db(get_db_connection, app)
        doctors = []
        doc_cols = set()
        departments = []
        stats = {"total": 0, "available": 0, "on_leave": 0, "in_consultation": 0}
        selected_doctor = None
        assigned_appointments = []
        try:
            if cursor is not None:
                all_doctors, doc_cols = _doctor_rows(cursor)
                departments, _ = _department_rows(cursor)
                stats["total"] = len(all_doctors)
                stats["available"] = sum(1 for d in all_doctors if d["availability_label"] == "Available")
                stats["on_leave"] = sum(1 for d in all_doctors if d["availability_label"] in ("On Leave", "Unavailable"))
                if _table_exists(cursor, "tokens"):
                    cursor.execute(
                        """
                        SELECT COUNT(DISTINCT doctor_id) AS c
                        FROM tokens
                        WHERE status = 'in_consultation'
                          AND created_at >= CURDATE()
                          AND created_at < CURDATE() + INTERVAL 1 DAY
                        """
                    )
                    stats["in_consultation"] = cursor.fetchone()["c"]

                for d in all_doctors:
                    if q and q not in f"{d['doctor_id']} {d['doctor_name']} {d.get('specialization') or ''}".lower():
                        continue
                    if dept_filter and str(d.get("department_id") or "") != dept_filter:
                        continue
                    if avail_filter and avail_filter != d["availability_label"].lower():
                        continue
                    if status_filter and status_filter != d["status_label"].lower():
                        continue
                    doctors.append(d)

                if selected_id:
                    selected_doctor = next((d for d in all_doctors if d["doctor_id"].upper() == selected_id), None)
                    if selected_doctor and _table_exists(cursor, "tokens"):
                        prefix = _token_prefix(cursor)
                        cursor.execute(
                            """
                            SELECT t.token_id, t.patient_id, t.status, t.created_at,
                                   COALESCE(p.full_name, t.patient_id) AS patient_name
                            FROM tokens AS t
                            LEFT JOIN patients AS p ON p.patient_id = t.patient_id
                            WHERE t.doctor_id = %s
                            ORDER BY t.token_id DESC LIMIT 30
                            """,
                            (selected_doctor["doctor_id"],),
                        )
                        for r in cursor.fetchall():
                            r["token_label"] = _format_token(prefix, r["token_id"])
                            r["status_label"] = TOKEN_STATUS_MAP.get(r["status"], r["status"])
                            assigned_appointments.append(r)
        except mysql.connector.Error:
            app.logger.exception("Admin doctors query failed.")
            db_err = "Doctor records could not be loaded."
        finally:
            _close_db(conn, cursor)

        return _render_admin(
            "Admin/doctors.html",
            "doctors",
            db_error=db_err,
            doctors=doctors,
            doc_cols=doc_cols,
            departments=departments,
            stats=stats,
            selected_doctor=selected_doctor,
            assigned_appointments=assigned_appointments,
            q=q,
            dept_filter=dept_filter,
            avail_filter=avail_filter,
            status_filter=status_filter,
            has_name_col=bool(_first_col(doc_cols, DOCTOR_NAME_CANDIDATES)),
            has_avail_col=bool(_first_col(doc_cols, DOCTOR_AVAIL_CANDIDATES)),
            has_status_col=bool(_first_col(doc_cols, DOCTOR_STATUS_CANDIDATES)),
        )

    @app.route("/admin/doctors/add", methods=["POST"])
    @role_required("Admin")
    def admin_doctor_add():
        if not _csrf_valid():
            flash("This form expired. Please try again.", "error")
            return redirect(url_for("admin_doctors"))

        doctor_id = request.form.get("doctor_id", "").strip().upper()
        password = request.form.get("password", "")
        department_id = request.form.get("department_id", "").strip()
        if not password or len(password) < 6:
            flash("Enter an initial password of at least 6 characters.", "error")
            return redirect(url_for("admin_doctors"))

        conn, cursor, db_err = _open_db(get_db_connection, app)
        if db_err:
            flash(db_err, "error")
            return redirect(url_for("admin_doctors"))
        try:
            conn.start_transaction()
            doc_cols = _table_columns(cursor, "doctors")
            if not doctor_id:
                cursor.execute("SELECT doctor_id FROM doctors WHERE doctor_id REGEXP '^DOC[0-9]+$'")
                nums = [int(r["doctor_id"][3:]) for r in cursor.fetchall()]
                doctor_id = f"DOC{(max(nums, default=0) + 1):03d}"

            cursor.execute(
                "INSERT INTO users (role_name, created_at, password_hash) VALUES (%s, %s, %s)",
                ("Doctor", datetime.now(), generate_password_hash(password)),
            )
            user_id = cursor.lastrowid
            insert_cols = ["doctor_id", "user_id"]
            insert_vals = [doctor_id, user_id]
            name_col = _first_col(doc_cols, DOCTOR_NAME_CANDIDATES)
            if name_col and request.form.get("doctor_name", "").strip():
                insert_cols.append(name_col)
                insert_vals.append(request.form.get("doctor_name", "").strip())
            if "department_id" in doc_cols and department_id.isdigit():
                insert_cols.append("department_id")
                insert_vals.append(int(department_id))
            for field in (
                "specialization", "qualification", "experience", "phone", "email",
                "gender", "date_of_birth", "consultation_fees", "available_days",
                "available_time",
            ):
                val = request.form.get(field, "").strip()
                column = _first_col(
                    doc_cols,
                    DOCTOR_OPTIONAL_COLUMN_CANDIDATES.get(field, (field,)),
                )
                if column and val:
                    insert_cols.append(column)
                    insert_vals.append(val)
            avail_col = _first_col(doc_cols, DOCTOR_AVAIL_CANDIDATES)
            if avail_col:
                insert_cols.append(avail_col)
                raw_a = request.form.get("availability", "Available")
                insert_vals.append(1 if avail_col in ("is_available", "available") and raw_a == "Available" else (0 if avail_col in ("is_available", "available") else raw_a))
            status_col = _first_col(doc_cols, DOCTOR_STATUS_CANDIDATES)
            if status_col:
                insert_cols.append(status_col)
                raw_s = request.form.get("status", "Active")
                insert_vals.append(1 if status_col == "is_active" and raw_s == "Active" else (0 if status_col == "is_active" else raw_s))

            placeholders = ", ".join(["%s"] * len(insert_cols))
            cols_sql = ", ".join(f"`{c}`" for c in insert_cols)
            cursor.execute(f"INSERT INTO doctors ({cols_sql}) VALUES ({placeholders})", tuple(insert_vals))
            conn.commit()
            flash(f"Doctor {doctor_id} added successfully.", "success")
        except mysql.connector.IntegrityError:
            conn.rollback()
            flash("Doctor ID or unique field already exists.", "error")
        except mysql.connector.Error:
            conn.rollback()
            app.logger.exception("Admin add doctor failed.")
            flash("Could not add doctor using the current database schema.", "error")
        finally:
            _close_db(conn, cursor)
        return redirect(url_for("admin_doctors"))

    @app.route("/admin/doctors/<doctor_id>/edit", methods=["POST"])
    @role_required("Admin")
    def admin_doctor_edit(doctor_id):
        if not _csrf_valid():
            flash("This form expired. Please try again.", "error")
            return redirect(url_for("admin_doctors"))
        doctor_id = doctor_id.strip().upper()
        conn, cursor, db_err = _open_db(get_db_connection, app)
        if db_err:
            flash(db_err, "error")
            return redirect(url_for("admin_doctors"))
        try:
            doc_cols = _table_columns(cursor, "doctors")
            updates = []
            params = []
            name_col = _first_col(doc_cols, DOCTOR_NAME_CANDIDATES)
            if name_col and "doctor_name" in request.form:
                updates.append(f"`{name_col}` = %s")
                params.append(request.form.get("doctor_name", "").strip() or None)
            if "department_id" in doc_cols and request.form.get("department_id", "").isdigit():
                updates.append("department_id = %s")
                params.append(int(request.form.get("department_id")))
            for field in ("specialization", "qualification", "experience", "phone", "email", "gender", "consultation_fees", "available_days", "available_time"):
                column = _first_col(
                    doc_cols,
                    DOCTOR_OPTIONAL_COLUMN_CANDIDATES.get(field, (field,)),
                )
                if column and field in request.form:
                    updates.append(f"`{column}` = %s")
                    params.append(request.form.get(field, "").strip() or None)
            avail_col = _first_col(doc_cols, DOCTOR_AVAIL_CANDIDATES)
            if avail_col and "availability" in request.form:
                raw_a = request.form.get("availability", "Available")
                updates.append(f"`{avail_col}` = %s")
                params.append(1 if avail_col in ("is_available", "available") and raw_a == "Available" else (0 if avail_col in ("is_available", "available") else raw_a))
            status_col = _first_col(doc_cols, DOCTOR_STATUS_CANDIDATES)
            if status_col and "status" in request.form:
                raw_s = request.form.get("status", "Active")
                updates.append(f"`{status_col}` = %s")
                params.append(1 if status_col == "is_active" and raw_s == "Active" else (0 if status_col == "is_active" else raw_s))
            if updates:
                params.append(doctor_id)
                cursor.execute(f"UPDATE doctors SET {', '.join(updates)} WHERE doctor_id = %s", tuple(params))
                conn.commit()
                flash(f"Doctor {doctor_id} updated.", "success")
            else:
                flash("No editable doctor columns exist in the current database schema.", "warning")
        except mysql.connector.Error:
            conn.rollback()
            app.logger.exception("Admin edit doctor failed.")
            flash("Could not update doctor.", "error")
        finally:
            _close_db(conn, cursor)
        return redirect(url_for("admin_doctors", doctor=doctor_id))

    @app.route("/admin/doctors/<doctor_id>/delete", methods=["POST"])
    @role_required("Admin")
    def admin_doctor_delete(doctor_id):
        if not _csrf_valid():
            flash("This form expired. Please try again.", "error")
            return redirect(url_for("admin_doctors"))
        doctor_id = doctor_id.strip().upper()
        conn, cursor, db_err = _open_db(get_db_connection, app)
        if db_err:
            flash(db_err, "error")
            return redirect(url_for("admin_doctors"))
        try:
            conn.start_transaction()
            if _table_exists(cursor, "tokens"):
                cursor.execute("SELECT COUNT(*) AS c FROM tokens WHERE doctor_id = %s", (doctor_id,))
                if cursor.fetchone()["c"] > 0:
                    conn.rollback()
                    flash("Cannot delete this doctor because appointment/token records exist for them.", "error")
                    return redirect(url_for("admin_doctors", doctor=doctor_id))
            cursor.execute("SELECT user_id FROM doctors WHERE doctor_id = %s LIMIT 1", (doctor_id,))
            row = cursor.fetchone()
            if not row:
                conn.rollback()
                flash("Doctor not found.", "error")
                return redirect(url_for("admin_doctors"))
            cursor.execute("DELETE FROM doctors WHERE doctor_id = %s", (doctor_id,))
            if row.get("user_id") is not None:
                cursor.execute("DELETE FROM users WHERE user_id = %s AND LOWER(TRIM(role_name)) = 'doctor'", (row["user_id"],))
            conn.commit()
            flash(f"Doctor {doctor_id} deleted.", "success")
        except mysql.connector.IntegrityError:
            conn.rollback()
            flash("Cannot delete doctor because related records exist.", "error")
        except mysql.connector.Error:
            conn.rollback()
            app.logger.exception("Admin delete doctor failed.")
            flash("Could not delete doctor.", "error")
        finally:
            _close_db(conn, cursor)
        return redirect(url_for("admin_doctors"))

    # ==================== 4. MANAGE RECEPTIONISTS ====================
    @app.route("/admin/receptionists")
    @role_required("Admin")
    def admin_receptionists():
        q = request.args.get("q", "").strip().lower()
        conn, cursor, db_err = _open_db(get_db_connection, app)
        receptionists = []
        recep_cols = set()
        stats = {"total": 0, "active": 0, "inactive": 0}
        try:
            if cursor is not None and _table_exists(cursor, "receptionist"):
                recep_cols = _table_columns(cursor, "receptionist")
                name_col = _first_col(recep_cols, RECEP_NAME_CANDIDATES)
                status_col = _first_col(recep_cols, RECEP_STATUS_CANDIDATES)
                parts = ["r.employee_id", "r.user_id" if "user_id" in recep_cols else "NULL AS user_id"]
                parts.append(f"r.`{name_col}` AS full_name" if name_col else "r.employee_id AS full_name")
                for opt in ("gender", "phone", "email", "address", "shift"):
                    parts.append(f"r.`{opt}` AS `{opt}`" if opt in recep_cols else f"NULL AS `{opt}`")
                parts.append(f"r.`{status_col}` AS status_raw" if status_col else "NULL AS status_raw")
                cursor.execute(f"SELECT {', '.join(parts)} FROM receptionist AS r ORDER BY r.employee_id")
                for row in cursor.fetchall():
                    raw_s = row.get("status_raw")
                    if raw_s in (0, False) or (isinstance(raw_s, str) and raw_s.strip().lower() in ("inactive", "0", "false")):
                        row["status_label"] = "Inactive"
                        stats["inactive"] += 1
                    else:
                        row["status_label"] = "Active"
                        stats["active"] += 1
                    stats["total"] += 1
                    if q and q not in f"{row['employee_id']} {row['full_name']} {row.get('phone') or ''}".lower():
                        continue
                    receptionists.append(row)
        except mysql.connector.Error:
            app.logger.exception("Admin receptionists query failed.")
            db_err = "Receptionist records could not be loaded."
        finally:
            _close_db(conn, cursor)

        return _render_admin(
            "Admin/receptionists.html",
            "receptionists",
            db_error=db_err,
            receptionists=receptionists,
            recep_cols=recep_cols,
            stats=stats,
            q=q,
            has_name_col=bool(_first_col(recep_cols, RECEP_NAME_CANDIDATES)),
            has_status_col=bool(_first_col(recep_cols, RECEP_STATUS_CANDIDATES)),
        )

    @app.route("/admin/receptionists/add", methods=["POST"])
    @role_required("Admin")
    def admin_receptionist_add():
        if not _csrf_valid():
            flash("This form expired. Please try again.", "error")
            return redirect(url_for("admin_receptionists"))
        employee_id = request.form.get("employee_id", "").strip().upper()
        password = request.form.get("password", "")
        if not employee_id:
            flash("Employee ID is required.", "error")
            return redirect(url_for("admin_receptionists"))
        if not password or len(password) < 6:
            flash("Password must be at least 6 characters.", "error")
            return redirect(url_for("admin_receptionists"))
        conn, cursor, db_err = _open_db(get_db_connection, app)
        if db_err:
            flash(db_err, "error")
            return redirect(url_for("admin_receptionists"))
        try:
            conn.start_transaction()
            recep_cols = _table_columns(cursor, "receptionist")
            cursor.execute(
                "INSERT INTO users (role_name, created_at, password_hash) VALUES (%s, %s, %s)",
                ("Receptionist", datetime.now(), generate_password_hash(password)),
            )
            user_id = cursor.lastrowid
            cols = ["employee_id", "user_id"]
            vals = [employee_id, user_id]
            name_col = _first_col(recep_cols, RECEP_NAME_CANDIDATES)
            if name_col and request.form.get("full_name", "").strip():
                cols.append(name_col)
                vals.append(request.form.get("full_name", "").strip())
            for opt in ("gender", "phone", "email", "address", "shift"):
                val = request.form.get(opt, "").strip()
                if opt in recep_cols and val:
                    cols.append(opt)
                    vals.append(val)
            status_col = _first_col(recep_cols, RECEP_STATUS_CANDIDATES)
            if status_col:
                raw_s = request.form.get("status", "Active")
                cols.append(status_col)
                vals.append(1 if status_col == "is_active" and raw_s == "Active" else (0 if status_col == "is_active" else raw_s))
            placeholders = ", ".join(["%s"] * len(cols))
            cursor.execute(f"INSERT INTO receptionist ({', '.join(f'`{c}`' for c in cols)}) VALUES ({placeholders})", tuple(vals))
            conn.commit()
            flash(f"Receptionist {employee_id} added successfully.", "success")
        except mysql.connector.IntegrityError:
            conn.rollback()
            flash("Employee ID or unique field already exists.", "error")
        except mysql.connector.Error:
            conn.rollback()
            app.logger.exception("Admin add receptionist failed.")
            flash("Could not add receptionist.", "error")
        finally:
            _close_db(conn, cursor)
        return redirect(url_for("admin_receptionists"))

    @app.route("/admin/receptionists/<employee_id>/edit", methods=["POST"])
    @role_required("Admin")
    def admin_receptionist_edit(employee_id):
        if not _csrf_valid():
            flash("This form expired. Please try again.", "error")
            return redirect(url_for("admin_receptionists"))
        employee_id = employee_id.strip().upper()
        conn, cursor, db_err = _open_db(get_db_connection, app)
        if db_err:
            flash(db_err, "error")
            return redirect(url_for("admin_receptionists"))
        try:
            recep_cols = _table_columns(cursor, "receptionist")
            updates = []
            params = []
            name_col = _first_col(recep_cols, RECEP_NAME_CANDIDATES)
            if name_col and "full_name" in request.form:
                updates.append(f"`{name_col}` = %s")
                params.append(request.form.get("full_name", "").strip() or None)
            for opt in ("gender", "phone", "email", "address", "shift"):
                if opt in recep_cols and opt in request.form:
                    updates.append(f"`{opt}` = %s")
                    params.append(request.form.get(opt, "").strip() or None)
            status_col = _first_col(recep_cols, RECEP_STATUS_CANDIDATES)
            if status_col and "status" in request.form:
                raw_s = request.form.get("status", "Active")
                updates.append(f"`{status_col}` = %s")
                params.append(1 if status_col == "is_active" and raw_s == "Active" else (0 if status_col == "is_active" else raw_s))
            if updates:
                params.append(employee_id)
                cursor.execute(f"UPDATE receptionist SET {', '.join(updates)} WHERE employee_id = %s", tuple(params))
                conn.commit()
                flash(f"Receptionist {employee_id} updated.", "success")
            else:
                flash("No editable receptionist columns exist in the current database schema.", "warning")
        except mysql.connector.Error:
            conn.rollback()
            app.logger.exception("Admin edit receptionist failed.")
            flash("Could not update receptionist.", "error")
        finally:
            _close_db(conn, cursor)
        return redirect(url_for("admin_receptionists"))

    @app.route("/admin/receptionists/<employee_id>/delete", methods=["POST"])
    @role_required("Admin")
    def admin_receptionist_delete(employee_id):
        if not _csrf_valid():
            flash("This form expired. Please try again.", "error")
            return redirect(url_for("admin_receptionists"))
        employee_id = employee_id.strip().upper()
        conn, cursor, db_err = _open_db(get_db_connection, app)
        if db_err:
            flash(db_err, "error")
            return redirect(url_for("admin_receptionists"))
        try:
            conn.start_transaction()
            cursor.execute("SELECT user_id FROM receptionist WHERE employee_id = %s LIMIT 1", (employee_id,))
            row = cursor.fetchone()
            if not row:
                conn.rollback()
                flash("Receptionist not found.", "error")
                return redirect(url_for("admin_receptionists"))
            cursor.execute("DELETE FROM receptionist WHERE employee_id = %s", (employee_id,))
            if row.get("user_id") is not None:
                cursor.execute("DELETE FROM users WHERE user_id = %s AND LOWER(TRIM(role_name)) = 'receptionist'", (row["user_id"],))
            conn.commit()
            flash(f"Receptionist {employee_id} deleted.", "success")
        except mysql.connector.IntegrityError:
            conn.rollback()
            flash("Cannot delete receptionist because related records exist.", "error")
        except mysql.connector.Error:
            conn.rollback()
            app.logger.exception("Admin delete receptionist failed.")
            flash("Could not delete receptionist.", "error")
        finally:
            _close_db(conn, cursor)
        return redirect(url_for("admin_receptionists"))

    # ==================== 5. DEPARTMENTS ====================
    @app.route("/admin/departments")
    @role_required("Admin")
    def admin_departments():
        q = request.args.get("q", "").strip().lower()
        selected_id = request.args.get("department", "").strip()
        conn, cursor, db_err = _open_db(get_db_connection, app)
        departments = []
        dept_cols = set()
        stats = {"total": 0, "active": 0}
        selected_department = None
        dept_doctors = []
        try:
            if cursor is not None:
                all_depts, dept_cols = _department_rows(cursor)
                stats["total"] = len(all_depts)
                stats["active"] = sum(1 for d in all_depts if d["status_label"] == "Active")
                departments = [d for d in all_depts if not q or q in f"{d['department_id']} {d['department_name']}".lower()]
                if selected_id and selected_id.isdigit():
                    did = int(selected_id)
                    selected_department = next((d for d in all_depts if d["department_id"] == did), None)
                    if selected_department:
                        all_docs, _ = _doctor_rows(cursor)
                        dept_doctors = [doc for doc in all_docs if doc.get("department_id") == did]
        except mysql.connector.Error:
            app.logger.exception("Admin departments query failed.")
            db_err = "Department records could not be loaded."
        finally:
            _close_db(conn, cursor)

        return _render_admin(
            "Admin/departments.html",
            "departments",
            db_error=db_err,
            departments=departments,
            dept_cols=dept_cols,
            stats=stats,
            selected_department=selected_department,
            dept_doctors=dept_doctors,
            q=q,
        )

    @app.route("/admin/departments/add", methods=["POST"])
    @role_required("Admin")
    def admin_department_add():
        if not _csrf_valid():
            flash("This form expired. Please try again.", "error")
            return redirect(url_for("admin_departments"))
        name = request.form.get("department_name", "").strip()
        if not name or len(name) > 100:
            flash("Department name is required (max 100 characters).", "error")
            return redirect(url_for("admin_departments"))
        conn, cursor, db_err = _open_db(get_db_connection, app)
        if db_err:
            flash(db_err, "error")
            return redirect(url_for("admin_departments"))
        try:
            cols = _table_columns(cursor, "departments")
            insert_cols = ["department_name"]
            insert_vals = [name]
            if "description" in cols:
                insert_cols.append("description")
                insert_vals.append(request.form.get("description", "").strip() or None)
            if "icon" in cols:
                insert_cols.append("icon")
                insert_vals.append(request.form.get("icon", "").strip() or None)
            status_col = _first_col(cols, DEPT_STATUS_CANDIDATES)
            if status_col:
                raw_s = request.form.get("status", "Active")
                insert_cols.append(status_col)
                insert_vals.append(1 if status_col == "is_active" and raw_s == "Active" else (0 if status_col == "is_active" else raw_s))
            placeholders = ", ".join(["%s"] * len(insert_cols))
            cursor.execute(f"INSERT INTO departments ({', '.join(f'`{c}`' for c in insert_cols)}) VALUES ({placeholders})", tuple(insert_vals))
            conn.commit()
            flash(f"Department '{name}' added.", "success")
        except mysql.connector.IntegrityError:
            conn.rollback()
            flash("A department with that name already exists.", "error")
        except mysql.connector.Error:
            conn.rollback()
            app.logger.exception("Admin add department failed.")
            flash("Could not add department.", "error")
        finally:
            _close_db(conn, cursor)
        return redirect(url_for("admin_departments"))

    @app.route("/admin/departments/<int:department_id>/edit", methods=["POST"])
    @role_required("Admin")
    def admin_department_edit(department_id):
        if not _csrf_valid():
            flash("This form expired. Please try again.", "error")
            return redirect(url_for("admin_departments"))
        name = request.form.get("department_name", "").strip()
        if not name or len(name) > 100:
            flash("Department name is required (max 100 characters).", "error")
            return redirect(url_for("admin_departments", department=department_id))
        conn, cursor, db_err = _open_db(get_db_connection, app)
        if db_err:
            flash(db_err, "error")
            return redirect(url_for("admin_departments", department=department_id))
        try:
            cols = _table_columns(cursor, "departments")
            updates = ["department_name = %s"]
            params = [name]
            if "description" in cols:
                updates.append("description = %s")
                params.append(request.form.get("description", "").strip() or None)
            if "icon" in cols:
                updates.append("icon = %s")
                params.append(request.form.get("icon", "").strip() or None)
            status_col = _first_col(cols, DEPT_STATUS_CANDIDATES)
            if status_col and "status" in request.form:
                raw_s = request.form.get("status", "Active")
                updates.append(f"`{status_col}` = %s")
                params.append(1 if status_col == "is_active" and raw_s == "Active" else (0 if status_col == "is_active" else raw_s))
            params.append(department_id)
            cursor.execute(f"UPDATE departments SET {', '.join(updates)} WHERE department_id = %s", tuple(params))
            conn.commit()
            flash("Department updated.", "success")
        except mysql.connector.IntegrityError:
            conn.rollback()
            flash("Department name conflicts with an existing department.", "error")
        except mysql.connector.Error:
            conn.rollback()
            app.logger.exception("Admin edit department failed.")
            flash("Could not update department.", "error")
        finally:
            _close_db(conn, cursor)
        return redirect(url_for("admin_departments", department=department_id))

    @app.route("/admin/departments/<int:department_id>/delete", methods=["POST"])
    @role_required("Admin")
    def admin_department_delete(department_id):
        if not _csrf_valid():
            flash("This form expired. Please try again.", "error")
            return redirect(url_for("admin_departments"))
        conn, cursor, db_err = _open_db(get_db_connection, app)
        if db_err:
            flash(db_err, "error")
            return redirect(url_for("admin_departments"))
        try:
            conn.start_transaction()
            doc_cnt = 0
            tok_cnt = 0
            if _table_exists(cursor, "doctors") and "department_id" in _table_columns(cursor, "doctors"):
                cursor.execute("SELECT COUNT(*) AS c FROM doctors WHERE department_id = %s", (department_id,))
                doc_cnt = cursor.fetchone()["c"]
            if _table_exists(cursor, "tokens"):
                cursor.execute("SELECT COUNT(*) AS c FROM tokens WHERE department_id = %s", (department_id,))
                tok_cnt = cursor.fetchone()["c"]
            if doc_cnt or tok_cnt:
                conn.rollback()
                flash(
                    f"Cannot delete department: {doc_cnt} doctor(s) and {tok_cnt} booking/token record(s) depend on it.",
                    "error",
                )
                return redirect(url_for("admin_departments", department=department_id))
            cursor.execute("DELETE FROM departments WHERE department_id = %s", (department_id,))
            conn.commit()
            flash("Department deleted.", "success")
        except mysql.connector.IntegrityError:
            conn.rollback()
            flash("Cannot delete department because dependent records exist.", "error")
        except mysql.connector.Error:
            conn.rollback()
            app.logger.exception("Admin delete department failed.")
            flash("Could not delete department.", "error")
        finally:
            _close_db(conn, cursor)
        return redirect(url_for("admin_departments"))

    # ==================== 6. APPOINTMENTS ====================
    @app.route("/admin/appointments")
    @role_required("Admin")
    def admin_appointments():
        q = request.args.get("q", "").strip()
        dept_filter = request.args.get("department", "").strip()
        status_filter = request.args.get("status", "").strip().lower()
        date_filter = request.args.get("date", "").strip()
        conn, cursor, db_err = _open_db(get_db_connection, app)
        appointments = []
        departments = []
        doctors = []
        patients_list = []
        stats = {"total": 0, "today": 0, "upcoming": 0, "cancelled": 0}
        try:
            if cursor is not None:
                departments, _ = _department_rows(cursor)
                doctors, _ = _doctor_rows(cursor)
                if _table_exists(cursor, "patients"):
                    cursor.execute("SELECT patient_id, full_name FROM patients ORDER BY full_name LIMIT 250")
                    patients_list = cursor.fetchall()

                if _table_exists(cursor, "tokens"):
                    prefix = _token_prefix(cursor)
                    cursor.execute("SELECT COUNT(*) AS c FROM tokens")
                    stats["total"] = cursor.fetchone()["c"]
                    cursor.execute(
                        "SELECT COUNT(*) AS c FROM tokens WHERE created_at >= CURDATE() AND created_at < CURDATE() + INTERVAL 1 DAY"
                    )
                    stats["today"] = cursor.fetchone()["c"]
                    cursor.execute("SELECT COUNT(*) AS c FROM tokens WHERE status IN ('waiting','called')")
                    stats["upcoming"] = cursor.fetchone()["c"]
                    cursor.execute("SELECT COUNT(*) AS c FROM tokens WHERE status = 'cancelled'")
                    stats["cancelled"] = cursor.fetchone()["c"]

                    where = []
                    params = []
                    if q:
                        pat = f"%{q}%"
                        where.append("(p.full_name LIKE %s OR t.patient_id LIKE %s OR CAST(t.token_id AS CHAR) LIKE %s)")
                        params.extend([pat, pat, pat])
                    if dept_filter and dept_filter.isdigit():
                        where.append("t.department_id = %s")
                        params.append(int(dept_filter))
                    if status_filter in TOKEN_STATUS_MAP:
                        where.append("t.status = %s")
                        params.append(status_filter)
                    if date_filter:
                        try:
                            date.fromisoformat(date_filter)
                            where.append("DATE(t.created_at) = %s")
                            params.append(date_filter)
                        except ValueError:
                            date_filter = ""
                    where_sql = (" WHERE " + " AND ".join(where)) if where else ""

                    doc_cols = _table_columns(cursor, "doctors") if _table_exists(cursor, "doctors") else set()
                    dname_col = _first_col(doc_cols, DOCTOR_NAME_CANDIDATES)
                    dexpr = f"COALESCE(doc.`{dname_col}`, t.doctor_id)" if dname_col else "COALESCE(t.doctor_id, '—')"
                    cursor.execute(
                        f"""
                        SELECT t.token_id, t.patient_id, t.doctor_id, t.department_id,
                               t.status, t.created_at,
                               COALESCE(p.full_name, t.patient_id) AS patient_name,
                               COALESCE(dep.department_name, '—') AS department_name,
                               {dexpr} AS doctor_name
                        FROM tokens AS t
                        LEFT JOIN patients AS p ON p.patient_id = t.patient_id
                        LEFT JOIN departments AS dep ON dep.department_id = t.department_id
                        LEFT JOIN doctors AS doc ON doc.doctor_id = t.doctor_id
                        {where_sql}
                        ORDER BY t.token_id DESC
                        LIMIT 200
                        """,
                        tuple(params),
                    )
                    for r in cursor.fetchall():
                        r["token_label"] = _format_token(prefix, r["token_id"])
                        r["status_label"] = TOKEN_STATUS_MAP.get(r["status"], r["status"])
                        appointments.append(r)
        except mysql.connector.Error:
            app.logger.exception("Admin appointments query failed.")
            db_err = "Appointments/tokens could not be loaded."
        finally:
            _close_db(conn, cursor)

        return _render_admin(
            "Admin/appointments.html",
            "appointments",
            db_error=db_err,
            appointments=appointments,
            departments=departments,
            doctors=doctors,
            patients_list=patients_list,
            stats=stats,
            q=q,
            dept_filter=dept_filter,
            status_filter=status_filter,
            date_filter=date_filter,
        )

    @app.route("/admin/appointments/book", methods=["POST"])
    @role_required("Admin")
    def admin_appointment_book():
        if not _csrf_valid():
            flash("This form expired. Please try again.", "error")
            return redirect(url_for("admin_appointments"))
        patient_id = request.form.get("patient_id", "").strip().upper()
        doctor_id = request.form.get("doctor_id", "").strip().upper()
        department_id = request.form.get("department_id", "").strip()
        if not patient_id or not doctor_id or not department_id.isdigit():
            flash("Select a patient, department, and doctor.", "error")
            return redirect(url_for("admin_appointments"))
        conn, cursor, db_err = _open_db(get_db_connection, app)
        if db_err:
            flash(db_err, "error")
            return redirect(url_for("admin_appointments"))
        try:
            conn.start_transaction()
            # Prevent duplicate active token for the same patient/doctor today
            cursor.execute(
                """
                SELECT token_id FROM tokens
                WHERE patient_id = %s AND doctor_id = %s
                  AND status IN ('waiting','called','in_consultation')
                  AND created_at >= CURDATE()
                  AND created_at < CURDATE() + INTERVAL 1 DAY
                LIMIT 1
                """,
                (patient_id, doctor_id),
            )
            if cursor.fetchone():
                conn.rollback()
                flash("This patient already has an active token with the selected doctor today.", "error")
                return redirect(url_for("admin_appointments"))
            cursor.execute(
                "INSERT INTO tokens (patient_id, doctor_id, department_id, status, created_at) VALUES (%s, %s, %s, 'waiting', %s)",
                (patient_id, doctor_id, int(department_id), datetime.now()),
            )
            new_id = cursor.lastrowid
            prefix = _token_prefix(cursor)
            conn.commit()
            flash(f"Appointment booked successfully. Token: {_format_token(prefix, new_id)}", "success")
        except mysql.connector.Error:
            conn.rollback()
            app.logger.exception("Admin book appointment failed.")
            flash("Could not book appointment.", "error")
        finally:
            _close_db(conn, cursor)
        return redirect(url_for("admin_appointments"))

    @app.route("/admin/appointments/<int:token_id>/status", methods=["POST"])
    @role_required("Admin")
    def admin_appointment_status(token_id):
        if not _csrf_valid():
            flash("This form expired. Please try again.", "error")
            return redirect(url_for("admin_appointments"))
        new_status = request.form.get("status", "").strip().lower()
        if new_status not in TOKEN_STATUS_MAP:
            flash("Invalid status value.", "error")
            return redirect(url_for("admin_appointments"))
        conn, cursor, db_err = _open_db(get_db_connection, app)
        if db_err:
            flash(db_err, "error")
            return redirect(url_for("admin_appointments"))
        try:
            cursor.execute("UPDATE tokens SET status = %s WHERE token_id = %s", (new_status, token_id))
            conn.commit()
            flash(f"Status updated to {TOKEN_STATUS_MAP[new_status]}.", "success")
        except mysql.connector.Error:
            conn.rollback()
            app.logger.exception("Admin update appointment status failed.")
            flash("Could not update appointment status.", "error")
        finally:
            _close_db(conn, cursor)
        return redirect(request.referrer or url_for("admin_appointments"))

    # ==================== 7. QUEUE MONITOR ====================
    @app.route("/admin/queue-monitor")
    @role_required("Admin")
    def admin_queue_monitor():
        conn, cursor, db_err = _open_db(get_db_connection, app)
        dept_cards = []
        try:
            if cursor is not None:
                dept_cards, _ = _build_queue_monitor_data(cursor)
        except mysql.connector.Error:
            app.logger.exception("Admin queue monitor query failed.")
            db_err = "Live queue data could not be loaded."
        finally:
            _close_db(conn, cursor)
        return _render_admin(
            "Admin/queue_monitor.html",
            "queue",
            db_error=db_err,
            dept_cards=dept_cards,
        )

    @app.route("/admin/api/queue-monitor")
    def admin_api_queue_monitor():
        if session.get("role") != "Admin":
            return jsonify(status="error", message="Authentication required."), 401
        conn, cursor, db_err = _open_db(get_db_connection, app)
        if db_err:
            return jsonify(status="error", message=db_err, departments=[]), 503
        try:
            dept_cards, _ = _build_queue_monitor_data(cursor)
            return jsonify(status="ok", departments=dept_cards, refreshed_at=datetime.now().strftime("%I:%M:%S %p"))
        except mysql.connector.Error:
            app.logger.exception("Admin queue monitor API failed.")
            return jsonify(status="error", message="Could not refresh queue data.", departments=[]), 503
        finally:
            _close_db(conn, cursor)

    @app.route("/admin/queue-monitor/<int:token_id>/action", methods=["POST"])
    @role_required("Admin")
    def admin_queue_action(token_id):
        if not _csrf_valid():
            flash("This form expired. Please try again.", "error")
            return redirect(url_for("admin_queue_monitor"))
        action = request.form.get("action", "").strip().lower()
        action_to_status = {
            "call": "called",
            "start": "in_consultation",
            "complete": "completed",
            "skip": "skipped",
            "recall": "called",
            "cancel": "cancelled",
        }
        new_status = action_to_status.get(action)
        if not new_status:
            flash("Unsupported queue action.", "error")
            return redirect(url_for("admin_queue_monitor"))
        conn, cursor, db_err = _open_db(get_db_connection, app)
        if db_err:
            flash(db_err, "error")
            return redirect(url_for("admin_queue_monitor"))
        try:
            cursor.execute("UPDATE tokens SET status = %s WHERE token_id = %s", (new_status, token_id))
            conn.commit()
            flash(f"Queue token updated to {TOKEN_STATUS_MAP[new_status]}.", "success")
        except mysql.connector.Error:
            conn.rollback()
            app.logger.exception("Admin queue action failed.")
            flash("Could not update queue token.", "error")
        finally:
            _close_db(conn, cursor)
        return redirect(url_for("admin_queue_monitor"))

    # ==================== 8. SETTINGS (NAVIGATION ONLY) ====================
    @app.route("/admin/settings")
    @role_required("Admin")
    def admin_settings():
        return _render_admin("Admin/settings.html", "settings")

    # ==================== 9. ADMIN PROFILE ====================
    @app.route("/admin/profile", methods=["GET", "POST"])
    @role_required("Admin")
    def admin_profile():
        admin_id = session.get("profile_id")
        user_id = session.get("user_id")
        if request.method == "POST":
            if not _csrf_valid():
                flash("This form expired. Please try again.", "error")
                return redirect(url_for("admin_profile"))
            conn, cursor, db_err = _open_db(get_db_connection, app)
            if db_err:
                flash(db_err, "error")
                return redirect(url_for("admin_profile"))
            try:
                cols = _table_columns(cursor, "admins")
                updates = []
                params = []
                name_col = _first_col(cols, ADMIN_NAME_CANDIDATES)
                if name_col and "full_name" in request.form:
                    val = request.form.get("full_name", "").strip()
                    if val:
                        updates.append(f"`{name_col}` = %s")
                        params.append(val)
                        session["admin_name"] = val
                for opt in ("phone", "address", "profile_photo"):
                    if opt in cols and opt in request.form:
                        updates.append(f"`{opt}` = %s")
                        params.append(request.form.get(opt, "").strip() or None)
                if updates:
                    params.extend([admin_id, user_id])
                    cursor.execute(
                        f"UPDATE admins SET {', '.join(updates)} WHERE admin_id = %s AND user_id = %s",
                        tuple(params),
                    )
                    conn.commit()
                    flash("Profile updated successfully.", "success")
                else:
                    flash("Your current admins table has no editable profile columns yet.", "warning")
            except mysql.connector.Error:
                conn.rollback()
                app.logger.exception("Admin profile update failed.")
                flash("Could not update profile.", "error")
            finally:
                _close_db(conn, cursor)
            return redirect(url_for("admin_profile"))

        conn, cursor, db_err = _open_db(get_db_connection, app)
        profile = {"admin_id": admin_id, "role": "Administrator"}
        admin_cols = set()
        try:
            if cursor is not None and _table_exists(cursor, "admins"):
                admin_cols = _table_columns(cursor, "admins")
                name_col = _first_col(admin_cols, ADMIN_NAME_CANDIDATES)
                parts = ["admin_id"]
                parts.append(f"`{name_col}` AS full_name" if name_col else "NULL AS full_name")
                for opt in ("phone", "address", "profile_photo", "email"):
                    parts.append(f"`{opt}` AS `{opt}`" if opt in admin_cols else f"NULL AS `{opt}`")
                cursor.execute(
                    f"SELECT {', '.join(parts)} FROM admins WHERE admin_id = %s AND user_id = %s LIMIT 1",
                    (admin_id, user_id),
                )
                row = cursor.fetchone()
                if row:
                    profile.update(row)
        except mysql.connector.Error:
            app.logger.exception("Admin profile query failed.")
            db_err = "Administrator profile could not be loaded."
        finally:
            _close_db(conn, cursor)

        return _render_admin(
            "Admin/profile.html",
            "profile",
            db_error=db_err,
            profile=profile,
            admin_cols=admin_cols,
            editable_fields=[c for c in ("full_name", "admin_name", "name", "phone", "address", "profile_photo") if c in admin_cols],
        )

    # ==================== 10. NOTIFICATIONS ====================
    @app.route("/admin/notifications")
    @role_required("Admin")
    def admin_notifications():
        conn, cursor, db_err = _open_db(get_db_connection, app)
        notifications = []
        try:
            if cursor is not None:
                notifications = _fetch_notifications(cursor, limit=60)
        except mysql.connector.Error:
            app.logger.exception("Admin notifications query failed.")
            db_err = "Notifications could not be loaded."
        finally:
            _close_db(conn, cursor)
        return _render_admin(
            "Admin/notifications.html",
            "notifications",
            db_error=db_err,
            notifications=notifications,
            unread_count=sum(1 for n in notifications if not n["is_read"]),
        )

    @app.route("/admin/api/notifications")
    def admin_api_notifications():
        if session.get("role") != "Admin":
            return jsonify(status="error", message="Authentication required."), 401
        conn, cursor, db_err = _open_db(get_db_connection, app)
        if db_err:
            return jsonify(status="ok", unread_count=0, items=[], message="Database unavailable; no events loaded.")
        try:
            items = _fetch_notifications(cursor, limit=25)
            return jsonify(
                status="ok",
                unread_count=sum(1 for n in items if not n["is_read"]),
                items=items,
            )
        except mysql.connector.Error:
            return jsonify(status="error", unread_count=0, items=[], message="Could not load notifications."), 503
        finally:
            _close_db(conn, cursor)

    @app.route("/admin/api/notifications/read", methods=["POST"])
    def admin_api_notifications_read():
        if session.get("role") != "Admin":
            return jsonify(status="error", message="Authentication required."), 401
        if not _csrf_valid():
            return jsonify(status="error", message="Invalid CSRF token."), 400
        payload = request.get_json(silent=True) or {}
        mark_all = bool(payload.get("mark_all"))
        nid = str(payload.get("id") or "").strip()

        read_ids = _read_notification_ids()
        conn, cursor, db_err = _open_db(get_db_connection, app)
        try:
            if mark_all and cursor is not None:
                for item in _fetch_notifications(cursor, limit=60):
                    read_ids.add(item["id"])
                if _table_exists(cursor, "notifications"):
                    cols = _table_columns(cursor, "notifications")
                    read_col = _first_col(cols, ("is_read", "read_status"))
                    if read_col:
                        cursor.execute(f"UPDATE notifications SET `{read_col}` = 1")
                        conn.commit()
            elif nid:
                read_ids.add(nid)
                if nid.startswith("db-") and cursor is not None and _table_exists(cursor, "notifications"):
                    cols = _table_columns(cursor, "notifications")
                    id_col = _first_col(cols, ("notification_id", "id"))
                    read_col = _first_col(cols, ("is_read", "read_status"))
                    raw_id = nid[3:]
                    if id_col and read_col and raw_id.isdigit():
                        cursor.execute(f"UPDATE notifications SET `{read_col}` = 1 WHERE `{id_col}` = %s", (int(raw_id),))
                        conn.commit()
            _save_read_notification_ids(read_ids)
        except mysql.connector.Error:
            if conn is not None:
                conn.rollback()
        finally:
            _close_db(conn, cursor)
        return jsonify(status="ok")
