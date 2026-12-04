import os
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlsplit

import mysql.connector
import psycopg2
from psycopg2 import pool as postgres_pool
from psycopg2.extras import RealDictCursor
from mysql.connector.pooling import MySQLConnectionPool

from domain import PRIORITY_SLA, classify_priority, hash_password


ROOT = Path(__file__).resolve().parent
DEFAULT_SQLITE_FILE = ROOT / "data" / "store.sqlite3"
MIGRATION_KEY = "sqlite-import-v1"
StoreIntegrityError = (mysql.connector.IntegrityError, psycopg2.IntegrityError)


def mysql_settings():
    database = os.environ.get("SCMS_MYSQL_DATABASE", "smart_campus_portal").strip()
    if not re.fullmatch(r"[A-Za-z0-9_]+", database):
        raise RuntimeError("SCMS_MYSQL_DATABASE must contain only letters, numbers, and underscores.")
    create_database_value = os.environ.get("SCMS_MYSQL_CREATE_DATABASE", "true").strip().lower()
    if create_database_value not in {"1", "true", "yes", "on", "0", "false", "no", "off"}:
        raise RuntimeError("SCMS_MYSQL_CREATE_DATABASE must be true or false.")
    return {
        "host": os.environ.get("SCMS_MYSQL_HOST", "127.0.0.1"),
        "port": int(os.environ.get("SCMS_MYSQL_PORT", "3307")),
        "user": os.environ.get("SCMS_MYSQL_USER", "root"),
        "password": os.environ.get("SCMS_MYSQL_PASSWORD", ""),
        "database": database,
        "create_database": create_database_value in {"1", "true", "yes", "on"},
        "charset": "utf8mb4",
        "collation": "utf8mb4_unicode_ci",
        "connection_timeout": 5,
    }


