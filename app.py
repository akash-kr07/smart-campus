import hashlib
import os
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory
from flask_socketio import SocketIO, join_room
from werkzeug.exceptions import BadRequest, HTTPException, RequestEntityTooLarge
from werkzeug.middleware.proxy_fix import ProxyFix

from category_suggester import suggest_category
from domain import (
    ALLOWED_STATUSES,
    DEPARTMENTS,
    PRIORITY_ORDER,
    classify_priority,
    hash_password,
    verify_password,
)
from mysql_store import MySQLStore, StoreIntegrityError


ROOT = Path(__file__).resolve().parent
UPLOADS_DIR = Path(os.environ.get("SCMS_UPLOADS_DIR", str(ROOT / "uploads"))).resolve()
MAX_REQUEST_SIZE = 6 * 1024 * 1024
MAX_PHOTO_SIZE = 5 * 1024 * 1024
SESSION_COOKIE = "scms_session"
SESSION_DURATION = timedelta(days=30)
PASSWORD_RESET_REQUEST_COOLDOWN = timedelta(minutes=10)
PROTECTED_PATHS = {
    "app.py",
    "domain.py",
    "mysql_store.py",
    "category_suggester.py",
    "server.py",
    "requirements.txt",
    ".env",
}
LOCAL_FRONTEND_ORIGINS = (
    "http://127.0.0.1:5500",
    "http://127.0.0.1:5501",
    "http://localhost:5500",
    "http://localhost:5501",
)


def socket_allowed_origins():
    configured_origins = os.environ.get("SCMS_SOCKET_ALLOWED_ORIGINS", "")
    extra_origins = tuple(
        origin.strip().rstrip("/")
        for origin in configured_origins.split(",")
        if origin.strip()
    )
    return LOCAL_FRONTEND_ORIGINS + extra_origins


class APIError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _session_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _json(payload, status=200, headers=None):
    response = jsonify(payload)
    response.status_code = status
    response.headers["Cache-Control"] = "no-store"
    for key, value in (headers or {}).items():
        response.headers[key] = value
    return response


def _payload():
    if request.mimetype == "multipart/form-data":
        payload = request.form.to_dict()
        photo = request.files.get("problem_photo")
        if photo and photo.filename:
            payload["problem_photo"] = {
                "filename": photo.filename,
                "content_type": photo.mimetype,
                "content": photo.read(MAX_PHOTO_SIZE + 1),
            }
        return payload
    try:
        value = request.get_json(silent=False)
    except BadRequest as exc:
        raise APIError(400, "Request body must contain valid JSON.") from exc
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise APIError(400, "Request body must contain a JSON object.")
    return value


app = Flask(__name__, static_folder=None)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST_SIZE
socketio = SocketIO(
    app,
    async_mode="threading",
    cors_allowed_origins=socket_allowed_origins(),
    logger=False,
    engineio_logger=False,
)


STORE = MySQLStore()


@app.after_request
def add_local_frontend_cors_headers(response):
    origin = request.headers.get("Origin")
    if request.path.startswith("/api/") and origin in LOCAL_FRONTEND_ORIGINS:
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
        response.headers["Access-Control-Allow-Headers"] = "Content-Type"
        response.headers.add("Vary", "Origin")
    return response


def _current_user(required=True):
    token = request.cookies.get(SESSION_COOKIE, "")
    user = STORE.get_session_user(_session_hash(token), datetime.now(timezone.utc).isoformat()) if token else None
    if not user and required:
        raise APIError(401, "Please log in first.")
    return user


def _notify_users(user_ids):
    for user_id in set(user_ids):
        socketio.emit("notification_update", {"user_id": user_id}, to="user:%s" % user_id)


