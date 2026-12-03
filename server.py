import json
import mimetypes
import os
import re
import secrets
import sqlite3
import threading
import traceback
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email.parser import BytesParser
from email.policy import default
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from urllib.parse import unquote

from domain import (
    ALLOWED_STATUSES,
    DEPARTMENTS,
    PASSWORD_ITERATIONS,
    PRIORITY_ORDER,
    PRIORITY_SLA,
    classify_priority,
    hash_password,
    verify_password,
)

ROOT = Path(__file__).resolve().parent
UPLOADS_DIR = ROOT / "uploads"
LEGACY_DATA_FILE = Path(os.environ.get("SCMS_DATA_FILE", ROOT / "data" / "store.json"))
DATABASE_FILE = Path(
    os.environ.get("SCMS_DB_FILE", str(LEGACY_DATA_FILE.with_suffix(".sqlite3")))
)
MAX_REQUEST_SIZE = 6 * 1024 * 1024
MAX_PHOTO_SIZE = 5 * 1024 * 1024
SESSIONS = {}
SESSIONS_LOCK = threading.Lock()

class APIError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


class SQLiteStore:
    def __init__(self, path, legacy_path):
        self.path = path
        self.legacy_path = legacy_path
        self.lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()
        self._migrate_legacy_json()
        self._backfill_complaint_status_history()
        self._ensure_default_admin()

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 10000")
        return connection

    @contextmanager
    def _connection(self):
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _initialize(self):
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    full_name TEXT NOT NULL,
                    email TEXT NOT NULL COLLATE NOCASE UNIQUE,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL,
                    admin_id TEXT UNIQUE,
                    enrollment_no TEXT NOT NULL DEFAULT '',
                    department TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS complaints (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL REFERENCES users(id),
                    title TEXT NOT NULL,
                    department TEXT NOT NULL,
                    category TEXT NOT NULL,
                    description TEXT NOT NULL,
                    status TEXT NOT NULL,
                    priority TEXT NOT NULL DEFAULT 'Medium',
                    admin_remark TEXT NOT NULL DEFAULT '',
                    photo_path TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    resolved_at TEXT
                );
                CREATE TABLE IF NOT EXISTS complaint_status_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    complaint_id INTEGER NOT NULL REFERENCES complaints(id) ON DELETE CASCADE,
                    status TEXT NOT NULL,
                    admin_remark TEXT NOT NULL DEFAULT '',
                    event_type TEXT NOT NULL,
                    changed_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS notifications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    recipient_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    complaint_id INTEGER REFERENCES complaints(id) ON DELETE CASCADE,
                    event_key TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    read_at TEXT,
                    UNIQUE(recipient_id, event_key)
                );
                CREATE TABLE IF NOT EXISTS complaint_feedback (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    complaint_id INTEGER NOT NULL UNIQUE REFERENCES complaints(id) ON DELETE CASCADE,
                    student_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
                    comment TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS complaints_user_id_idx ON complaints(user_id);
                CREATE INDEX IF NOT EXISTS complaints_department_idx ON complaints(department);
                CREATE INDEX IF NOT EXISTS complaints_status_idx ON complaints(status);
                CREATE INDEX IF NOT EXISTS complaint_status_history_complaint_idx
                    ON complaint_status_history(complaint_id, id);
                CREATE INDEX IF NOT EXISTS notifications_recipient_created_idx
                    ON notifications(recipient_id, created_at DESC, id DESC);
                """
            )
            complaint_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(complaints)")
            }
            if "priority" not in complaint_columns:
                connection.execute(
                    "ALTER TABLE complaints ADD COLUMN priority TEXT NOT NULL DEFAULT 'Medium'"
                )
                rows = connection.execute(
                    "SELECT id, title, description, category FROM complaints"
                ).fetchall()
                for row in rows:
                    priority = classify_priority(
                        row["title"], row["description"], row["category"]
                    )
                    connection.execute(
                        "UPDATE complaints SET priority = ? WHERE id = ?",
                        (priority, row["id"]),
                    )

    def _migrate_legacy_json(self):
        if not self.legacy_path.is_file():
            return
        try:
            data = json.loads(self.legacy_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError("Could not read the existing JSON data for SQLite migration.") from exc
        if not isinstance(data, dict) or not isinstance(data.get("users"), list) or not isinstance(data.get("complaints"), list):
            raise RuntimeError("The existing JSON data file has an invalid format.")

        with self.lock, self._connection() as connection:
            user_count = connection.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            if user_count:
                return
            try:
                for user in data["users"]:
                    connection.execute(
                        """
                        INSERT INTO users
                            (id, full_name, email, password_hash, role, admin_id, enrollment_no, department)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            user["id"],
                            user["full_name"],
                            user["email"],
                            user["password_hash"],
                            user.get("role", "student"),
                            user.get("admin_id"),
                            user.get("enrollment_no", ""),
                            user.get("department", ""),
                        ),
                    )
                for complaint in data["complaints"]:
                    connection.execute(
                        """
                        INSERT INTO complaints
                            (id, user_id, title, department, category, description, status, priority,
                             admin_remark, photo_path, created_at, resolved_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            complaint["id"],
                            complaint["user_id"],
                            complaint["title"],
                            complaint.get("department", ""),
                            complaint.get("category", "General"),
                            complaint["description"],
                            complaint.get("status", "Pending"),
                            classify_priority(
                                complaint["title"],
                                complaint["description"],
                                complaint.get("category", "General"),
                            ),
                            complaint.get("admin_remark", ""),
                            complaint.get("photo_path", ""),
                            complaint.get("created_at", datetime.now(timezone.utc).isoformat(timespec="seconds")),
                            complaint.get("resolved_at"),
                        ),
                    )
                for table, next_key in (("users", "next_user_id"), ("complaints", "next_complaint_id")):
                    next_id = int(data.get(next_key, 1))
                    updated = connection.execute(
                        "UPDATE sqlite_sequence SET seq = MAX(seq, ?) WHERE name = ?",
                        (next_id - 1, table),
                    )
                    if updated.rowcount == 0:
                        connection.execute(
                            "INSERT INTO sqlite_sequence(name, seq) VALUES (?, ?)",
                            (table, next_id - 1),
                        )
            except (KeyError, TypeError, ValueError, sqlite3.IntegrityError) as exc:
                raise RuntimeError("Could not migrate the existing JSON data into SQLite.") from exc

    def _backfill_complaint_status_history(self):
        with self.lock, self._connection() as connection:
            rows = connection.execute(
                """
                SELECT c.id, c.status, c.admin_remark, c.created_at, c.resolved_at
                FROM complaints c
                WHERE NOT EXISTS (
                    SELECT 1 FROM complaint_status_history h WHERE h.complaint_id = c.id
                )
                ORDER BY c.id
                """
            ).fetchall()
            for row in rows:
                connection.execute(
                    """
                    INSERT INTO complaint_status_history
                        (complaint_id, status, admin_remark, event_type, changed_at)
                    VALUES (?, 'Pending', 'Complaint registered', 'legacy_submitted', ?)
                    """,
                    (row["id"], row["created_at"]),
                )
                if row["status"].casefold() != "pending":
                    resolved_at = (
                        row["resolved_at"]
                        if row["status"].casefold() == "resolved" and row["resolved_at"]
                        else ""
                    )
                    connection.execute(
                        """
                        INSERT INTO complaint_status_history
                            (complaint_id, status, admin_remark, event_type, changed_at)
                        VALUES (?, ?, ?, 'legacy_snapshot', ?)
                        """,
                        (row["id"], row["status"], row["admin_remark"], resolved_at),
                    )

    def _ensure_default_admin(self):
        with self.lock, self._connection() as connection:
            exists = connection.execute("SELECT 1 FROM users LIMIT 1").fetchone()
            if exists:
                return
            connection.execute(
                """
                INSERT INTO users
                    (full_name, email, password_hash, role, admin_id, enrollment_no, department)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                ("Campus Admin", "admin@campus.edu", hash_password("54321"), "admin", "12345", "", ""),
            )

    @staticmethod
    def _user_dict(row):
        return dict(row) if row else None

    def get_user(self, user_id):
        with self.lock, self._connection() as connection:
            row = connection.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
            return self._user_dict(row)

    def find_login_user(self, identifier):
        with self.lock, self._connection() as connection:
            row = connection.execute(
                """
                SELECT * FROM users
                WHERE email = ? OR (role = 'admin' AND admin_id = ?)
                LIMIT 1
                """,
                (identifier, identifier),
            ).fetchone()
            return self._user_dict(row)

    def create_user(self, user):
        with self.lock, self._connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO users
                    (full_name, email, password_hash, role, admin_id, enrollment_no, department)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user["full_name"],
                    user["email"],
                    user["password_hash"],
                    user["role"],
                    user.get("admin_id"),
                    user.get("enrollment_no", ""),
                    user.get("department", ""),
                ),
            )
            user["id"] = cursor.lastrowid
            return dict(user)

    def list_complaints(self, user):
        with self.lock, self._connection() as connection:
            complaint_query = """
                SELECT c.id, c.user_id, c.title, c.department, c.category,
                       c.description, c.status, c.priority, c.admin_remark,
                       c.photo_path, c.created_at, c.resolved_at,
                       u.full_name AS student_name, u.email AS student_email,
                       u.enrollment_no AS enrollment_no
                FROM complaints c
                LEFT JOIN users u ON u.id = c.user_id
            """
            if user["role"] == "admin":
                rows = connection.execute(complaint_query).fetchall()
                history_rows = connection.execute(
                    """
                    SELECT complaint_id, status, admin_remark, event_type, changed_at
                    FROM complaint_status_history
                    ORDER BY complaint_id, id
                    """
                ).fetchall()
            else:
                rows = connection.execute(
                    complaint_query + " WHERE c.user_id = ?",
                    (user["id"],),
                ).fetchall()
                history_rows = connection.execute(
                    """
                    SELECT h.complaint_id, h.status, h.admin_remark, h.event_type, h.changed_at
                    FROM complaint_status_history h
                    JOIN complaints c ON c.id = h.complaint_id
                    WHERE c.user_id = ?
                    ORDER BY h.complaint_id, h.id
                    """,
                    (user["id"],),
                ).fetchall()

            timelines = {}
            for event in history_rows:
                timelines.setdefault(event["complaint_id"], []).append(
                    {
                        "status": event["status"],
                        "admin_remark": event["admin_remark"],
                        "event_type": event["event_type"],
                        "changed_at": event["changed_at"],
                    }
                )
            if user["role"] == "admin":
                feedback_rows = connection.execute(
                    """
                    SELECT complaint_id, rating, comment, created_at
                    FROM complaint_feedback
                    ORDER BY complaint_id
                    """
                ).fetchall()
            elif user["role"] == "student":
                feedback_rows = connection.execute(
                    """
                    SELECT f.complaint_id, f.rating, f.comment, f.created_at
                    FROM complaint_feedback f
                    JOIN complaints c ON c.id = f.complaint_id
                    WHERE c.user_id = ?
                    """,
                    (user["id"],),
                ).fetchall()
            else:
                feedback_rows = []
            feedback_by_complaint = {
                row["complaint_id"]: {
                    "rating": row["rating"],
                    "comment": row["comment"],
                    "created_at": row["created_at"],
                }
                for row in feedback_rows
            }
            complaints = []
            for row in rows:
                complaint = dict(row)
                complaint["timeline"] = timelines.get(complaint["id"], [])
                complaint["feedback"] = feedback_by_complaint.get(complaint["id"])
                complaints.append(complaint)
            return complaints

    @staticmethod
    def _create_notifications(
        connection,
        recipient_ids,
        complaint_id,
        event_key,
        event_type,
        title,
        message,
        created_at,
    ):
        for recipient_id in set(recipient_ids):
            connection.execute(
                """
                INSERT OR IGNORE INTO notifications
                    (recipient_id, complaint_id, event_key, event_type, title, message, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (recipient_id, complaint_id, event_key, event_type, title, message, created_at),
            )

    @staticmethod
    def _admin_ids(connection):
        return [
            row["id"]
            for row in connection.execute(
                "SELECT id FROM users WHERE lower(role) = 'admin'"
            ).fetchall()
        ]

    def create_complaint(self, complaint):
        with self.lock, self._connection() as connection:
            cursor = connection.execute(
                """
                INSERT INTO complaints
                    (user_id, title, department, category, description, status, priority,
                     admin_remark, photo_path, created_at, resolved_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    complaint["user_id"],
                    complaint["title"],
                    complaint["department"],
                    complaint["category"],
                    complaint["description"],
                    complaint["status"],
                    complaint["priority"],
                    complaint["admin_remark"],
                    complaint["photo_path"],
                    complaint["created_at"],
                    complaint.get("resolved_at"),
                ),
            )
            complaint_id = cursor.lastrowid
            connection.execute(
                """
                INSERT INTO complaint_status_history
                    (complaint_id, status, admin_remark, event_type, changed_at)
                VALUES (?, ?, ?, 'submitted', ?)
                """,
                (
                    complaint_id,
                    complaint["status"],
                    complaint["admin_remark"] or "Complaint registered",
                    complaint["created_at"],
                ),
            )
            student = connection.execute(
                "SELECT full_name FROM users WHERE id = ?", (complaint["user_id"],)
            ).fetchone()
            student_name = student["full_name"] if student else "A student"
            self._create_notifications(
                connection,
                [complaint["user_id"]],
                complaint_id,
                "complaint:%d:submitted" % complaint_id,
                "complaint_submitted",
                "Complaint submitted",
                "Your complaint #%d was submitted successfully." % complaint_id,
                complaint["created_at"],
            )
            admin_ids = self._admin_ids(connection)
            self._create_notifications(
                connection,
                admin_ids,
                complaint_id,
                "complaint:%d:new" % complaint_id,
                "new_complaint",
                "New complaint",
                "Complaint #%d, %s, was submitted by %s." % (
                    complaint_id,
                    complaint["title"],
                    student_name,
                ),
                complaint["created_at"],
            )
            if complaint["priority"].casefold() == "urgent":
                self._create_notifications(
                    connection,
                    admin_ids,
                    complaint_id,
                    "complaint:%d:urgent" % complaint_id,
                    "urgent_complaint",
                    "Urgent complaint",
                    "Urgent complaint #%d: %s (%s)." % (
                        complaint_id,
                        complaint["title"],
                        complaint["department"],
                    ),
                    complaint["created_at"],
                )
            return complaint_id

    def update_complaint(self, complaint_id, status, remark):
        with self.lock, self._connection() as connection:
            row = connection.execute(
                """
                SELECT user_id, title, status, admin_remark, resolved_at
                FROM complaints WHERE id = ?
                """,
                (complaint_id,),
            ).fetchone()
            if not row:
                return False
            status_changed = row["status"].casefold() != status.casefold()
            remark_changed = row["admin_remark"] != remark
            if not status_changed and not remark_changed:
                return True
            changed_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            resolved_at = None
            if status == "Resolved":
                resolved_at = (
                    changed_at
                    if row["status"].casefold() != "resolved"
                    else row["resolved_at"]
                )
            connection.execute(
                "UPDATE complaints SET status = ?, admin_remark = ?, resolved_at = ? WHERE id = ?",
                (status, remark, resolved_at, complaint_id),
            )
            history_type = "status_changed" if status_changed else "remark_updated"
            history_cursor = connection.execute(
                """
                INSERT INTO complaint_status_history
                    (complaint_id, status, admin_remark, event_type, changed_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (complaint_id, status, remark, history_type, changed_at),
            )
            if status_changed:
                status_titles = {
                    "Reviewed": "Complaint reviewed",
                    "Assigned": "Complaint assigned",
                    "In Progress": "Complaint in progress",
                    "Resolved": "Complaint resolved",
                    "Rejected": "Complaint rejected",
                    "Pending": "Complaint status updated",
                }
                notification_title = status_titles[status]
                message = "Complaint #%d (%s) is now %s." % (
                    complaint_id,
                    row["title"],
                    status,
                )
                notification_type = "complaint_status"
            else:
                notification_title = "Complaint updated"
                message = "Admin added an update to complaint #%d: %s" % (
                    complaint_id,
                    remark,
                )
                notification_type = "complaint_remark"
            if remark:
                message += " " + remark
            self._create_notifications(
                connection,
                [row["user_id"]],
                complaint_id,
                "complaint:%d:update:%d" % (complaint_id, history_cursor.lastrowid),
                notification_type,
                notification_title,
                message,
                changed_at,
            )
            return True

    def _record_overdue_notifications(self, connection, now):
        admins = self._admin_ids(connection)
        if not admins:
            return
        complaints = connection.execute(
            """
            SELECT id, title, priority, created_at
            FROM complaints
            WHERE lower(status) NOT IN ('resolved', 'rejected')
            """
        ).fetchall()
        for complaint in complaints:
            try:
                created_at = datetime.fromisoformat(
                    complaint["created_at"].replace("Z", "+00:00")
                )
            except ValueError:
                print("Skipping overdue check for complaint #%d: invalid creation date." % complaint["id"])
                continue
            if created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            priority = complaint["priority"].casefold()
            sla = PRIORITY_SLA.get(priority, PRIORITY_SLA["medium"])
            if now < created_at + sla:
                continue
            self._create_notifications(
                connection,
                admins,
                complaint["id"],
                "complaint:%d:overdue" % complaint["id"],
                "overdue_complaint",
                "Overdue complaint",
                "Complaint #%d (%s) is overdue for its %s priority SLA." % (
                    complaint["id"],
                    complaint["title"],
                    priority.title(),
                ),
                now.isoformat(timespec="seconds"),
            )

    def get_notifications(self, user, limit=100):
        now = datetime.now(timezone.utc)
        with self.lock, self._connection() as connection:
            if user["role"] == "admin":
                self._record_overdue_notifications(connection, now)
            rows = connection.execute(
                """
                SELECT id, complaint_id, event_type, title, message, created_at, read_at
                FROM notifications
                WHERE recipient_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (user["id"], limit),
            ).fetchall()
            unread_count = connection.execute(
                "SELECT COUNT(*) FROM notifications WHERE recipient_id = ? AND read_at IS NULL",
                (user["id"],),
            ).fetchone()[0]
            return {
                "notifications": [
                    {
                        "id": row["id"],
                        "complaint_id": row["complaint_id"],
                        "event_type": row["event_type"],
                        "title": row["title"],
                        "message": row["message"],
                        "created_at": row["created_at"],
                        "read_at": row["read_at"],
                        "is_read": row["read_at"] is not None,
                    }
                    for row in rows
                ],
                "unread_count": unread_count,
            }

    def update_notification(self, user_id, notification_id, is_read):
        read_at = datetime.now(timezone.utc).isoformat(timespec="seconds") if is_read else None
        with self.lock, self._connection() as connection:
            cursor = connection.execute(
                """
                UPDATE notifications SET read_at = ?
                WHERE id = ? AND recipient_id = ?
                """,
                (read_at, notification_id, user_id),
            )
            return cursor.rowcount > 0

    def mark_all_notifications_read(self, user_id):
        read_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.lock, self._connection() as connection:
            cursor = connection.execute(
                """
                UPDATE notifications SET read_at = ?
                WHERE recipient_id = ? AND read_at IS NULL
                """,
                (read_at, user_id),
            )
            return cursor.rowcount

    def submit_feedback(self, complaint_id, student_id, rating, comment):
        with self.lock, self._connection() as connection:
            complaint = connection.execute(
                """
                SELECT user_id, status, title FROM complaints WHERE id = ?
                """,
                (complaint_id,),
            ).fetchone()
            if not complaint:
                return {"error": "not_found"}
            if complaint["user_id"] != student_id:
                return {"error": "forbidden"}
            if complaint["status"].casefold() != "resolved":
                return {"error": "not_resolved"}
            existing = connection.execute(
                "SELECT id FROM complaint_feedback WHERE complaint_id = ?",
                (complaint_id,),
            ).fetchone()
            if existing:
                return {"error": "already_submitted"}
            created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            cursor = connection.execute(
                """
                INSERT INTO complaint_feedback
                    (complaint_id, student_id, rating, comment, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (complaint_id, student_id, rating, comment, created_at),
            )
            feedback_id = cursor.lastrowid
            message = "Student rated complaint #%d (%s) %d/5." % (
                complaint_id,
                complaint["title"],
                rating,
            )
            if comment:
                message += " Feedback: " + comment
            self._create_notifications(
                connection,
                self._admin_ids(connection),
                complaint_id,
                "feedback:%d" % feedback_id,
                "student_feedback",
                "Student feedback received",
                message,
                created_at,
            )
            return {
                "id": feedback_id,
                "rating": rating,
                "comment": comment,
                "created_at": created_at,
            }


STORE = SQLiteStore(DATABASE_FILE, LEGACY_DATA_FILE)


class RequestHandler(BaseHTTPRequestHandler):
    server_version = "SmartCampusPython/1.0"

    def log_message(self, format_string, *args):
        print("%s - %s" % (self.address_string(), format_string % args))

    def _cors_headers(self):
        origin = self.headers.get("Origin", "")
        parsed = urlsplit(origin)
        if parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"}:
            return {
                "Access-Control-Allow-Origin": origin,
                "Access-Control-Allow-Credentials": "true",
                "Vary": "Origin",
            }
        return {}

    def _send_json(self, status, payload, extra_headers=None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for key, value in self._cors_headers().items():
            self.send_header(key, value)
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def _handle_errors(self, callback):
        try:
            callback()
        except APIError as exc:
            self._send_json(exc.status, {"status": "error", "message": exc.message})
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            traceback.print_exc()
            self._send_json(500, {"status": "error", "message": "An unexpected server error occurred."})

    def do_OPTIONS(self):
        self.send_response(204)
        for key, value in self._cors_headers().items():
            self.send_header(key, value)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Access-Control-Max-Age", "600")
        self.end_headers()

    def do_GET(self):
        request = urlsplit(self.path)
        if request.path.startswith("/api/"):
            self._handle_errors(self._route_get)
        else:
            self._handle_errors(lambda: self._serve_static(request.path))

    def do_HEAD(self):
        request = urlsplit(self.path)
        if request.path.startswith("/api/"):
            self._send_json(405, {"status": "error", "message": "Method not allowed."})
            return
        try:
            relative_path = unquote(request.path).lstrip("/") or "index.html"
            file_path = (ROOT / relative_path).resolve()
            file_path.relative_to(ROOT.resolve())
            if not file_path.is_file():
                raise APIError(404, "Page not found.")
            content_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(file_path.stat().st_size))
            self.end_headers()
        except (APIError, OSError, ValueError):
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        self._handle_errors(self._route_write)

    def do_PUT(self):
        self._handle_errors(self._route_write)

    def _serve_static(self, request_path):
        relative_path = unquote(request_path).lstrip("/")
        if not relative_path:
            relative_path = "index.html"
        try:
            file_path = (ROOT / relative_path).resolve()
            file_path.relative_to(ROOT.resolve())
        except (OSError, ValueError):
            raise APIError(404, "Page not found.")
        if not file_path.is_file():
            raise APIError(404, "Page not found.")
        if relative_path.startswith(("data/", "api/", "database/", "__pycache__/")):
            raise APIError(404, "Page not found.")
        if file_path.name == "server.py":
            raise APIError(404, "Page not found.")
        body = file_path.read_bytes()
        content_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def _route_get(self):
        request = urlsplit(self.path)
        if request.path == "/api/get_departments":
            self._current_user()
            self._send_json(200, {"status": "success", "departments": DEPARTMENTS})
            return
        if request.path == "/api/get_complaints":
            user = self._current_user()
            query = parse_qs(request.query)
            self._get_complaints(user, query)
            return
        if request.path == "/api/get_notifications":
            user = self._current_user()
            payload = STORE.get_notifications(user)
            self._send_json(200, {"status": "success", **payload})
            return
        self._send_json(404, {"status": "error", "message": "API endpoint not found."})

    def _route_write(self):
        request = urlsplit(self.path)
        if request.path == "/api/register":
            self._register()
        elif request.path == "/api/login":
            self._login()
        elif request.path == "/api/logout":
            self._logout()
        elif request.path == "/api/create_complaint":
            self._create_complaint()
        elif request.path == "/api/update_complaint":
            self._update_complaint()
        elif request.path == "/api/update_notification":
            self._update_notification()
        elif request.path == "/api/submit_feedback":
            self._submit_feedback()
        else:
            self._send_json(404, {"status": "error", "message": "API endpoint not found."})

    def _read_payload(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise APIError(400, "Invalid request size.") from exc
        if length < 0 or length > MAX_REQUEST_SIZE:
            raise APIError(413, "Request is too large.")
        body = self.rfile.read(length)
        content_type = self.headers.get("Content-Type", "")
        if content_type.lower().startswith("multipart/form-data"):
            message = BytesParser(policy=default).parsebytes(
                b"Content-Type: " + content_type.encode("utf-8") + b"\r\nMIME-Version: 1.0\r\n\r\n" + body
            )
            values = {}
            for part in message.iter_parts():
                name = part.get_param("name", header="content-disposition")
                if not name:
                    continue
                content = part.get_payload(decode=True) or b""
                filename = part.get_filename()
                if filename:
                    values[name] = {"filename": filename, "content_type": part.get_content_type(), "content": content}
                else:
                    charset = part.get_content_charset() or "utf-8"
                    values[name] = content.decode(charset, errors="replace")
            return values
        if not body:
            return {}
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise APIError(400, "Request body must contain valid JSON.") from exc
        if not isinstance(payload, dict):
            raise APIError(400, "Request body must be a JSON object.")
        return payload

    def _current_user(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except Exception:
            cookie = SimpleCookie()
        morsel = cookie.get("scms_session")
        token = morsel.value if morsel else ""
        with SESSIONS_LOCK:
            user_id = SESSIONS.get(token)
        if not user_id:
            raise APIError(401, "Please log in first.")
        user = STORE.get_user(user_id)
        if not user:
            with SESSIONS_LOCK:
                SESSIONS.pop(token, None)
            raise APIError(401, "Please log in first.")
        return user

    def _register(self):
        payload = self._read_payload()
        full_name = str(payload.get("full_name", payload.get("name", ""))).strip()
        email = str(payload.get("email", "")).strip().lower()
        password = str(payload.get("password", ""))
        if not full_name or not email or not password:
            raise APIError(400, "Full name, email, and password are required.")
        if len(full_name) > 100 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise APIError(400, "Please enter a valid name and email address.")
        if len(password) > 256:
            raise APIError(400, "Password must be 256 characters or fewer.")
        user = {
            "full_name": full_name,
            "email": email,
            "password_hash": hash_password(password),
            "role": "student",
            "enrollment_no": str(payload.get("enrollment_no", "")).strip(),
            "department": str(payload.get("department", "")).strip(),
        }
        try:
            user = STORE.create_user(user)
        except sqlite3.IntegrityError as exc:
            raise APIError(409, "An account with this email already exists.") from exc
        self._send_json(
            201,
            {
                "status": "success",
                "message": "Student account created successfully! You can log in now.",
                "user": {"id": user["id"], "full_name": full_name, "email": email, "role": "student"},
            },
        )

    def _login(self):
        payload = self._read_payload()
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
        with SESSIONS_LOCK:
            SESSIONS[token] = user["id"]
        self._send_json(
            200,
            {
                "status": "success",
                "message": "Login successful!",
                "role": user["role"],
                "user": {"id": user["id"], "full_name": user["full_name"], "email": user["email"], "role": user["role"]},
            },
            {"Set-Cookie": "scms_session=%s; HttpOnly; Path=/; SameSite=Lax" % token},
        )

    def _logout(self):
        cookie = SimpleCookie()
        cookie.load(self.headers.get("Cookie", ""))
        morsel = cookie.get("scms_session")
        if morsel:
            with SESSIONS_LOCK:
                SESSIONS.pop(morsel.value, None)
        self._send_json(
            200,
            {"status": "success", "message": "Logged out successfully."},
            {"Set-Cookie": "scms_session=; HttpOnly; Path=/; SameSite=Lax; Max-Age=0"},
        )

    def _get_complaints(self, user, query):
        if user["role"] not in {"admin", "student"}:
            raise APIError(403, "This account cannot view complaints.")
        status_filter = query.get("status", [""])[0].strip().lower()
        search = query.get("search", [""])[0].strip().lower()
        complaints = []
        for result in STORE.list_complaints(user):
            if status_filter and status_filter != "all" and result["status"].lower() != status_filter:
                continue
            searchable = " ".join(
                str(result.get(key, ""))
                for key in (
                    "title",
                    "description",
                    "department",
                    "category",
                    "priority",
                    "student_name",
                    "student_email",
                    "enrollment_no",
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
        self._send_json(
            200,
            {
                "status": "success",
                "role": user["role"],
                "user_name": user["full_name"],
                "user": {"id": user["id"], "full_name": user["full_name"], "department": user.get("department", "")},
                "complaints": complaints,
                "stats": stats,
            },
        )

    def _save_photo(self, photo):
        if not photo:
            return ""
        if not isinstance(photo, dict):
            raise APIError(400, "Invalid photo upload.")
        if not photo.get("content"):
            return ""
        content = photo["content"]
        mime_type = photo.get("content_type", "").lower()
        signatures = {
            "image/jpeg": (".jpg", lambda data: data.startswith(b"\xff\xd8\xff")),
            "image/png": (".png", lambda data: data.startswith(b"\x89PNG\r\n\x1a\n")),
            "image/webp": (".webp", lambda data: data.startswith(b"RIFF") and data[8:12] == b"WEBP"),
        }
        if len(content) > MAX_PHOTO_SIZE:
            raise APIError(400, "Photo must be 5MB or less.")
        if mime_type not in signatures or not signatures[mime_type][1](content):
            raise APIError(400, "Only valid JPG, PNG, and WEBP photos are allowed.")
        UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
        filename = "complaint_" + uuid.uuid4().hex + signatures[mime_type][0]
        (UPLOADS_DIR / filename).write_bytes(content)
        return "uploads/" + filename

    def _update_notification(self):
        user = self._current_user()
        payload = self._read_payload()
        if payload.get("mark_all_read") is True:
            count = STORE.mark_all_notifications_read(user["id"])
            self._send_json(
                200,
                {"status": "success", "message": "Notifications marked as read.", "updated": count},
            )
            return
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
        self._send_json(200, {"status": "success", "message": "Notification updated."})

    def _submit_feedback(self):
        user = self._current_user()
        if user["role"] != "student":
            raise APIError(403, "Only students can submit complaint feedback.")
        payload = self._read_payload()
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
        if isinstance(rating_value, bool) or str(rating_value).strip() != str(rating) or not 1 <= rating <= 5:
            raise APIError(400, "Select a rating from 1 to 5.")
        comment = str(payload.get("comment", "")).strip()
        if len(comment) > 1000:
            raise APIError(400, "Feedback must be 1000 characters or fewer.")
        result = STORE.submit_feedback(complaint_id, user["id"], rating, comment)
        if result.get("error") == "not_found":
            raise APIError(404, "Complaint not found.")
        if result.get("error") == "forbidden":
            raise APIError(403, "You can only leave feedback for your own complaint.")
        if result.get("error") == "not_resolved":
            raise APIError(409, "Feedback is available after the complaint is resolved.")
        if result.get("error") == "already_submitted":
            raise APIError(409, "Feedback has already been submitted for this complaint.")
        self._send_json(
            201,
            {"status": "success", "message": "Thank you for your feedback.", "feedback": result},
        )

    def _create_complaint(self):
        user = self._current_user()
        if user["role"] != "student":
            raise APIError(403, "Only students can submit complaints.")
        payload = self._read_payload()
        title = str(payload.get("title", payload.get("subject", ""))).strip()
        description = str(payload.get("description", payload.get("details", ""))).strip()
        if not title or not description:
            raise APIError(400, "Complaint title and description are required.")
        department_id = str(payload.get("department_id", "")).strip()
        department = next((item["name"] for item in DEPARTMENTS if str(item["id"]) == department_id), "")
        if not department:
            raise APIError(400, "Please select a valid department.")
        photo_path = self._save_photo(payload.get("problem_photo"))
        category = str(payload.get("category", "")).strip() or "General"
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
        self._send_json(
            201,
            {
                "status": "success",
                "message": "Complaint submitted successfully!",
                "id": complaint_id,
                "priority": priority,
            },
        )

    def _update_complaint(self):
        user = self._current_user()
        if user["role"] != "admin":
            raise APIError(403, "Please log in as an admin.")
        payload = self._read_payload()
        try:
            complaint_id = int(payload.get("complaint_id", payload.get("id", 0)))
        except (TypeError, ValueError) as exc:
            raise APIError(400, "Valid complaint ID is required.") from exc
        if complaint_id <= 0:
            raise APIError(400, "Valid complaint ID is required.")
        status = str(payload.get("status", "Pending")).strip() or "Pending"
        if status.lower() not in {value.lower() for value in ALLOWED_STATUSES}:
            raise APIError(400, "Please select a valid complaint status.")
        status = next(value for value in ALLOWED_STATUSES if value.lower() == status.lower())
        remark = str(payload.get("admin_remark", payload.get("remark", ""))).strip()
        if status == "Rejected" and not remark:
            raise APIError(400, "Please add a rejection reason for the student.")
        if not STORE.update_complaint(complaint_id, status, remark):
            raise APIError(404, "Complaint not found.")
        self._send_json(200, {"status": "success", "message": "Complaint updated successfully!"})


if __name__ == "__main__":
    host = os.environ.get("SCMS_HOST", "127.0.0.1")
    port = int(os.environ.get("SCMS_PORT", "8000"))
    server = ThreadingHTTPServer((host, port), RequestHandler)
    print("Smart Campus API listening on http://%s:%d" % (host, port))
    print("Default admin login: ID 12345 / password 54321")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Smart Campus API.")
    finally:
        server.server_close()
