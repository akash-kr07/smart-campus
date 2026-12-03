import os
import unittest
from unittest.mock import patch

from app import LOCAL_FRONTEND_ORIGINS, app, socket_allowed_origins


class LocalFrontendCORSTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_allows_live_server_login_preflight_with_credentials(self):
        response = self.client.options(
            "/api/login",
            headers={
                "Origin": "http://127.0.0.1:5500",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type",
            },
        )

        self.assertEqual(200, response.status_code)
        self.assertEqual(
            "http://127.0.0.1:5500",
            response.headers["Access-Control-Allow-Origin"],
        )
        self.assertEqual("true", response.headers["Access-Control-Allow-Credentials"])
        self.assertIn("POST", response.headers["Access-Control-Allow-Methods"])
        self.assertIn("Content-Type", response.headers["Access-Control-Allow-Headers"])
        response.close()

    def test_does_not_allow_unconfigured_origins(self):
        response = self.client.options(
            "/api/login",
            headers={
                "Origin": "http://127.0.0.1:5502",
                "Access-Control-Request-Method": "POST",
            },
        )

        self.assertNotIn("Access-Control-Allow-Origin", response.headers)
        response.close()

    def test_includes_configured_deployment_socket_origins(self):
        with patch.dict(
            os.environ,
            {"SCMS_SOCKET_ALLOWED_ORIGINS": "https://campus.onrender.com/, https://campus.example.org"},
        ):
            origins = socket_allowed_origins()

        self.assertEqual(LOCAL_FRONTEND_ORIGINS, origins[:len(LOCAL_FRONTEND_ORIGINS)])
        self.assertEqual(
            ("https://campus.onrender.com", "https://campus.example.org"),
            origins[len(LOCAL_FRONTEND_ORIGINS):],
        )


if __name__ == "__main__":
    unittest.main()
