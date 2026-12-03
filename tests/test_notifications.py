import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEST_DATA_DIR = tempfile.TemporaryDirectory()
os.environ["SCMS_DB_FILE"] = str(Path(TEST_DATA_DIR.name) / "test.sqlite3")
os.environ["SCMS_DATA_FILE"] = str(Path(TEST_DATA_DIR.name) / "missing-store.json")
sys.path.insert(0, str(PROJECT_ROOT))

import server


class NotificationStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store = server.SQLiteStore(
            Path(self.temp_dir.name) / "notifications.sqlite3",
            Path(self.temp_dir.name) / "missing-store.json",
        )
        self.student = self.store.create_user(
            {
                "full_name": "Notification Student",
                "email": "notification-student@example.test",
                "password_hash": "hash",
                "role": "student",
            }
        )
        self.admin = self.store.create_user(
            {
                "full_name": "Notification Admin",
                "email": "notification-admin@example.test",
                "password_hash": "hash",
                "role": "admin",
                "admin_id": "N-100",
            }
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def create_complaint(
        self,
        *,
        status="Pending",
        priority="Medium",
        created_at=None,
        title="Broken classroom fan",
    ):
        return self.store.create_complaint(
            {
                "user_id": self.student["id"],
                "title": title,
                "department": "Maintenance",
                "category": "Infrastructure",
                "description": "Fan stopped working",
                "status": status,
                "priority": priority,
                "admin_remark": "",
                "photo_path": "",
                "created_at": created_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "resolved_at": None,
            }
        )

    def test_submission_and_status_changes_notify_the_student_and_admin(self):
        complaint_id = self.create_complaint(priority="Urgent")

        student_feed = self.store.get_notifications(self.student)
        admin_feed = self.store.get_notifications(self.admin)
        self.assertEqual(["complaint_submitted"], [
            item["event_type"] for item in student_feed["notifications"]
        ])
        self.assertEqual(
            {"new_complaint", "urgent_complaint"},
            {item["event_type"] for item in admin_feed["notifications"]},
        )

        self.store.update_complaint(complaint_id, "Reviewed", "Issue verified")
        self.store.update_complaint(complaint_id, "Rejected", "Missing location details")
        student_feed = self.store.get_notifications(self.student)
        rejected = next(
            item for item in student_feed["notifications"]
            if item["title"] == "Complaint rejected"
        )
        self.assertIn("Missing location details", rejected["message"])
        self.assertEqual(3, student_feed["unread_count"])

    def test_overdue_notifications_follow_priority_sla_and_are_idempotent(self):
        now = datetime.now(timezone.utc)
        expected_overdue = {
            self.create_complaint(
                priority="Urgent",
                created_at=(now - timedelta(hours=3)).isoformat(),
            ),
            self.create_complaint(
                priority="High",
                created_at=(now - timedelta(hours=12)).isoformat(),
            ),
            self.create_complaint(
                priority="Medium",
                created_at=(now - timedelta(days=4)).isoformat(),
            ),
            self.create_complaint(
                priority="Low",
                created_at=(now - timedelta(days=8)).isoformat(),
            ),
        }

        first_feed = self.store.get_notifications(self.admin)
        overdue_ids = {
            item["complaint_id"]
            for item in first_feed["notifications"]
            if item["event_type"] == "overdue_complaint"
        }
        self.assertEqual(expected_overdue - {2}, overdue_ids)
        first_count = len(overdue_ids)

        second_feed = self.store.get_notifications(self.admin)
        second_overdue_ids = {
            item["complaint_id"]
            for item in second_feed["notifications"]
            if item["event_type"] == "overdue_complaint"
        }
        self.assertEqual(first_count, len(second_overdue_ids))

    def test_feedback_requires_ownership_and_resolution_and_notifies_admin(self):
        complaint_id = self.create_complaint()
        self.assertEqual(
            "not_resolved",
            self.store.submit_feedback(complaint_id, self.student["id"], 5, "")["error"],
        )
        other_student = self.store.create_user(
            {
                "full_name": "Other Student",
                "email": "other-notification-student@example.test",
                "password_hash": "hash",
                "role": "student",
            }
        )
        self.assertEqual(
            "forbidden",
            self.store.submit_feedback(complaint_id, other_student["id"], 5, "")["error"],
        )

        self.store.update_complaint(complaint_id, "Resolved", "Repair completed")
        feedback = self.store.submit_feedback(
            complaint_id,
            self.student["id"],
            5,
            "The repair was completed quickly.",
        )
        self.assertEqual(5, feedback["rating"])
        self.assertEqual(
            "already_submitted",
            self.store.submit_feedback(complaint_id, self.student["id"], 4, "")["error"],
        )
        admin_feed = self.store.get_notifications(self.admin)
        feedback_notification = next(
            item for item in admin_feed["notifications"]
            if item["event_type"] == "student_feedback"
        )
        self.assertIn("The repair was completed quickly.", feedback_notification["message"])
        listed = self.store.list_complaints(self.student)[0]
        self.assertEqual(5, listed["feedback"]["rating"])

    def test_notifications_can_be_marked_read_unread_and_only_by_recipient(self):
        complaint_id = self.create_complaint(priority="Urgent")
        student_notification = self.store.get_notifications(self.student)["notifications"][0]
        admin_notification = self.store.get_notifications(self.admin)["notifications"][0]

        self.assertFalse(
            self.store.update_notification(
                self.student["id"], admin_notification["id"], True
            )
        )
        self.assertTrue(
            self.store.update_notification(
                self.student["id"], student_notification["id"], True
            )
        )
        self.assertEqual(0, self.store.get_notifications(self.student)["unread_count"])
        self.assertTrue(
            self.store.update_notification(
                self.student["id"], student_notification["id"], False
            )
        )
        self.assertEqual(1, self.store.mark_all_notifications_read(self.student["id"]))
        self.assertEqual(0, self.store.get_notifications(self.student)["unread_count"])


if __name__ == "__main__":
    unittest.main()
