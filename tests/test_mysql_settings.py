from contextlib import nullcontext
import os
import unittest
from unittest.mock import patch

from mysql_store import MySQLStore, mysql_settings


class MySQLSettingsTests(unittest.TestCase):
    def test_disables_database_creation_for_precreated_hosted_database(self):
        with patch.dict(os.environ, {"SCMS_MYSQL_CREATE_DATABASE": "false"}):
            self.assertFalse(mysql_settings()["create_database"])

    def test_rejects_invalid_database_creation_setting(self):
        with patch.dict(os.environ, {"SCMS_MYSQL_CREATE_DATABASE": "sometimes"}):
            with self.assertRaisesRegex(RuntimeError, "must be true or false"):
                mysql_settings()

    def test_postgres_requires_secure_initial_admin_credentials(self):
        store = MySQLStore.__new__(MySQLStore)
        store.backend = "postgresql"
        store._connection = lambda: nullcontext(object())

        with patch.dict(os.environ, {}, clear=True), patch.object(
            MySQLStore, "_fetch_one", return_value=None
        ):
            with self.assertRaisesRegex(RuntimeError, "at least 12 characters"):
                store._ensure_default_admin()

    def test_postgres_bootstraps_admin_with_configured_credentials(self):
        store = MySQLStore.__new__(MySQLStore)
        store.backend = "postgresql"
        store._connection = lambda: nullcontext(object())

        with patch.dict(
            os.environ,
            {
                "SCMS_INITIAL_ADMIN_ID": "campus-admin",
                "SCMS_INITIAL_ADMIN_PASSWORD": "A-strong-password-123",
            },
        ), patch.object(
            MySQLStore, "_fetch_one", return_value=None
        ), patch.object(MySQLStore, "_execute") as execute:
            store._ensure_default_admin()

        params = execute.call_args.args[2]
        self.assertEqual("campus-admin", params[4])
        self.assertNotEqual("A-strong-password-123", params[2])


if __name__ == "__main__":
    unittest.main()
