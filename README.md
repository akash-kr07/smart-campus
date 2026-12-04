# Smart Campus Complaint Management

The project is a web app using HTML, CSS, JavaScript, Flask REST APIs, Flask-SocketIO, Chart.js, and an offline Naive Bayes category suggester. Local development uses XAMPP MariaDB/MySQL. On Render, the same Flask app uses Render PostgreSQL through `DATABASE_URL`; the screens and API behavior stay the same.

## Local setup

1. Open the XAMPP Control Panel and start **MySQL**. XAMPP's MySQL port is set to `3307` because another MySQL service uses `3306`. The original config is backed up as `C:\xampp\mysql\bin\my.ini.scms-backup`.
2. Install Python dependencies once:

   ```powershell
   python -m pip install -r requirements.txt
   ```

3. Run `run-project.bat`, or start the Flask server manually:

   ```powershell
   python app.py
   ```

4. Open `http://127.0.0.1:8000/admin-login.html`. VS Code Live Server on ports 5500/5501 is also supported and connects to the Flask API on port 8000, as long as Flask and XAMPP MySQL are running.

The app connects to XAMPP at `127.0.0.1:3307` as `root` with an empty password by default. If the local MySQL account has a password or uses a different port, set `SCMS_MYSQL_PASSWORD` or `SCMS_MYSQL_PORT` in the same PowerShell window before starting `app.py`. Other connection settings are `SCMS_MYSQL_HOST`, `SCMS_MYSQL_USER`, and `SCMS_MYSQL_DATABASE`.

On its first run, Flask creates the `smart_campus_portal` database and required tables. It imports the existing `data/store.sqlite3` records once, including accounts, complaints, status history, notifications, and feedback. The SQLite database is not deleted or modified. If MySQL already contains records without the import marker, startup stops rather than merging data or risking duplicate IDs.

Existing accounts and passwords are preserved during import. The initial local admin credentials are ID `12345` and password `54321` if the database needs a fresh admin. Change default credentials before sharing access to the machine.

## Render deployment

The root `render.yaml` is a Render Blueprint for the Flask web service and a managed PostgreSQL database. To deploy:

1. Push the project to GitHub and select **New + → Blueprint** in Render.
2. Connect the repository and apply the Blueprint. Render supplies the PostgreSQL `DATABASE_URL`; the app creates its tables on startup. Before the first successful deploy, add `SCMS_INITIAL_ADMIN_ID` and `SCMS_INITIAL_ADMIN_PASSWORD` in the service's Environment settings (the password must be at least 12 characters). These private values are intentionally not stored in Git.
3. After the service URL is assigned, set `SCMS_SOCKET_ALLOWED_ORIGINS` to its origin (for example, `https://your-service.onrender.com`). Add custom domains as comma-separated origins.
4. Configure password-reset email in the Render service Environment settings: set `SCMS_PUBLIC_URL` to the HTTPS site URL, plus `SCMS_SMTP_HOST`, `SCMS_SMTP_PORT`, `SCMS_SMTP_USERNAME`, `SCMS_SMTP_PASSWORD`, and optionally `SCMS_MAIL_FROM`. Use an SMTP provider's credentials; do not put them in Git. Port `587` uses STARTTLS and port `465` uses implicit TLS.
5. Open `/api/health` and verify the response reports `"database":"postgresql"`. Then test registration, login, and password reset.

The Render service uses Gunicorn and the `PORT` provided by Render. Local runs without `DATABASE_URL` continue to use XAMPP MySQL. Never commit database credentials.

The app imports `data/store.sqlite3` once if that file is present on the deployed instance. Local MySQL data is not automatically copied to Render; migrate it separately if you need to retain existing records. Render's default filesystem is ephemeral, so uploaded complaint photos can be lost when the service restarts or deploys. Attach a persistent disk at `/var/data/uploads` and set `SCMS_UPLOADS_DIR=/var/data/uploads` to retain photos. Review Render's current plan limits before using a free service/database for production data.

## Features and implementation

- **Flask REST API:** The existing registration, login, complaint, timeline, photo, notification, feedback, and status-update API contracts are served by `app.py`.
- **Password recovery:** Students and admins can request a one-time email link that expires after 15 minutes. Resetting a password invalidates existing sessions; SMTP settings must be configured for email delivery.
- **Database:** Account and complaint records, timelines, sessions, notifications, and feedback use MySQL locally or PostgreSQL on Render, with foreign keys and transactions. The SQLite file remains as a backup/source for the one-time import.
- **Live notifications:** Flask-SocketIO pushes notification refresh events to the affected student's or admin's open sessions. The existing 10-second polling remains as a fallback if the Socket.IO client cannot load.
- **Admin workspace pages:** Overview, Complaint dashboard, and Analytics open as separate pages with the same admin navigation and session.
- **Local ML category suggestions:** A small Multinomial Naive Bayes model suggests a category from the complaint title and description. It runs locally, sends no complaint text to an external AI service, and never changes the student's selection without consent.
- **Dashboard graphs:** Chart.js shows complaint totals by department and status. It is loaded from jsDelivr and needs an internet connection; complaint management and the local ML model do not.
- **Complaint priority:** Electrical hazards, exposed wires, major water leaks, and flooding are Urgent; important equipment failures are High; ordinary maintenance defaults to Medium; minor issues and suggestions are Low. Admin reports remain priority-sorted.
- **Photos, timelines, and feedback:** Photos are optional and stored in `uploads/`. Students can review status history and provide one 1-to-5 rating after resolution.
- **Staff section:** Staff functionality is intentionally not included.

## GitHub code management

Push the source to a GitHub repository before connecting it to Render. The `.github/workflows/tests.yml` workflow runs the test suite on pushes and pull requests using a temporary MySQL service. Review the files selected for upload; `.gitignore` excludes local database files, uploaded photos, and `.env` files. Never commit database credentials or private student data.

## Existing test suite

Run the SQLite compatibility and local ML tests with:

```powershell
python -m unittest discover -s tests -v
```