def _save_photo(photo):
    if not photo:
        return ""
    if not isinstance(photo, dict):
        raise APIError(400, "Invalid photo upload.")
    content = photo.get("content", b"")
    if not content:
        return ""
    if len(content) > MAX_PHOTO_SIZE:
        raise APIError(400, "Photo must be 5MB or less.")
    mime_type = str(photo.get("content_type", "")).lower()
    signatures = {
        "image/jpeg": (".jpg", lambda data: data.startswith(b"\xff\xd8\xff")),
        "image/png": (".png", lambda data: data.startswith(b"\x89PNG\r\n\x1a\n")),
        "image/webp": (".webp", lambda data: data.startswith(b"RIFF") and data[8:12] == b"WEBP"),
    }
    if mime_type not in signatures or not signatures[mime_type][1](content):
        raise APIError(400, "Only valid JPG, PNG, and WEBP photos are allowed.")
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    filename = "complaint_" + uuid.uuid4().hex + signatures[mime_type][0]
    (UPLOADS_DIR / filename).write_bytes(content)
    return "uploads/" + filename


@app.errorhandler(APIError)
def handle_api_error(error):
    return _json({"status": "error", "message": error.message}, error.status)


@app.errorhandler(RequestEntityTooLarge)
def handle_request_too_large(_error):
    return _json({"status": "error", "message": "Request is too large."}, 413)


@app.errorhandler(HTTPException)
def handle_http_error(error):
    if request.path.startswith("/api/"):
        return _json({"status": "error", "message": error.description}, error.code or 500)
    return error


@app.errorhandler(Exception)
def handle_unexpected_error(error):
    app.logger.exception("Unhandled request error", exc_info=error)
    if request.path.startswith("/api/"):
        return _json(
            {"status": "error", "message": "An unexpected server error occurred."}, 500
        )
    return "An unexpected server error occurred.", 500


@socketio.on("connect")
def socket_connect(_auth=None):
    user = _current_user(required=False)
    if not user:
        return False
    join_room("user:%s" % user["id"])
    return True


@app.route("/api/register", methods=["POST"])
def register():
    payload = _payload()
    full_name = str(payload.get("full_name", payload.get("name", ""))).strip()
    email = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", ""))
    if not full_name or not email or not password:
        raise APIError(400, "Full name, email, and password are required.")
    if len(full_name) > 100 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise APIError(400, "Please enter a valid name and email address.")
    if len(password) > 256:
        raise APIError(400, "Password must be 256 characters or fewer.")
    try:
        user = STORE.create_user(
            {
                "full_name": full_name,
                "email": email,
                "password_hash": hash_password(password),
                "role": "student",
                "enrollment_no": str(payload.get("enrollment_no", "")).strip(),
                "department": str(payload.get("department", "")).strip(),
            }
        )
    except StoreIntegrityError as exc:
        raise APIError(409, "An account with this email already exists.") from exc
    return _json(
        {
            "status": "success",
            "message": "Student account created successfully! You can log in now.",
            "user": {
                "id": user["id"],
                "full_name": full_name,
                "email": email,
                "role": "student",
            },
        },
        201,
    )


@app.route("/api/login", methods=["POST"])
def login():
    payload = _payload()
    identifier = str(payload.get("email", "")).strip().lower()
    password = str(payload.get("password", ""))
    portal = str(payload.get("portal", "")).strip().lower()
    if not identifier or not password:
        raise APIError(400, "Admin ID or email and password are required.")
    if portal and portal not in {"admin", "student"}:
        raise APIError(400, "Please select a valid login portal.")
    user = STORE.find_login_user(identifier)
    if (
        not user
        or user.get("role", "").lower() not in {"admin", "student"}
        or not verify_password(password, user.get("password_hash", ""))
        or (portal and user["role"].lower() != portal)
    ):
        raise APIError(401, "Invalid email or password.")
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    expires_at = now + SESSION_DURATION
    STORE.create_session(
        _session_hash(token),
        user["id"],
        now.isoformat(timespec="seconds"),
        expires_at.isoformat(timespec="seconds"),
    )
    response = _json(
        {
            "status": "success",
            "message": "Login successful!",
            "role": user["role"],
            "user": {
                "id": user["id"],
                "full_name": user["full_name"],
                "email": user["email"],
                "role": user["role"],
            },
        }
    )
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(SESSION_DURATION.total_seconds()),
        httponly=True,
        secure=request.is_secure,
        samesite="Lax",
        path="/",
    )
    return response


