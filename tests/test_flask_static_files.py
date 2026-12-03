import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import app


class FlaskStaticFileTests(unittest.TestCase):
    def setUp(self):
        self.client = app.test_client()

    def test_serves_home_page(self):
        response = self.client.get("/")
        self.assertEqual(200, response.status_code)
        self.assertIn(b"Smart Campus", response.data)
        response.close()

    def test_hides_server_files_and_local_data(self):
        for path in ("/app.py", "/.env", "/data/store.sqlite3"):
            with self.subTest(path=path):
                self.assertEqual(404, self.client.get(path).status_code)

    def test_serves_photos_from_configured_upload_directory(self):
        with tempfile.TemporaryDirectory() as upload_dir:
            Path(upload_dir, "complaint_test.png").write_bytes(b"test photo")
            with patch("app.UPLOADS_DIR", Path(upload_dir)):
                response = self.client.get("/uploads/complaint_test.png")
                self.assertEqual(200, response.status_code)
                self.assertEqual(b"test photo", response.data)
                response.close()

    def test_admin_workspace_tools_open_as_separate_pages(self):
        pages = {}
        for path in (
            "/admin-dashboard.html",
            "/admin-complaints.html",
            "/admin-analytics.html",
        ):
            response = self.client.get(path)
            self.assertEqual(200, response.status_code)
            pages[path] = response.get_data(as_text=True)
            response.close()

        self.assertIn("Workspace overview", pages["/admin-dashboard.html"])
        self.assertIn("href=\"admin-complaints.html\"", pages["/admin-dashboard.html"])
        self.assertNotIn("adminComplaintsBody", pages["/admin-dashboard.html"])
        self.assertIn("id=\"adminComplaintsBody\"", pages["/admin-complaints.html"])
        self.assertNotIn("departmentChart", pages["/admin-complaints.html"])
        self.assertIn("id=\"departmentChart\"", pages["/admin-analytics.html"])
        self.assertNotIn("adminComplaintsBody", pages["/admin-analytics.html"])


if __name__ == "__main__":
    unittest.main()
