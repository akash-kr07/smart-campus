import hashlib
import os
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from app import app, STORE
from domain import verify_password


MAIL_SETTINGS = {
    "SCMS_PUBLIC_URL": "https://campus.example.org",
    "SCMS_SMTP_HOST": "smtp.example.org",
    "SCMS_SMTP_PORT": "587",
    "SCMS_SMTP_USERNAME": "mailer@example.org",
    "SCMS_SMTP_PASSWORD": "smtp-secret",
}


class PasswordResetRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_reset_page_is_served(self):
        response = self.client.get("/reset-password.html")

        self.assertEqual(200, response.status_code)
        self.assertEqual("no-store", response.headers["Cache-Control"])
        self.assertEqual("no-referrer", response.headers["Referrer-Policy"])
        self.assertIn(b'id="passwordResetConfirmForm"', response.data)

    def test_request_sends_one_time_link_for_requested_portal(self):
        user = {
            "id": 7,
            "email": "student@example.org",
            "full_name": "Campus Student",
        }
        with (
            patch.dict(os.environ, MAIL_SETTINGS, clear=False),
            patch.object(STORE, "find_password_reset_user", return_value=user),
            patch.object(STORE, "save_password_reset_token", return_value=True) as save_token,
            patch("app._send_password_reset_email") as send_email,
        ):
            response = self.client.post(
                "/api/password-reset/request",
                json={"email": user["email"], "portal": "student"},
            )

        self.assertEqual(202, response.status_code)
        self.assertEqual("success", response.json["status"])
        self.assertEqual(1, send_email.call_count)
        token_hash = save_token.call_args.args[1]
        self.assertEqual(64, len(token_hash))
        link = send_email.call_args.args[3]
        query = parse_qs(urlsplit(link).query)
        self.assertEqual(["student"], query["portal"])
        self.assertEqual(43, len(query["token"][0]))
        self.assertEqual(
            hashlib.sha256(query["token"][0].encode("utf-8")).hexdigest(),
            token_hash,
        )

    def test_unknown_account_gets_same_generic_response_without_sending_email(self):
        with (
            patch.dict(os.environ, MAIL_SETTINGS, clear=False),
            patch.object(STORE, "find_password_reset_user", return_value=None),
            patch("app._send_password_reset_email") as send_email,
        ):
            response = self.client.post(
                "/api/password-reset/request",
                json={"email": "unknown@example.org", "portal": "admin"},
            )

        self.assertEqual(202, response.status_code)
        self.assertIn("If an account matches", response.json["message"])
        send_email.assert_not_called()

    def test_request_cooldown_does_not_send_another_email(self):
        user = {"id": 7, "email": "student@example.org", "full_name": "Campus Student"}
        with (
            patch.dict(os.environ, MAIL_SETTINGS, clear=False),
            patch.object(STORE, "find_password_reset_user", return_value=user),
            patch.object(STORE, "save_password_reset_token", return_value=False),
            patch("app._send_password_reset_email") as send_email,
        ):
            response = self.client.post(
                "/api/password-reset/request",
                json={"email": user["email"], "portal": "student"},
            )

        self.assertEqual(202, response.status_code)
        self.assertIn("If an account matches", response.json["message"])
        send_email.assert_not_called()

    def test_delivery_failure_invalidates_issued_token(self):
        user = {"id": 7, "email": "student@example.org", "full_name": "Campus Student"}
        with (
            patch.dict(os.environ, MAIL_SETTINGS, clear=False),
            patch.object(STORE, "find_password_reset_user", return_value=user),
            patch.object(STORE, "save_password_reset_token", return_value=True),
            patch.object(STORE, "delete_password_reset_token") as delete_token,
            patch("app._send_password_reset_email", side_effect=OSError("SMTP unavailable")),
        ):
            response = self.client.post(
                "/api/password-reset/request",
                json={"email": user["email"], "portal": "student"},
            )

        self.assertEqual(503, response.status_code)
        delete_token.assert_called_once()

    def test_confirm_updates_password_hash_and_requires_matching_portal(self):
        with patch.object(STORE, "reset_password", return_value=True) as reset_password:
            response = self.client.post(
                "/api/password-reset/confirm",
                json={
                    "token": "one-time-token",
                    "portal": "admin",
                    "password": "a new secure password",
                },
            )

        self.assertEqual(200, response.status_code)
        args = reset_password.call_args.args
        self.assertEqual(
            hashlib.sha256(b"one-time-token").hexdigest(),
            args[0],
        )
        self.assertTrue(verify_password("a new secure password", args[1]))
        self.assertEqual("admin", args[3])

    def test_confirm_rejects_short_password(self):
        with patch.object(STORE, "reset_password") as reset_password:
            response = self.client.post(
                "/api/password-reset/confirm",
                json={"token": "one-time-token", "portal": "student", "password": "short"},
            )

        self.assertEqual(400, response.status_code)
        reset_password.assert_not_called()


if __name__ == "__main__":
    unittest.main()