@app.route("/api/password-reset/request", methods=["POST"])
def request_password_reset():
    payload = _payload()
    identifier = str(payload.get("identifier", "")).strip()
    if not identifier or len(identifier) > 254:
        raise APIError(400, "Enter your registered email or enrollment ID.")
    mobile_number = str(payload.get("mobile_number", "")).strip()
    mobile_digits = re.sub(r"\D", "", mobile_number)
    if (
        len(mobile_number) > 24
        or not re.fullmatch(r"\+[1-9][0-9\s().-]*", mobile_number)
        or not 11 <= len(mobile_digits) <= 15
    ):
        raise APIError(400, "Enter a valid WhatsApp number with country code (11 to 15 digits).")

    now = datetime.now(timezone.utc)
    created_at = now.isoformat(timespec="seconds")
    cooldown_since = (now - PASSWORD_RESET_REQUEST_COOLDOWN).isoformat(timespec="seconds")
    admin_ids = STORE.create_student_password_reset_request(
        identifier,
        mobile_number,
        uuid.uuid4().hex,
        created_at,
        cooldown_since,
    )
    if admin_ids is None:
        raise APIError(503, "No administrator is available to receive reset requests.")
    if admin_ids:
        _notify_users(admin_ids)
    generic_response = {
        "status": "success",
        "message": (
            "If a student account matches that ID, the campus administrator has been notified."
        ),
    }
    return _json(generic_response, 202)


@app.route("/api/admin/reset-student-password", methods=["POST"])
def reset_student_password():
    admin = _current_user()
    if admin["role"].lower() != "admin":
        raise APIError(403, "Only an administrator can reset student passwords.")
    payload = _payload()
    identifier = str(payload.get("identifier", "")).strip()
    password = str(payload.get("password", ""))
    if not identifier or len(identifier) > 254:
        raise APIError(400, "Enter the student's registered email or enrollment ID.")
    if len(password) < 8 or len(password) > 256:
        raise APIError(400, "Password must be between 8 and 256 characters.")
    student = STORE.admin_reset_student_password(identifier, hash_password(password))
    if not student:
        raise APIError(404, "No unique student account was found with that ID.")
    return _json({
        "status": "success",
        "message": (
            "Student password reset. Share the temporary password with the student "
            "through a verified channel."
        ),
    })


@app.route("/api/change-password", methods=["POST"])
def change_password():
    user = _current_user()
    payload = _payload()
    current_password = str(payload.get("current_password", ""))
    new_password = str(payload.get("new_password", ""))
    if not current_password:
        raise APIError(400, "Enter your current password.")
    if len(new_password) < 8 or len(new_password) > 256:
        raise APIError(400, "New password must be between 8 and 256 characters.")
    if not verify_password(current_password, user.get("password_hash", "")):
        raise APIError(401, "Current password is incorrect.")
    STORE.change_password(
        user["id"],
        hash_password(new_password),
        _session_hash(request.cookies.get(SESSION_COOKIE, "")),
    )
    return _json({"status": "success", "message": "Your password has been updated."})


@app.route("/api/logout", methods=["POST"])
def logout():
    token = request.cookies.get(SESSION_COOKIE, "")
    if token:
        STORE.delete_session(_session_hash(token))
    response = _json({"status": "success", "message": "Logged out successfully."})
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="Lax")
    return response


@app.route("/api/get_departments", methods=["GET"])
def get_departments():
    _current_user()
    return _json({"status": "success", "departments": DEPARTMENTS})


@app.route("/api/health", methods=["GET"])
def health():
    with STORE._connection() as connection:
        STORE._fetch_one(connection, "SELECT 1 AS healthy")
    return _json({"status": "success", "backend": "flask", "database": STORE.backend})