class MySQLStore:
    def __init__(self, sqlite_path=None, settings=None):
        self.database_url = os.environ.get("DATABASE_URL", "").strip()
        self.backend = "postgresql" if self.database_url else "mysql"
        if self.backend == "postgresql":
            parsed_url = urlsplit(self.database_url)
            self.settings = {
                "database": unquote(parsed_url.path.lstrip("/")),
                "host": parsed_url.hostname or "localhost",
                "port": parsed_url.port or 5432,
            }
        else:
            self.settings = settings or mysql_settings()
        self.sqlite_path = Path(sqlite_path or os.environ.get("SCMS_SQLITE_FILE", DEFAULT_SQLITE_FILE))
        if self.backend == "postgresql":
            postgres_dsn = (
                "postgresql://" + self.database_url[len("postgres://"):]
                if self.database_url.startswith("postgres://")
                else self.database_url
            )
            self.pool = postgres_pool.ThreadedConnectionPool(
                1, 8, postgres_dsn, connect_timeout=5
            )
        else:
            self._ensure_database()
            pool_settings = dict(self.settings)
            pool_settings.pop("create_database")
            self.pool = MySQLConnectionPool(
                pool_name="smart_campus_" + uuid.uuid4().hex[:10],
                pool_size=8,
                pool_reset_session=True,
                **pool_settings,
            )
        self._initialize_schema()
        self._import_sqlite_once()
        if self.backend == "postgresql":
            self._sync_postgres_sequences()
        self._backfill_complaint_status_history()
        self._ensure_default_admin()

    def _ensure_database(self):
        if not self.settings["create_database"]:
            return
        connection_settings = dict(self.settings)
        database = connection_settings.pop("database")
        connection_settings.pop("create_database")
        try:
            connection = mysql.connector.connect(**connection_settings)
            cursor = connection.cursor()
            cursor.execute(
                "CREATE DATABASE IF NOT EXISTS `%s` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                % database
            )
            connection.commit()
        except mysql.connector.Error as exc:
            raise RuntimeError(
                "Cannot connect to MySQL at %s:%s. Check that the database server is running and "
                "SCMS_MYSQL_HOST, SCMS_MYSQL_PORT, SCMS_MYSQL_USER, and SCMS_MYSQL_PASSWORD."
                % (self.settings["host"], self.settings["port"])
            ) from exc
        finally:
            if "cursor" in locals():
                cursor.close()
            if "connection" in locals():
                connection.close()

    @contextmanager
    def _connection(self):
        connection = (
            self.pool.getconn()
            if self.backend == "postgresql"
            else self.pool.get_connection()
        )
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            if self.backend == "postgresql":
                self.pool.putconn(connection)
            else:
                connection.close()

    @staticmethod
    def _execute(connection, query, params=()):
        cursor = connection.cursor()
        try:
            is_postgresql = hasattr(connection, "get_dsn_parameters")
            if is_postgresql:
                if "INSERT IGNORE INTO notifications" in query:
                    query = query.replace(
                        "INSERT IGNORE INTO notifications",
                        "INSERT INTO notifications",
                    ).rstrip() + " ON CONFLICT (recipient_id, event_key) DO NOTHING"
                if re.match(
                    r"\s*INSERT\s+INTO\s+(users|complaints|complaint_status_history|complaint_feedback)\b",
                    query,
                    re.IGNORECASE,
                ) and "RETURNING" not in query.upper():
                    query = query.rstrip().rstrip(";") + " RETURNING id"
            cursor.execute(query, params)
            if is_postgresql and "RETURNING ID" in query.upper():
                result = cursor.fetchone()
                return (result[0] if result else None), cursor.rowcount
            return getattr(cursor, "lastrowid", None), cursor.rowcount
        finally:
            cursor.close()

    @staticmethod
    def _fetch_one(connection, query, params=()):
        cursor = (
            connection.cursor(cursor_factory=RealDictCursor)
            if hasattr(connection, "get_dsn_parameters")
            else connection.cursor(dictionary=True)
        )
        try:
            cursor.execute(query, params)
            return cursor.fetchone()
        finally:
            cursor.close()

    @staticmethod
    def _fetch_all(connection, query, params=()):
        cursor = (
            connection.cursor(cursor_factory=RealDictCursor)
            if hasattr(connection, "get_dsn_parameters")
            else connection.cursor(dictionary=True)
        )
        try:
            cursor.execute(query, params)
            return cursor.fetchall()
        finally:
            cursor.close()

    def _initialize_schema(self):
        mysql_statements = [
            """
            CREATE TABLE IF NOT EXISTS users (
                id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
                full_name VARCHAR(100) NOT NULL,
                email VARCHAR(254) COLLATE utf8mb4_unicode_ci NOT NULL,
                password_hash VARCHAR(128) NOT NULL,
                role VARCHAR(20) NOT NULL,
                admin_id VARCHAR(50) NULL,
                enrollment_no VARCHAR(100) NOT NULL DEFAULT '',
                department VARCHAR(100) NOT NULL DEFAULT '',
                PRIMARY KEY (id),
                UNIQUE KEY users_email_unique (email),
                UNIQUE KEY users_admin_id_unique (admin_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """,
            """
            CREATE TABLE IF NOT EXISTS complaints (
                id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
                user_id BIGINT UNSIGNED NOT NULL,
                title VARCHAR(255) NOT NULL,
                department VARCHAR(100) NOT NULL,
                category VARCHAR(100) NOT NULL,
                description TEXT NOT NULL,
                status VARCHAR(30) NOT NULL,
                priority VARCHAR(20) NOT NULL DEFAULT 'Medium',
                admin_remark TEXT NOT NULL,
                photo_path VARCHAR(255) NOT NULL DEFAULT '',
                created_at VARCHAR(40) NOT NULL,
                resolved_at VARCHAR(40) NULL,
                PRIMARY KEY (id),
                KEY complaints_user_id_idx (user_id),
                KEY complaints_department_idx (department),
                KEY complaints_status_idx (status),
                CONSTRAINT complaints_user_fk FOREIGN KEY (user_id)
                    REFERENCES users(id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """,
            """
            CREATE TABLE IF NOT EXISTS complaint_status_history (
                id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
                complaint_id BIGINT UNSIGNED NOT NULL,
                status VARCHAR(30) NOT NULL,
                admin_remark TEXT NOT NULL,
                event_type VARCHAR(40) NOT NULL,
                changed_at VARCHAR(40) NOT NULL,
                PRIMARY KEY (id),
                KEY complaint_status_history_complaint_idx (complaint_id, id),
                CONSTRAINT complaint_history_complaint_fk FOREIGN KEY (complaint_id)
                    REFERENCES complaints(id) ON DELETE CASCADE
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """,
            """
            CREATE TABLE IF NOT EXISTS notifications (
                id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
                recipient_id BIGINT UNSIGNED NOT NULL,
                complaint_id BIGINT UNSIGNED NULL,
                event_key VARCHAR(255) NOT NULL,
                event_type VARCHAR(50) NOT NULL,
                title VARCHAR(255) NOT NULL,
                message TEXT NOT NULL,
                created_at VARCHAR(40) NOT NULL,
                read_at VARCHAR(40) NULL,
                PRIMARY KEY (id),
                UNIQUE KEY notifications_recipient_event_unique (recipient_id, event_key),
                KEY notifications_recipient_created_idx (recipient_id, created_at, id),
                CONSTRAINT notifications_recipient_fk FOREIGN KEY (recipient_id)
                    REFERENCES users(id) ON DELETE CASCADE,
                CONSTRAINT notifications_complaint_fk FOREIGN KEY (complaint_id)
                    REFERENCES complaints(id) ON DELETE CASCADE
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """,
            """
            CREATE TABLE IF NOT EXISTS complaint_feedback (
                id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
                complaint_id BIGINT UNSIGNED NOT NULL,
                student_id BIGINT UNSIGNED NOT NULL,
                rating TINYINT UNSIGNED NOT NULL,
                comment TEXT NOT NULL,
                created_at VARCHAR(40) NOT NULL,
                PRIMARY KEY (id),
                UNIQUE KEY complaint_feedback_complaint_unique (complaint_id),
                CONSTRAINT complaint_feedback_rating_check CHECK (rating BETWEEN 1 AND 5),
                CONSTRAINT complaint_feedback_complaint_fk FOREIGN KEY (complaint_id)
                    REFERENCES complaints(id) ON DELETE CASCADE,
                CONSTRAINT complaint_feedback_student_fk FOREIGN KEY (student_id)
                    REFERENCES users(id) ON DELETE CASCADE
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """,
            """
            CREATE TABLE IF NOT EXISTS session_tokens (
                token_hash CHAR(64) CHARACTER SET ascii NOT NULL,
                user_id BIGINT UNSIGNED NOT NULL,
                created_at VARCHAR(40) NOT NULL,
                expires_at VARCHAR(40) NOT NULL,
                PRIMARY KEY (token_hash),
                KEY session_tokens_user_idx (user_id),
                CONSTRAINT session_tokens_user_fk FOREIGN KEY (user_id)
                    REFERENCES users(id) ON DELETE CASCADE
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """,
            """
            CREATE TABLE IF NOT EXISTS password_reset_tokens (
                user_id BIGINT UNSIGNED NOT NULL,
                token_hash CHAR(64) CHARACTER SET ascii NOT NULL,
                created_at VARCHAR(40) NOT NULL,
                expires_at VARCHAR(40) NOT NULL,
                used_at VARCHAR(40) NULL,
                PRIMARY KEY (user_id),
                UNIQUE KEY password_reset_token_hash_unique (token_hash),
                CONSTRAINT password_reset_user_fk FOREIGN KEY (user_id)
                    REFERENCES users(id) ON DELETE CASCADE
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """,
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                migration_key VARCHAR(100) NOT NULL,
                applied_at VARCHAR(40) NOT NULL,
                PRIMARY KEY (migration_key)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
            """,
        ]
        if self.backend == "postgresql":
            statements = [
                """
                CREATE TABLE IF NOT EXISTS users (
                    id BIGSERIAL PRIMARY KEY,
                    full_name VARCHAR(100) NOT NULL,
                    email VARCHAR(254) NOT NULL,
                    password_hash VARCHAR(128) NOT NULL,
                    role VARCHAR(20) NOT NULL,
                    admin_id VARCHAR(50) UNIQUE,
                    enrollment_no VARCHAR(100) NOT NULL DEFAULT '',
                    department VARCHAR(100) NOT NULL DEFAULT ''
                )
                """,
                "CREATE UNIQUE INDEX IF NOT EXISTS users_email_unique ON users (LOWER(email))",
                """
                CREATE TABLE IF NOT EXISTS complaints (
                    id BIGSERIAL PRIMARY KEY,
                    user_id BIGINT NOT NULL,
                    title VARCHAR(255) NOT NULL,
                    department VARCHAR(100) NOT NULL,
                    category VARCHAR(100) NOT NULL,
                    description TEXT NOT NULL,
                    status VARCHAR(30) NOT NULL,
                    priority VARCHAR(20) NOT NULL DEFAULT 'Medium',
                    admin_remark TEXT NOT NULL,
                    photo_path VARCHAR(255) NOT NULL DEFAULT '',
                    created_at VARCHAR(40) NOT NULL,
                    resolved_at VARCHAR(40),
                    CONSTRAINT complaints_user_fk FOREIGN KEY (user_id) REFERENCES users(id)
                )
                """,
                "CREATE INDEX IF NOT EXISTS complaints_user_id_idx ON complaints(user_id)",
                "CREATE INDEX IF NOT EXISTS complaints_department_idx ON complaints(department)",
                "CREATE INDEX IF NOT EXISTS complaints_status_idx ON complaints(status)",
                """
                CREATE TABLE IF NOT EXISTS complaint_status_history (
                    id BIGSERIAL PRIMARY KEY,
                    complaint_id BIGINT NOT NULL,
                    status VARCHAR(30) NOT NULL,
                    admin_remark TEXT NOT NULL,
                    event_type VARCHAR(40) NOT NULL,
                    changed_at VARCHAR(40) NOT NULL,
                    CONSTRAINT complaint_history_complaint_fk
                        FOREIGN KEY (complaint_id) REFERENCES complaints(id) ON DELETE CASCADE
                )
                """,
                """
                CREATE INDEX IF NOT EXISTS complaint_status_history_complaint_idx
                ON complaint_status_history(complaint_id, id)
                """,
                """
                CREATE TABLE IF NOT EXISTS notifications (
                    id BIGSERIAL PRIMARY KEY,
                    recipient_id BIGINT NOT NULL,
                    complaint_id BIGINT,
                    event_key VARCHAR(255) NOT NULL,
                    event_type VARCHAR(50) NOT NULL,
                    title VARCHAR(255) NOT NULL,
                    message TEXT NOT NULL,
                    created_at VARCHAR(40) NOT NULL,
                    read_at VARCHAR(40),
                    CONSTRAINT notifications_recipient_event_unique
                        UNIQUE (recipient_id, event_key),
                    CONSTRAINT notifications_recipient_fk
                        FOREIGN KEY (recipient_id) REFERENCES users(id) ON DELETE CASCADE,
                    CONSTRAINT notifications_complaint_fk
                        FOREIGN KEY (complaint_id) REFERENCES complaints(id) ON DELETE CASCADE
                )
                """,
                """
                CREATE INDEX IF NOT EXISTS notifications_recipient_created_idx
                ON notifications(recipient_id, created_at, id)
                """,
                """
                CREATE TABLE IF NOT EXISTS complaint_feedback (
                    id BIGSERIAL PRIMARY KEY,
                    complaint_id BIGINT NOT NULL UNIQUE,
                    student_id BIGINT NOT NULL,
                    rating SMALLINT NOT NULL,
                    comment TEXT NOT NULL,
                    created_at VARCHAR(40) NOT NULL,
                    CONSTRAINT complaint_feedback_rating_check CHECK (rating BETWEEN 1 AND 5),
                    CONSTRAINT complaint_feedback_complaint_fk
                        FOREIGN KEY (complaint_id) REFERENCES complaints(id) ON DELETE CASCADE,
                    CONSTRAINT complaint_feedback_student_fk
                        FOREIGN KEY (student_id) REFERENCES users(id) ON DELETE CASCADE
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS session_tokens (
                    token_hash CHAR(64) PRIMARY KEY,
                    user_id BIGINT NOT NULL,
                    created_at VARCHAR(40) NOT NULL,
                    expires_at VARCHAR(40) NOT NULL,
                    CONSTRAINT session_tokens_user_fk
                        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                )
                """,
                "CREATE INDEX IF NOT EXISTS session_tokens_user_idx ON session_tokens(user_id)",
                """
                CREATE TABLE IF NOT EXISTS password_reset_tokens (
                    user_id BIGINT PRIMARY KEY,
                    token_hash CHAR(64) NOT NULL UNIQUE,
                    created_at VARCHAR(40) NOT NULL,
                    expires_at VARCHAR(40) NOT NULL,
                    used_at VARCHAR(40),
                    CONSTRAINT password_reset_user_fk
                        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                )
                """,
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    migration_key VARCHAR(100) PRIMARY KEY,
                    applied_at VARCHAR(40) NOT NULL
                )
                """,
            ]
        else:
            statements = mysql_statements
        with self._connection() as connection:
            for statement in statements:
                self._execute(connection, statement)

    def _sync_postgres_sequences(self):
        tables = (
            "users",
            "complaints",
            "complaint_status_history",
            "notifications",
            "complaint_feedback",
        )
        with self._connection() as connection:
            cursor = connection.cursor()
            try:
                for table in tables:
                    cursor.execute(
                        "SELECT setval(pg_get_serial_sequence('%s', 'id'), "
                        "COALESCE(MAX(id), 1), MAX(id) IS NOT NULL) FROM %s"
                        % (table, table)
                    )
            finally:
                cursor.close()

    @staticmethod
    def _sqlite_rows(source, table):
        if table not in source["tables"]:
            return []
        return [
            dict(row)
            for row in source["connection"].execute('SELECT * FROM "%s"' % table)
        ]

    def _import_sqlite_once(self):
        if not self.sqlite_path.is_file():
            return
        with self._connection() as connection:
            if self._fetch_one(
                connection,
                "SELECT migration_key FROM schema_migrations WHERE migration_key = %s",
                (MIGRATION_KEY,),
            ):
                return
            destination_count = self._fetch_one(
                connection, "SELECT COUNT(*) AS count FROM users"
            )["count"]
            if destination_count:
                raise RuntimeError(
                    "The destination database already contains users but the SQLite import has not been recorded. "
                    "Back up both databases and resolve the migration before starting the app."
                )

        source_connection = sqlite3.connect(str(self.sqlite_path))
        source_connection.row_factory = sqlite3.Row
        try:
            source = {
                "connection": source_connection,
                "tables": {
                    row[0]
                    for row in source_connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                },
            }
            users = self._sqlite_rows(source, "users")
            complaints = self._sqlite_rows(source, "complaints")
            histories = self._sqlite_rows(source, "complaint_status_history")
            notifications = self._sqlite_rows(source, "notifications")
            feedback = self._sqlite_rows(source, "complaint_feedback")
            with self._connection() as connection:
                if self._fetch_one(
                    connection,
                    "SELECT migration_key FROM schema_migrations WHERE migration_key = %s",
                    (MIGRATION_KEY,),
                ):
                    return
                current_count = self._fetch_one(
                    connection, "SELECT COUNT(*) AS count FROM users"
                )["count"]
                if current_count:
                    raise RuntimeError(
                        "The destination database was populated while the SQLite import was preparing. "
                        "No SQLite data was copied."
                    )
                for row in users:
                    self._execute(
                        connection,
                        """
                        INSERT INTO users
                            (id, full_name, email, password_hash, role, admin_id, enrollment_no, department)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            row["id"], row["full_name"], row["email"], row["password_hash"],
                            row.get("role", "student"), row.get("admin_id"),
                            row.get("enrollment_no", ""), row.get("department", ""),
                        ),
                    )
                for row in complaints:
                    self._execute(
                        connection,
                        """
                        INSERT INTO complaints
                            (id, user_id, title, department, category, description, status,
                             priority, admin_remark, photo_path, created_at, resolved_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            row["id"], row["user_id"], row["title"], row.get("department", ""),
                            row.get("category", "General"), row["description"],
                            row.get("status", "Pending"),
                            row.get("priority") or classify_priority(
                                row["title"], row["description"], row.get("category", "")
                            ),
                            row.get("admin_remark", ""), row.get("photo_path", ""),
                            row.get("created_at", datetime.now(timezone.utc).isoformat(timespec="seconds")),
                            row.get("resolved_at"),
                        ),
                    )
                for row in histories:
                    self._execute(
                        connection,
                        """
                        INSERT INTO complaint_status_history
                            (id, complaint_id, status, admin_remark, event_type, changed_at)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        (
                            row["id"], row["complaint_id"], row["status"],
                            row.get("admin_remark", ""), row.get("event_type", "legacy_snapshot"),
                            row.get("changed_at", ""),
                        ),
                    )
                for row in notifications:
                    self._execute(
                        connection,
                        """
                        INSERT INTO notifications
                            (id, recipient_id, complaint_id, event_key, event_type, title,
                             message, created_at, read_at)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            row["id"], row["recipient_id"], row.get("complaint_id"),
                            row.get("event_key") or "legacy:%s" % row["id"],
                            row.get("event_type", "legacy_notification"),
                            row.get("title", "Notification"), row.get("message", ""),
                            row.get("created_at", datetime.now(timezone.utc).isoformat(timespec="seconds")),
                            row.get("read_at"),
                        ),
                    )
                for row in feedback:
                    self._execute(
                        connection,
                        """
                        INSERT INTO complaint_feedback
                            (id, complaint_id, student_id, rating, comment, created_at)
                        VALUES (%s, %s, %s, %s, %s, %s)
                        """,
                        (
                            row["id"], row["complaint_id"], row["student_id"], row["rating"],
                            row.get("comment", ""), row.get("created_at", ""),
                        ),
                    )
                self._execute(
                    connection,
                    "INSERT INTO schema_migrations (migration_key, applied_at) VALUES (%s, %s)",
                    (MIGRATION_KEY, datetime.now(timezone.utc).isoformat(timespec="seconds")),
                )
            print(
                "Imported SQLite data into %s: %d users, %d complaints, %d timeline events, "
                "%d notifications, %d feedback records."
                % (
                    self.backend,
                    len(users),
                    len(complaints),
                    len(histories),
                    len(notifications),
                    len(feedback),
                )
            )
        finally:
            source_connection.close()

    def _backfill_complaint_status_history(self):
        with self._connection() as connection:
            rows = self._fetch_all(
                connection,
                """
                SELECT c.id, c.status, c.admin_remark, c.created_at, c.resolved_at
                FROM complaints c
                WHERE NOT EXISTS (
                    SELECT 1 FROM complaint_status_history h WHERE h.complaint_id = c.id
                )
                ORDER BY c.id
                """,
            )
            for row in rows:
                self._execute(
                    connection,
                    """
                    INSERT INTO complaint_status_history
                        (complaint_id, status, admin_remark, event_type, changed_at)
                    VALUES (%s, 'Pending', 'Complaint registered', 'legacy_submitted', %s)
                    """,
                    (row["id"], row["created_at"]),
                )
                if row["status"].casefold() != "pending":
                    changed_at = (
                        row["resolved_at"]
                        if row["status"].casefold() == "resolved" and row["resolved_at"]
                        else ""
                    )
                    self._execute(
                        connection,
                        """
                        INSERT INTO complaint_status_history
                            (complaint_id, status, admin_remark, event_type, changed_at)
                        VALUES (%s, %s, %s, 'legacy_snapshot', %s)
                        """,
                        (row["id"], row["status"], row["admin_remark"], changed_at),
                    )

    def _ensure_default_admin(self):
        with self._connection() as connection:
            if self._fetch_one(connection, "SELECT id FROM users LIMIT 1"):
                return
            admin_id = os.environ.get(
                "SCMS_INITIAL_ADMIN_ID",
                "12345" if self.backend == "mysql" else "",
            ).strip()
            admin_password = os.environ.get(
                "SCMS_INITIAL_ADMIN_PASSWORD",
                "54321" if self.backend == "mysql" else "",
            )
            if (
                not admin_id
                or not admin_password
                or (self.backend == "postgresql" and len(admin_password) < 12)
            ):
                raise RuntimeError(
                    "Set SCMS_INITIAL_ADMIN_ID and SCMS_INITIAL_ADMIN_PASSWORD "
                    "(at least 12 characters) before starting with an empty database."
                )
            self._execute(
                connection,
                """
                INSERT INTO users
                    (full_name, email, password_hash, role, admin_id, enrollment_no, department)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    "Campus Admin",
                    "admin@campus.edu",
                    hash_password(admin_password),
                    "admin",
                    admin_id,
                    "",
                    "",
                ),
            )

    @staticmethod
    def _user_dict(row):
        return dict(row) if row else None

    def get_user(self, user_id):
        with self._connection() as connection:
            return self._user_dict(
                self._fetch_one(connection, "SELECT * FROM users WHERE id = %s", (user_id,))
            )

    def find_login_user(self, identifier):
        with self._connection() as connection:
            row = self._fetch_one(
                connection,
                """
                SELECT * FROM users
                WHERE email = %s OR (role = 'admin' AND admin_id = %s)
                LIMIT 1
                """,
                (identifier, identifier),
            )
            return self._user_dict(row)

    def find_password_reset_user(self, email, role):
        with self._connection() as connection:
            return self._user_dict(
                self._fetch_one(
                    connection,
                    """
                    SELECT id, email, full_name FROM users
                    WHERE LOWER(email) = LOWER(%s) AND role = %s
                    LIMIT 1
                    """,
                    (email, role),
                )
            )

    def save_password_reset_token(
        self, user_id, token_hash, created_at, expires_at, cooldown_since
    ):
        with self._connection() as connection:
            user = self._fetch_one(
                connection, "SELECT id FROM users WHERE id = %s FOR UPDATE", (user_id,)
            )
            if not user:
                return False
            existing = self._fetch_one(
                connection,
                "SELECT created_at FROM password_reset_tokens WHERE user_id = %s FOR UPDATE",
                (user_id,),
            )
            if existing and existing["created_at"] > cooldown_since:
                return False
            if existing:
                self._execute(
                    connection,
                    """
                    UPDATE password_reset_tokens
                    SET token_hash = %s, created_at = %s, expires_at = %s, used_at = NULL
                    WHERE user_id = %s
                    """,
                    (token_hash, created_at, expires_at, user_id),
                )
            else:
                self._execute(
                    connection,
                    """
                    INSERT INTO password_reset_tokens
                        (user_id, token_hash, created_at, expires_at)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (user_id, token_hash, created_at, expires_at),
                )
            return True

    def delete_password_reset_token(self, user_id, token_hash):
        with self._connection() as connection:
            self._execute(
                connection,
                "DELETE FROM password_reset_tokens WHERE user_id = %s AND token_hash = %s",
                (user_id, token_hash),
            )

    def reset_password(self, token_hash, password_hash, now, role):
        with self._connection() as connection:
            token = self._fetch_one(
                connection,
                """
                SELECT t.user_id, t.expires_at, t.used_at
                FROM password_reset_tokens t
                JOIN users u ON u.id = t.user_id
                WHERE t.token_hash = %s AND u.role = %s
                FOR UPDATE
                """,
                (token_hash, role),
            )
            if not token or token["used_at"] or token["expires_at"] <= now:
                return False
            self._execute(
                connection,
                "UPDATE users SET password_hash = %s WHERE id = %s",
                (password_hash, token["user_id"]),
            )
            self._execute(
                connection,
                "UPDATE password_reset_tokens SET used_at = %s WHERE user_id = %s",
                (now, token["user_id"]),
            )
            self._execute(
                connection, "DELETE FROM session_tokens WHERE user_id = %s", (token["user_id"],)
            )
            return True

    def create_user(self, user):
        with self._connection() as connection:
            lastrowid, _ = self._execute(
                connection,
                """
                INSERT INTO users
                    (full_name, email, password_hash, role, admin_id, enrollment_no, department)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    user["full_name"], user["email"], user["password_hash"], user["role"],
                    user.get("admin_id"), user.get("enrollment_no", ""), user.get("department", ""),
                ),
            )
            user["id"] = lastrowid
            return dict(user)

    def create_session(self, token_hash, user_id, created_at, expires_at):
        with self._connection() as connection:
            self._execute(
                connection,
                """
                INSERT INTO session_tokens (token_hash, user_id, created_at, expires_at)
                VALUES (%s, %s, %s, %s)
                """,
                (token_hash, user_id, created_at, expires_at),
            )

    def get_session_user(self, token_hash, now):
        with self._connection() as connection:
            row = self._fetch_one(
                connection,
                """
                SELECT u.* FROM session_tokens s
                JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = %s AND s.expires_at > %s
                """,
                (token_hash, now),
            )
            if row:
                return self._user_dict(row)
            self._execute(connection, "DELETE FROM session_tokens WHERE token_hash = %s", (token_hash,))
            return None

    def delete_session(self, token_hash):
        with self._connection() as connection:
            self._execute(connection, "DELETE FROM session_tokens WHERE token_hash = %s", (token_hash,))

    def list_complaints(self, user):
        complaint_query = """
            SELECT c.id, c.user_id, c.title, c.department, c.category,
                   c.description, c.status, c.priority, c.admin_remark,
                   c.photo_path, c.created_at, c.resolved_at,
                   u.full_name AS student_name, u.email AS student_email,
                   u.enrollment_no AS enrollment_no
            FROM complaints c
            LEFT JOIN users u ON u.id = c.user_id
        """
        with self._connection() as connection:
            if user["role"] == "admin":
                rows = self._fetch_all(connection, complaint_query)
                history_rows = self._fetch_all(
                    connection,
                    """
                    SELECT complaint_id, status, admin_remark, event_type, changed_at
                    FROM complaint_status_history ORDER BY complaint_id, id
                    """,
                )
            else:
                rows = self._fetch_all(
                    connection, complaint_query + " WHERE c.user_id = %s", (user["id"],)
                )
                history_rows = self._fetch_all(
                    connection,
                    """
                    SELECT h.complaint_id, h.status, h.admin_remark, h.event_type, h.changed_at
                    FROM complaint_status_history h
                    JOIN complaints c ON c.id = h.complaint_id
                    WHERE c.user_id = %s ORDER BY h.complaint_id, h.id
                    """,
                    (user["id"],),
                )
            if user["role"] == "admin":
                feedback_rows = self._fetch_all(
                    connection,
                    "SELECT complaint_id, rating, comment, created_at FROM complaint_feedback",
                )
            elif user["role"] == "student":
                feedback_rows = self._fetch_all(
                    connection,
                    """
                    SELECT f.complaint_id, f.rating, f.comment, f.created_at
                    FROM complaint_feedback f
                    JOIN complaints c ON c.id = f.complaint_id
                    WHERE c.user_id = %s
                    """,
                    (user["id"],),
                )
            else:
                feedback_rows = []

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
    def _create_notifications(connection, recipient_ids, complaint_id, event_key, event_type, title, message, created_at):
        for recipient_id in set(recipient_ids):
            MySQLStore._execute(
                connection,
                """
                INSERT IGNORE INTO notifications
                    (recipient_id, complaint_id, event_key, event_type, title, message, created_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                """,
                (recipient_id, complaint_id, event_key, event_type, title, message, created_at),
            )

    @staticmethod
    def _admin_ids(connection):
        return [
            row["id"]
            for row in MySQLStore._fetch_all(
                connection, "SELECT id FROM users WHERE LOWER(role) = 'admin'"
            )
        ]

    def get_role_user_ids(self, role):
        with self._connection() as connection:
            return [
                row["id"]
                for row in self._fetch_all(
                    connection, "SELECT id FROM users WHERE LOWER(role) = %s", (role.lower(),)
                )
            ]

    def get_complaint_owner(self, complaint_id):
        with self._connection() as connection:
            row = self._fetch_one(
                connection, "SELECT user_id FROM complaints WHERE id = %s", (complaint_id,)
            )
            return row["user_id"] if row else None

    def create_complaint(self, complaint):
        with self._connection() as connection:
            complaint_id, _ = self._execute(
                connection,
                """
                INSERT INTO complaints
                    (user_id, title, department, category, description, status, priority,
                     admin_remark, photo_path, created_at, resolved_at)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    complaint["user_id"], complaint["title"], complaint["department"],
                    complaint["category"], complaint["description"], complaint["status"],
                    complaint["priority"], complaint["admin_remark"], complaint["photo_path"],
                    complaint["created_at"], complaint.get("resolved_at"),
                ),
            )
            self._execute(
                connection,
                """
                INSERT INTO complaint_status_history
                    (complaint_id, status, admin_remark, event_type, changed_at)
                VALUES (%s, %s, %s, 'submitted', %s)
                """,
                (
                    complaint_id, complaint["status"],
                    complaint["admin_remark"] or "Complaint registered", complaint["created_at"],
                ),
            )
            student = self._fetch_one(
                connection, "SELECT full_name FROM users WHERE id = %s", (complaint["user_id"],)
            )
            student_name = student["full_name"] if student else "A student"
            self._create_notifications(
                connection, [complaint["user_id"]], complaint_id,
                "complaint:%d:submitted" % complaint_id, "complaint_submitted",
                "Complaint submitted",
                "Your complaint #%d was submitted successfully." % complaint_id,
                complaint["created_at"],
            )
            admin_ids = self._admin_ids(connection)
            self._create_notifications(
                connection, admin_ids, complaint_id, "complaint:%d:new" % complaint_id,
                "new_complaint", "New complaint",
                "Complaint #%d, %s, was submitted by %s."
                % (complaint_id, complaint["title"], student_name),
                complaint["created_at"],
            )
            if complaint["priority"].casefold() == "urgent":
                self._create_notifications(
                    connection, admin_ids, complaint_id, "complaint:%d:urgent" % complaint_id,
                    "urgent_complaint", "Urgent complaint",
                    "Urgent complaint #%d: %s (%s)."
                    % (complaint_id, complaint["title"], complaint["department"]),
                    complaint["created_at"],
                )
            return complaint_id

    def update_complaint(self, complaint_id, status, remark):
        with self._connection() as connection:
            row = self._fetch_one(
                connection,
                """
                SELECT user_id, title, status, admin_remark, resolved_at
                FROM complaints WHERE id = %s
                """,
                (complaint_id,),
            )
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
                    changed_at if row["status"].casefold() != "resolved" else row["resolved_at"]
                )
            self._execute(
                connection,
                "UPDATE complaints SET status = %s, admin_remark = %s, resolved_at = %s WHERE id = %s",
                (status, remark, resolved_at, complaint_id),
            )
            history_type = "status_changed" if status_changed else "remark_updated"
            history_id, _ = self._execute(
                connection,
                """
                INSERT INTO complaint_status_history
                    (complaint_id, status, admin_remark, event_type, changed_at)
                VALUES (%s, %s, %s, %s, %s)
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
                message = "Complaint #%d (%s) is now %s." % (complaint_id, row["title"], status)
                notification_type = "complaint_status"
            else:
                notification_title = "Complaint updated"
                message = "Admin added an update to complaint #%d: %s" % (complaint_id, remark)
                notification_type = "complaint_remark"
            if remark:
                message += " " + remark
            self._create_notifications(
                connection, [row["user_id"]], complaint_id,
                "complaint:%d:update:%d" % (complaint_id, history_id),
                notification_type, notification_title, message, changed_at,
            )
            return True

    def _record_overdue_notifications(self, connection, now):
        admins = self._admin_ids(connection)
        if not admins:
            return
        complaints = self._fetch_all(
            connection,
            """
            SELECT id, title, priority, created_at FROM complaints
            WHERE LOWER(status) NOT IN ('resolved', 'rejected')
            """,
        )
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
                connection, admins, complaint["id"],
                "complaint:%d:overdue" % complaint["id"], "overdue_complaint",
                "Overdue complaint",
                "Complaint #%d (%s) is overdue for its %s priority SLA."
                % (complaint["id"], complaint["title"], priority.title()),
                now.isoformat(timespec="seconds"),
            )

    def get_notifications(self, user, limit=100):
        now = datetime.now(timezone.utc)
        with self._connection() as connection:
            if user["role"] == "admin":
                self._record_overdue_notifications(connection, now)
            rows = self._fetch_all(
                connection,
                """
                SELECT id, complaint_id, event_type, title, message, created_at, read_at
                FROM notifications WHERE recipient_id = %s ORDER BY id DESC LIMIT %s
                """,
                (user["id"], limit),
            )
            unread_count = self._fetch_one(
                connection,
                "SELECT COUNT(*) AS count FROM notifications WHERE recipient_id = %s AND read_at IS NULL",
                (user["id"],),
            )["count"]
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
        with self._connection() as connection:
            _, rowcount = self._execute(
                connection,
                """
                UPDATE notifications SET read_at = %s
                WHERE id = %s AND recipient_id = %s
                """,
                (read_at, notification_id, user_id),
            )
            return rowcount > 0

    def mark_all_notifications_read(self, user_id):
        read_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._connection() as connection:
            _, rowcount = self._execute(
                connection,
                """
                UPDATE notifications SET read_at = %s
                WHERE recipient_id = %s AND read_at IS NULL
                """,
                (read_at, user_id),
            )
            return rowcount

    def submit_feedback(self, complaint_id, student_id, rating, comment):
        with self._connection() as connection:
            complaint = self._fetch_one(
                connection,
                "SELECT user_id, status, title FROM complaints WHERE id = %s",
                (complaint_id,),
            )
            if not complaint:
                return {"error": "not_found"}
            if complaint["user_id"] != student_id:
                return {"error": "forbidden"}
            if complaint["status"].casefold() != "resolved":
                return {"error": "not_resolved"}
            if self._fetch_one(
                connection, "SELECT id FROM complaint_feedback WHERE complaint_id = %s",
                (complaint_id,),
            ):
                return {"error": "already_submitted"}
            created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            feedback_id, _ = self._execute(
                connection,
                """
                INSERT INTO complaint_feedback
                    (complaint_id, student_id, rating, comment, created_at)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (complaint_id, student_id, rating, comment, created_at),
            )
            message = "Student rated complaint #%d (%s) %d/5." % (
                complaint_id, complaint["title"], rating
            )
            if comment:
                message += " Feedback: " + comment
            self._create_notifications(
                connection, self._admin_ids(connection), complaint_id,
                "feedback:%d" % feedback_id, "student_feedback",
                "Student feedback received", message, created_at,
            )
            return {
                "id": feedback_id,
                "rating": rating,
                "comment": comment,
                "created_at": created_at,
            }
