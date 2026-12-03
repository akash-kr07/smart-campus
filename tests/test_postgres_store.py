import unittest

from mysql_store import MySQLStore


class FakeCursor:
    def __init__(self):
        self.query = None
        self.params = None
        self.rowcount = 1

    def execute(self, query, params):
        self.query = query
        self.params = params

    def fetchone(self):
        return (42,)

    def close(self):
        pass


class FakePostgresConnection:
    def __init__(self):
        self.executed_cursor = FakeCursor()

    def get_dsn_parameters(self):
        return {}

    def cursor(self):
        return self.executed_cursor


class PostgreSQLStoreCompatibilityTests(unittest.TestCase):
    def test_insert_returns_generated_id(self):
        connection = FakePostgresConnection()

        inserted_id, rowcount = MySQLStore._execute(
            connection,
            "INSERT INTO users (full_name) VALUES (%s)",
            ("Student",),
        )

        self.assertEqual(42, inserted_id)
        self.assertEqual(1, rowcount)
        self.assertTrue(connection.executed_cursor.query.endswith("RETURNING id"))
        self.assertEqual(("Student",), connection.executed_cursor.params)

    def test_notification_insert_ignores_duplicate_event(self):
        connection = FakePostgresConnection()

        MySQLStore._execute(
            connection,
            """
            INSERT IGNORE INTO notifications (recipient_id, event_key)
            VALUES (%s, %s)
            """,
            (7, "complaint:1:submitted"),
        )

        query = connection.executed_cursor.query
        self.assertIn("ON CONFLICT (recipient_id, event_key) DO NOTHING", query)
        self.assertNotIn("INSERT IGNORE", query)


if __name__ == "__main__":
    unittest.main()
