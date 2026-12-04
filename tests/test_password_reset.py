import hashlib
import re
import unittest
from contextlib import nullcontext
from unittest.mock import patch

from app import app, STORE
from domain import hash_password, verify_password
from mysql_store import MySQLStore


class PasswordResetRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_student_request_notifies_admins_without_email_or_reset_token(self):
        with (
            patch.object(STORE, "create_student_password_reset_request", return_value=[10, 11]) as create_request,
            patch("app._notify_users") as notify_users,
        ):
            response = self.client.post(
                "/api/password-reset/request",
                json={
                    "identifier": "BCA2024001",
                    "mobile_number": "+91 98765 43210",
                },
            )

        self.assertEqual(202, response.status_code)
        self.assertEqual("success", response.json["status"])
        self.assertIn("administrator has been notified", response.json["message"])
        args = create_request.call_args.args
        self.assertEqual("BCA2024001", args[0])
        self.assertEqual("+91 98765 43210", args[1])
        self.assertRegex(args[2], re.compile(r"^[0-9a-f]{32}$"))
        self.assertEqual([10, 11], notify_users.call_args.args[0])

    def test_unknown_student_receives_generic_response(self):
        with (
            patch.object(STORE, "create_student_password_reset_request", return_value=[]),
            patch("app._notify_users") as notify_users,
        ):
            response = self.client.post(
                "/api/password-reset/request",
                json={
                    "identifier": "unknown@example.org",
                    "mobile_number": "+91 98765 43210",
                },
            )

        self.assertEqual(202, response.status_code)
        self.assertIn("If a student account matches", response.json["message"])
        notify_users.assert_not_called()

    def test_student_request_rejects_empty_identifier(self):
        with patch.object(STORE, "create_student_password_reset_request") as create_request:
            response = self.client.post(
                "/api/password-reset/request",
                json={"identifier": "", "mobile_number": "+91 98765 43210"},
            )

        self.assertEqual(400, response.status_code)
        create_request.assert_not_called()

    def test_student_request_rejects_invalid_mobile_number(self):
        with patch.object(STORE, "create_student_password_reset_request") as create_request:
            response = self.client.post(
                "/api/password-reset/request",
                json={
                    "identifier": "BCA2024001",
                    "mobile_number": "98765 43210",
                },
            )

        self.assertEqual(400, response.status_code)
        self.assertIn("valid WhatsApp number", response.json["message"])
        create_request.assert_not_called()

    def test_admin_notification_includes_mobile_number(self):
        store = object.__new__(MySQLStore)
        student = {
            "id": 7,
            "full_name": "Test Student",
            "email": "student@example.org",
            "enrollment_no": "BCA2024001",
        }
        with (
            patch.object(store, "_connection", return_value=nullcontext(object())),
            patch.object(store, "_admin_ids", return_value=[10]),
            patch.object(store, "_fetch_all", return_value=[student]),
            patch.object(store, "_fetch_one", return_value=None),
            patch.object(store, "_create_notifications") as create_notifications,
        ):
            result = store.create_student_password_reset_request(
                "BCA2024001",
                "+91 98765 43210",
                "request-id",
                "2026-12-04T10:00:00+00:00",
                "2026-12-04T09:50:00+00:00",
            )

        self.assertEqual([10], result)
        self.assertIn("+91 98765 43210", create_notifications.call_args.args[6])

    def test_request_reports_missing_admin_without_claiming_notice_was_sent(self):
        with patch.object(STORE, "create_student_password_reset_request", return_value=None):
            response = self.client.post(
                "/api/password-reset/request",
                json={
                    "identifier": "BCA2024001",
                    "mobile_number": "+91 98765 43210",
                },
            )

        self.assertEqual(503, response.status_code)
        self.assertIn("No administrator", response.json["message"])

    def test_admin_dashboard_has_password_reset_controls(self):
        response = self.client.get("/admin-dashboard.html")

        self.assertEqual(200, response.status_code)
        self.assertIn(b'id="adminStudentPasswordResetForm"', response.data)
        self.assertIn(b'id="adminChangePasswordForm"', response.data)
        self.assertIn(b'id="password-reset"', response.data)

    def test_only_admin_can_reset_student_password(self):
        with (
            patch("app._current_user", return_value={"role": "student"}),
            patch.object(STORE, "admin_reset_student_password") as reset_password,
        ):
            response = self.client.post(
                "/api/admin/reset-student-password",
                json={
                    "identifier": "BCA2024001",
                    "password": "temporary password",
                },
            )

        self.assertEqual(403, response.status_code)
        reset_password.assert_not_called()

    def test_student_password_reset_requires_a_login_session(self):
        response = self.client.post(
            "/api/admin/reset-student-password",
            json={
                "identifier": "BCA2024001",
                "password": "temporary password",
            },
        )

        self.assertEqual(401, response.status_code)

    def test_admin_reset_hashes_password_before_persisting(self):
        with (
            patch("app._current_user", return_value={"role": "admin"}),
            patch.object(STORE, "admin_reset_student_password", return_value={"id": 7}) as reset_password,
        ):
            response = self.client.post(
                "/api/admin/reset-student-password",
                json={
                    "identifier": "BCA2024001",
                    "password": "temporary password",
                },
            )

        self.assertEqual(200, response.status_code)
        self.assertEqual("BCA2024001", reset_password.call_args.args[0])
        self.assertTrue(verify_password("temporary password", reset_password.call_args.args[1]))
        self.assertIn("verified channel", response.json["message"])

    def test_admin_reset_rejects_short_password(self):
        with (
            patch("app._current_user", return_value={"role": "admin"}),
            patch.object(STORE, "admin_reset_student_password") as reset_password,
        ):
            response = self.client.post(
                "/api/admin/reset-student-password",
                json={"identifier": "BCA2024001", "password": "short"},
            )

        self.assertEqual(400, response.status_code)
        reset_password.assert_not_called()

    def test_signed_in_user_can_change_password_and_keep_current_session(self):
        current_hash = hash_password("current admin password")
        self.client.set_cookie("scms_session", "active-session")
        with (
            patch("app._current_user", return_value={"id": 4, "password_hash": current_hash}),
            patch.object(STORE, "change_password") as change_password,
        ):
            response = self.client.post(
                "/api/change-password",
                json={
                    "current_password": "current admin password",
                    "new_password": "new secure password",
                },
            )

        self.assertEqual(200, response.status_code)
        self.assertTrue(verify_password("new secure password", change_password.call_args.args[1]))
        self.assertEqual(
            hashlib.sha256(b"active-session").hexdigest(),
            change_password.call_args.args[2],
        )

    def test_wrong_current_password_does_not_change_password(self):
        with (
            patch("app._current_user", return_value={"id": 4, "password_hash": hash_password("current password")}),
            patch.object(STORE, "change_password") as change_password,
        ):
            response = self.client.post(
                "/api/change-password",
                json={
                    "current_password": "wrong password",
                    "new_password": "new secure password",
                },
            )

        self.assertEqual(401, response.status_code)
        change_password.assert_not_called()


if __name__ == "__main__":
    unittest.main()
