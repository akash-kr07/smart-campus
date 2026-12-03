import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEST_DATA_DIR = tempfile.TemporaryDirectory()
os.environ["SCMS_DB_FILE"] = str(Path(TEST_DATA_DIR.name) / "test.sqlite3")
os.environ["SCMS_DATA_FILE"] = str(Path(TEST_DATA_DIR.name) / "missing-store.json")
sys.path.insert(0, str(PROJECT_ROOT))

import server


class PriorityClassificationTests(unittest.TestCase):
    def test_safety_and_leakage_are_urgent(self):
        self.assertEqual(
            "Urgent", server.classify_priority("Exposed wires", "Electrical danger in Lab 1")
        )
        self.assertEqual(
            "Urgent", server.classify_priority("Major water leakage", "Water is leaking in a hallway")
        )
        self.assertEqual("Urgent", server.classify_priority("Flooding in the basement", ""))

    def test_equipment_failure_is_high(self):
        self.assertEqual("High", server.classify_priority("Broken fan", "Room 12"))
        self.assertEqual(
            "High", server.classify_priority("Projector not working", "Lecture hall")
        )
        self.assertEqual(
            "High", server.classify_priority("Important facility issue", "Main hall")
        )

    def test_minor_suggestions_are_low_and_routine_work_is_medium(self):
        self.assertEqual("Low", server.classify_priority("Minor issue", "A paint touch-up"))
        self.assertEqual("Low", server.classify_priority("Suggestion", "Add more plants"))
        self.assertEqual("Medium", server.classify_priority("Leaking tap handle", "Needs repair"))
        self.assertEqual(
            "Medium", server.classify_priority("Classroom door hinge", "Needs routine maintenance")
        )

    def test_urgent_signals_take_precedence_over_suggestion(self):
        self.assertEqual(
            "Urgent",
            server.classify_priority("Suggestion: exposed wire", "Electrical hazard"),
        )


class PriorityPersistenceTests(unittest.TestCase):
    def test_complaint_submission_assigns_priority_on_the_server(self):
        result = {}

        class FakeStore:
            def create_complaint(self, complaint):
                result["complaint"] = complaint.copy()
                return 17

        handler = server.RequestHandler.__new__(server.RequestHandler)
        handler._current_user = lambda: {"id": 4, "role": "student"}
        handler._read_payload = lambda: {
            "title": "Exposed wires",
            "description": "There is electrical danger in the hallway.",
            "department_id": "5",
        }
        handler._save_photo = lambda photo: ""
        handler._send_json = lambda status, payload: result.update(status=status, payload=payload)
        with patch.object(server, "STORE", FakeStore()):
            server.RequestHandler._create_complaint(handler)

        self.assertEqual("Urgent", result["complaint"]["priority"])
        self.assertEqual("Urgent", result["payload"]["priority"])
        self.assertEqual(201, result["status"])

    def test_existing_database_is_migrated_and_existing_complaints_classified(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "legacy.sqlite3"
            legacy_path = Path(temp_dir) / "missing-store.json"
            connection = sqlite3.connect(database_path)
            try:
                connection.executescript(
                    """
                    CREATE TABLE users (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        full_name TEXT NOT NULL,
                        email TEXT NOT NULL COLLATE NOCASE UNIQUE,
                        password_hash TEXT NOT NULL,
                        role TEXT NOT NULL,
                        admin_id TEXT UNIQUE,
                        enrollment_no TEXT NOT NULL DEFAULT '',
                        department TEXT NOT NULL DEFAULT ''
                    );
                    CREATE TABLE complaints (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        user_id INTEGER NOT NULL REFERENCES users(id),
                        title TEXT NOT NULL,
                        department TEXT NOT NULL,
                        category TEXT NOT NULL,
                        description TEXT NOT NULL,
                        status TEXT NOT NULL,
                        admin_remark TEXT NOT NULL DEFAULT '',
                        photo_path TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        resolved_at TEXT
                    );
                    INSERT INTO users (full_name, email, password_hash, role)
                    VALUES ('Test Student', 'student@example.test', 'hash', 'student');
                    INSERT INTO complaints
                        (user_id, title, department, category, description, status, created_at)
                    VALUES
                        (1, 'Broken fan', 'Maintenance', 'Infrastructure', 'Fan stopped working', 'Pending', '2026-01-01');
                    """
                )
            finally:
                connection.close()

            store = server.SQLiteStore(database_path, legacy_path)
            with store._connection() as connection:
                row = connection.execute(
                    "SELECT priority FROM complaints WHERE id = 1"
                ).fetchone()
            self.assertEqual("High", row["priority"])

            created_id = store.create_complaint(
                {
                    "user_id": 1,
                    "title": "Exposed wire",
                    "department": "Maintenance",
                    "category": "Infrastructure",
                    "description": "Electrical danger near the entrance",
                    "status": "Pending",
                    "priority": "Urgent",
                    "admin_remark": "",
                    "photo_path": "",
                    "created_at": "2026-01-02",
                    "resolved_at": None,
                }
            )
            with store._connection() as connection:
                row = connection.execute(
                    "SELECT priority FROM complaints WHERE id = ?", (created_id,)
                ).fetchone()
            self.assertEqual("Urgent", row["priority"])

    def test_admin_complaints_sort_by_priority_then_newest(self):
        complaints = [
            {"id": 5, "priority": "Urgent", "status": "Pending", "title": "Wire"},
            {"id": 9, "priority": "High", "status": "Pending", "title": "Fan"},
            {"id": 8, "priority": "Urgent", "status": "Pending", "title": "Leak"},
            {"id": 7, "priority": "Medium", "status": "Pending", "title": "Door"},
            {"id": 6, "priority": "Low", "status": "Pending", "title": "Suggestion"},
        ]
        result = {}

        class FakeStore:
            def list_complaints(self, user):
                return complaints

        handler = server.RequestHandler.__new__(server.RequestHandler)
        handler._send_json = lambda status, payload: result.update(status=status, payload=payload)
        with patch.object(server, "STORE", FakeStore()):
            server.RequestHandler._get_complaints(
                handler, {"id": 1, "role": "admin", "full_name": "Admin"}, {}
            )

        self.assertEqual(
            [8, 5, 9, 7, 6],
            [item["id"] for item in result["payload"]["complaints"]],
        )


if __name__ == "__main__":
    unittest.main()
