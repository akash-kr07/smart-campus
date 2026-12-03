import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEST_DATA_DIR = tempfile.TemporaryDirectory()
os.environ["SCMS_DB_FILE"] = str(Path(TEST_DATA_DIR.name) / "test.sqlite3")
os.environ["SCMS_DATA_FILE"] = str(Path(TEST_DATA_DIR.name) / "missing-store.json")
sys.path.insert(0, str(PROJECT_ROOT))

import server


class ComplaintTimelineTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = server.SQLiteStore(
            Path(self.temp_dir.name) / "timeline.sqlite3",
            Path(self.temp_dir.name) / "missing-store.json",
        )
        self.student = self.store.create_user(
            {
                "full_name": "Timeline Student",
                "email": "timeline-student@example.test",
                "password_hash": "hash",
                "role": "student",
            }
        )
        self.admin = {"id": 99, "role": "admin"}

    def tearDown(self):
        self.temp_dir.cleanup()

    def create_complaint(self, user_id, created_at="2026-01-01T10:00:00+00:00"):
        return self.store.create_complaint(
            {
                "user_id": user_id,
                "title": "Classroom fan",
                "department": "Maintenance",
                "category": "Infrastructure",
                "description": "Fan stopped working",
                "status": "Pending",
                "priority": "High",
                "admin_remark": "",
                "photo_path": "",
                "created_at": created_at,
                "resolved_at": None,
            }
        )

    def test_submission_and_each_status_change_are_recorded_in_order(self):
        complaint_id = self.create_complaint(self.student["id"])

        self.store.update_complaint(complaint_id, "Reviewed", "Issue verified")
        self.store.update_complaint(complaint_id, "Assigned", "Assigned to electrician")
        self.store.update_complaint(complaint_id, "In Progress", "Repair started")
        self.store.update_complaint(complaint_id, "Resolved", "Repair completed")
        self.store.update_complaint(complaint_id, "Resolved", "Resolution note edited")

        complaint = self.store.list_complaints(self.student)[0]
        self.assertEqual(
            [
                "submitted",
                "status_changed",
                "status_changed",
                "status_changed",
                "status_changed",
                "remark_updated",
            ],
            [event["event_type"] for event in complaint["timeline"]],
        )
        self.assertEqual(
            ["Pending", "Reviewed", "Assigned", "In Progress", "Resolved", "Resolved"],
            [event["status"] for event in complaint["timeline"]],
        )
        self.assertEqual(
            [
                "Complaint registered",
                "Issue verified",
                "Assigned to electrician",
                "Repair started",
                "Repair completed",
                "Resolution note edited",
            ],
            [event["admin_remark"] for event in complaint["timeline"]],
        )
        self.assertEqual("2026-01-01T10:00:00+00:00", complaint["timeline"][0]["changed_at"])
        self.assertTrue({"Reviewed", "Assigned"}.issubset(server.ALLOWED_STATUSES))

    def test_students_only_receive_their_own_complaint_timelines(self):
        first_id = self.create_complaint(self.student["id"])
        other_student = self.store.create_user(
            {
                "full_name": "Other Student",
                "email": "other-student@example.test",
                "password_hash": "hash",
                "role": "student",
            }
        )
        other_id = self.create_complaint(other_student["id"])
        self.store.update_complaint(other_id, "Rejected", "Duplicate report")

        own_complaints = self.store.list_complaints(self.student)
        admin_complaints = self.store.list_complaints(self.admin)
        self.assertEqual([first_id], [item["id"] for item in own_complaints])
        self.assertEqual([first_id, other_id], [item["id"] for item in admin_complaints])
        self.assertEqual(
            ["Pending", "Rejected"],
            [event["status"] for event in admin_complaints[1]["timeline"]],
        )

    def test_existing_complaints_get_known_history_without_invented_dates(self):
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
                        email TEXT NOT NULL UNIQUE,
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
                    VALUES ('Legacy Student', 'legacy@example.test', 'hash', 'student');
                    INSERT INTO complaints
                        (user_id, title, department, category, description, status, admin_remark, created_at, resolved_at)
                    VALUES
                        (1, 'Resolved issue', 'Maintenance', 'Infrastructure', 'Fixed', 'Resolved',
                         'Repair completed', '2026-01-01T10:00:00+00:00', '2026-01-03T10:00:00+00:00'),
                        (1, 'Active issue', 'Maintenance', 'Infrastructure', 'Being fixed', 'In Progress',
                         'Technician assigned', '2026-01-02T10:00:00+00:00', NULL);
                    """
                )
            finally:
                connection.close()

            store = server.SQLiteStore(database_path, legacy_path)
            complaints = store.list_complaints({"id": 1, "role": "student"})
            resolved_timeline = complaints[0]["timeline"]
            active_timeline = complaints[1]["timeline"]

            self.assertEqual(
                ["legacy_submitted", "legacy_snapshot"],
                [event["event_type"] for event in resolved_timeline],
            )
            self.assertEqual("2026-01-03T10:00:00+00:00", resolved_timeline[1]["changed_at"])
            self.assertEqual("Resolved", resolved_timeline[1]["status"])
            self.assertEqual("", active_timeline[1]["changed_at"])
            self.assertEqual("In Progress", active_timeline[1]["status"])

            server.SQLiteStore(database_path, legacy_path)
            with store._connection() as connection:
                history_count = connection.execute(
                    "SELECT COUNT(*) FROM complaint_status_history"
                ).fetchone()[0]
            self.assertEqual(4, history_count)


if __name__ == "__main__":
    unittest.main()