@app.route("/api/get_complaints", methods=["GET"])
def get_complaints():
    user = _current_user()
    if user["role"] not in {"admin", "student"}:
        raise APIError(403, "This account cannot view complaints.")
    status_filter = request.args.get("status", "").strip().lower()
    search = request.args.get("search", "").strip().lower()
    complaints = []
    for result in STORE.list_complaints(user):
        if status_filter and status_filter != "all" and result["status"].lower() != status_filter:
            continue
        searchable = " ".join(
            str(result.get(key, ""))
            for key in (
                "title", "description", "department", "category", "priority",
                "student_name", "student_email", "enrollment_no",
            )
        ).lower()
        if search and search not in searchable:
            continue
        complaints.append(result)
    if user["role"] == "admin":
        complaints.sort(
            key=lambda item: (
                PRIORITY_ORDER.get(
                    str(item.get("priority", "Medium")).casefold(), PRIORITY_ORDER["medium"]
                ),
                -item["id"],
            )
        )
    else:
        complaints.sort(key=lambda item: item["id"], reverse=True)
    stats = {
        "total": len(complaints),
        "pending": sum(item["status"].lower() == "pending" for item in complaints),
        "in_progress": sum(
            item["status"].lower() in {"reviewed", "assigned", "in progress"}
            for item in complaints
        ),
        "resolved": sum(item["status"].lower() == "resolved" for item in complaints),
    }
    return _json(
        {
            "status": "success",
            "role": user["role"],
            "user_name": user["full_name"],
            "user": {
                "id": user["id"],
                "full_name": user["full_name"],
                "department": user.get("department", ""),
            },
            "complaints": complaints,
            "stats": stats,
        }
    )


@app.route("/api/get_notifications", methods=["GET"])
def get_notifications():
    user = _current_user()
    return _json({"status": "success", **STORE.get_notifications(user)})


@app.route("/api/update_notification", methods=["POST"])
def update_notification():
    user = _current_user()
    payload = _payload()
    if payload.get("mark_all_read") is True:
        count = STORE.mark_all_notifications_read(user["id"])
        _notify_users([user["id"]])
        return _json(
            {
                "status": "success",
                "message": "Notifications marked as read.",
                "updated": count,
            }
        )
    try:
        notification_id = int(payload.get("notification_id", 0))
    except (TypeError, ValueError) as exc:
        raise APIError(400, "Valid notification ID is required.") from exc
    if notification_id <= 0:
        raise APIError(400, "Valid notification ID is required.")
    is_read = payload.get("is_read")
    if type(is_read) is not bool:
        raise APIError(400, "Notification read state must be true or false.")
    if not STORE.update_notification(user["id"], notification_id, is_read):
        raise APIError(404, "Notification not found.")
    _notify_users([user["id"]])
    return _json({"status": "success", "message": "Notification updated."})


@app.route("/api/submit_feedback", methods=["POST"])
def submit_feedback():
    user = _current_user()
    if user["role"] != "student":
        raise APIError(403, "Only students can submit complaint feedback.")
    payload = _payload()
    try:
        complaint_id = int(payload.get("complaint_id", 0))
    except (TypeError, ValueError) as exc:
        raise APIError(400, "Valid complaint ID is required.") from exc
    if complaint_id <= 0:
        raise APIError(400, "Valid complaint ID is required.")
    rating_value = payload.get("rating")
    try:
        rating = int(rating_value)
    except (TypeError, ValueError) as exc:
        raise APIError(400, "Select a rating from 1 to 5.") from exc
    if (
        isinstance(rating_value, bool)
        or str(rating_value).strip() != str(rating)
        or not 1 <= rating <= 5
    ):
        raise APIError(400, "Select a rating from 1 to 5.")
    comment = str(payload.get("comment", "")).strip()
    if len(comment) > 1000:
        raise APIError(400, "Feedback must be 1000 characters or fewer.")
    result = STORE.submit_feedback(complaint_id, user["id"], rating, comment)
    error_status = {
        "not_found": (404, "Complaint not found."),
        "forbidden": (403, "You can only leave feedback for your own complaint."),
        "not_resolved": (409, "Feedback is available after the complaint is resolved."),
        "already_submitted": (409, "Feedback has already been submitted for this complaint."),
    }
    if result.get("error") in error_status:
        status, message = error_status[result["error"]]
        raise APIError(status, message)
    _notify_users(STORE.get_role_user_ids("admin"))
    return _json(
        {"status": "success", "message": "Thank you for your feedback.", "feedback": result},
        201,
    )


