# IT Asset Manager

[![Build and Test](https://github.com/WRI-Indonesia/it-assets-manager/actions/workflows/build.yml/badge.svg)](https://github.com/WRI-Indonesia/it-assets-manager/actions/workflows/build.yml)

Flask-based IT asset tracking companion that keeps inventory data, scheduled notifications, and administrative workflows in one place. The project uses PostgreSQL (or SQLite for quick tests), ships with Docker support, and automates builds through GitHub Actions environments (staging + production).

## Features
- Web dashboard for managing IT assets, notifications, and administrators.
- PostgreSQL/Neon-first persistence with SQLite fallback for lightweight experimentation.
- Automatic admin bootstrap (`manage.py init-db` + `run.py` guard) so the default account is always present.
- Telegram and email notification hooks configurable via the UI, with email delivery switchable between SMTP and Mailtrap Email API (great for Railway-style hosts that block SMTP ports).
- Dockerfile + Compose definition for reproducible local development.
- GitHub Actions pipeline that builds images and materializes `.env` files from environment secrets/variables per branch.

## Project Layout
```
.
├── context/                 # Flask application code
│   ├── app/                 # Blueprints, models, templates, assets
│   ├── manage.py            # CLI helpers (init-db)
│   ├── run.py               # App entry point (ensures admin user)
│   └── requirements.txt     # Python dependencies
├── Dockerfile               # Container recipe (Python 3.11 slim)
├── compose.yml              # Local Docker Compose stack
└── .github/workflows/       # Build workflow (staging + production)
```

## Prerequisites
- Python 3.11+ (for direct execution).
- Docker & Docker Compose (for container workflow).
- PostgreSQL instance (e.g., Neon) or SQLite file.
- GitHub repository with two environments: `staging` and `production`, each populated with the required secrets/variables.

## Quick Start (Docker)
1. Copy `context/.env` or create one from the template below.
2. Build and start the stack:
   ```sh
   docker compose up --build
   ```
3. The app listens on `http://localhost:5000` (see `compose.yml`).

## Quick Start (Local Python)
```sh
cd context
python -m venv .venv && .venv\Scripts\activate  # or source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
python manage.py init-db
python run.py
```

Make sure `context/.env` (loaded via `python-dotenv`) contains the values listed below before launching the server; `run.py` will refuse to start if `ADMIN_USERNAME/ADMIN_PASSWORD` are missing or weak.

## Environment Variables
| Key | Purpose |
| --- | --- |
| `FLASK_SECRET_KEY` | Flask session signing key. |
| `SESSION_COOKIE_SECURE` | `True` in production to force HTTPS cookies. |
| `DB_TYPE` | `postgres` or `sqlite`. |
| `DB_HOST/DB_PORT/DB_NAME/DB_USER/DB_PASSWORD` | Database connection parameters (ignored for SQLite). |
| `DB_OPTIONS` | Extra SQLAlchemy query parameters (e.g., `sslmode=require`). |
| `ADMIN_USERNAME` | Email for the bootstrap administrator (normalized). |
| `ADMIN_PASSWORD` | Secure password (min 12 chars). |
| `FLASK_DEBUG` | `true/false` toggle for debug mode. |
| *(Notification settings)* | SMTP + Telegram tokens are stored in the database and editable through the Notification Settings UI—no env vars required unless you want to seed defaults (`DEFAULT_TG_TOKEN`, `MAIL_SERVER`, etc.). |

## Notification Delivery Modes
- Open **Settings → Email Notifications** and choose *SMTP* (default) or *Mailtrap API*.
- SMTP uses Flask-Mail with TLS/SSL toggles plus username/password, ideal for services where port 587 is allowed.
- Mailtrap API requires an API token and (for sandbox/testing) an Inbox ID, then sends emails via HTTPS using the official Mailtrap client—perfect for Railway and other providers that block outbound SMTP.
- Telegram notifications continue to rely on Bot Token + Chat ID and remain unchanged.

The GitHub Actions workflow (`.github/workflows/build.yml`) generates `context/.env` automatically during CI by reading the same keys from environment-scoped Secrets (sensitive) and Variables (non-sensitive).

## GitHub Actions & Branch Environments
- Pushes/PRs targeting `staging` use the `staging` environment; `main` targets `production`. Add matching secrets/variables to each Environment (Settings → Environments) so the build step can render a valid `.env`.
- The workflow installs dependencies, regenerates `context/.env`, and runs `docker build -t it-assets-management:ci -f Dockerfile .`. Extend it with deployment steps (registry push, server deploy) as needed.

## Database Maintenance
- Run schema migrations/seeding with `python context/manage.py init-db`.
- `run.py` ensures the admin exists *every* start, so updating the admin password is as simple as rotating the env var and redeploying.

## Troubleshooting
- **Missing env vars**: the CI helper fails fast when required keys are absent—populate them in the GitHub environment or local `.env`.
- **Admin bootstrap failing**: verify the email format and password length (>=12).
- **SSL DB errors**: ensure `DB_OPTIONS=sslmode=require` (Neon) and the port is open.
