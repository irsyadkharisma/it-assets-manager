import os

from app import create_app, db
from app.models import User
from app.helpers import normalize_email
from werkzeug.security import generate_password_hash, check_password_hash

PASSWORD_MIN_LENGTH = 12
WEAK_PASSWORDS = {'admin123', 'password', 'changeme', ''}

app = create_app()

def ensure_admin():
    raw_username = os.getenv('ADMIN_USERNAME')
    password = os.getenv('ADMIN_PASSWORD')

    if not raw_username or not password:
        raise RuntimeError("ADMIN_USERNAME and ADMIN_PASSWORD must be set before starting the server.")

    try:
        username = normalize_email(raw_username)
    except ValueError as exc:
        raise RuntimeError(f"ADMIN_USERNAME invalid: {exc}") from exc

    if len(password) < PASSWORD_MIN_LENGTH or password.lower() in WEAK_PASSWORDS:
        raise RuntimeError("ADMIN_PASSWORD must be at least 12 characters and not a common default.")

    admin = User.query.filter_by(username=username).first()

    if not admin:
        admin = User(username=username, password=generate_password_hash(password), can_edit=True)
        db.session.add(admin)
        db.session.commit()
    else:
        if not check_password_hash(admin.password, password):
            admin.password = generate_password_hash(password)
            db.session.commit()

        if not admin.can_edit:
            admin.can_edit = True
            db.session.commit()

with app.app_context():
    ensure_admin()

if __name__ == '__main__':
    debug_mode = os.getenv('FLASK_DEBUG', 'false').strip().lower() in {'1', 'true', 'yes', 'on'}
    app.run(host='0.0.0.0', port=5000, debug=debug_mode)