@app.route("/api/create_complaint", methods=["POST"])
def create_complaint():
    user = _current_user()
    if user["role"] != "student":
        raise APIError(403, "Only students can submit complaints.")
    payload = _payload()
    title = str(payload.get("title", payload.get("subject", ""))).strip()
    description = str(payload.get("description", payload.get("details", ""))).strip()
    if not title or not description:
        raise APIError(400, "Complaint title and description are required.")
    department_id = str(payload.get("department_id", "")).strip()
    department = next(
        (item["name"] for item in DEPARTMENTS if str(item["id"]) == department_id), ""
    )
    if not department:
        raise APIError(400, "Please select a valid department.")
    category = str(payload.get("category", "")).strip() or "General"
    photo_path = _save_photo(payload.get("problem_photo"))
    priority = classify_priority(title, description, category)
    complaint = {
        "user_id": user["id"],
        "title": title,
        "department": department,
        "category": category,
        "description": description,
        "status": "Pending",
        "priority": priority,
        "admin_remark": "",
        "photo_path": photo_path,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    complaint_id = STORE.create_complaint(complaint)
    _notify_users([user["id"]] + STORE.get_role_user_ids("admin"))
    return _json(
        {
            "status": "success",
            "message": "Complaint submitted successfully!",
            "id": complaint_id,
            "priority": priority,
        },
        201,
    )


@app.route("/api/update_complaint", methods=["POST"])
def update_complaint():
    user = _current_user()
    if user["role"] != "admin":
        raise APIError(403, "Please log in as an admin.")
    payload = _payload()
    try:
        complaint_id = int(payload.get("complaint_id", payload.get("id", 0)))
    except (TypeError, ValueError) as exc:
        raise APIError(400, "Valid complaint ID is required.") from exc
    if complaint_id <= 0:
        raise APIError(400, "Valid complaint ID is required.")
    requested_status = str(payload.get("status", "Pending")).strip() or "Pending"
    normalized_status = requested_status.casefold()
    status = next(
        (value for value in ALLOWED_STATUSES if value.casefold() == normalized_status), None
    )
    if not status:
        raise APIError(400, "Please select a valid complaint status.")
    remark = str(payload.get("admin_remark", payload.get("remark", ""))).strip()
    if status == "Rejected" and not remark:
        raise APIError(400, "Please add a rejection reason for the student.")
    if not STORE.update_complaint(complaint_id, status, remark):
        raise APIError(404, "Complaint not found.")
    owner_id = STORE.get_complaint_owner(complaint_id)
    if owner_id:
        _notify_users([owner_id])
    return _json({"status": "success", "message": "Complaint updated successfully!"})


@app.route("/api/suggest_category", methods=["POST"])
def suggest_complaint_category():
    user = _current_user()
    if user["role"] != "student":
        raise APIError(403, "Only students can request category suggestions.")
    payload = _payload()
    title = str(payload.get("title", "")).strip()
    description = str(payload.get("description", "")).strip()
    if len(title) > 255 or len(description) > 5000:
        raise APIError(400, "Complaint text is too long to analyze.")
    return _json({"status": "success", "suggestion": suggest_category(title, description)})


@app.route("/", defaults={"relative_path": ""}, methods=["GET", "HEAD"])
@app.route("/<path:relative_path>", methods=["GET", "HEAD"])
def serve_project_file(relative_path):
    relative_path = relative_path or "index.html"
    if relative_path.startswith("uploads/"):
        return send_from_directory(
            str(UPLOADS_DIR), relative_path[len("uploads/"):], conditional=True
        )
    path_parts = Path(relative_path).parts
    protected_file = (
        Path(relative_path).suffix.lower() in {".py", ".sqlite", ".sqlite3", ".db", ".ini", ".log"}
        or any(part.startswith(".") for part in path_parts)
    )
    if (
        protected_file
        or relative_path in PROTECTED_PATHS
        or relative_path.startswith(("data/", "tests/", "__pycache__", ".git/"))
        or Path(relative_path).name in PROTECTED_PATHS
    ):
        raise APIError(404, "Page not found.")
    return send_from_directory(str(ROOT), relative_path, conditional=True)


if __name__ == "__main__":
    host = os.environ.get("SCMS_HOST", "127.0.0.1")
    port = int(os.environ.get("SCMS_PORT", "8000"))
    print("Smart Campus Flask API listening on http://%s:%d" % (host, port))
    print("%s database: %s on %s:%s" % (
        STORE.backend,
        STORE.settings["database"], STORE.settings["host"], STORE.settings["port"]
    ))
    socketio.run(app, host=host, port=port, debug=False, allow_unsafe_werkzeug=True)
