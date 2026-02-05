import os
from pathlib import Path
from urllib.parse import quote_plus

from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager
from flask_apscheduler import APScheduler
from flask_wtf.csrf import CSRFProtect, generate_csrf
from dotenv import load_dotenv
from sqlalchemy import text, inspect as sa_inspect
from flask_mail import Mail

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / '.env')

db = SQLAlchemy()
login_manager = LoginManager()
scheduler = APScheduler()
csrf = CSRFProtect()
mail = Mail()
ID_MONTHS = [
    "Januari", "Februari", "Maret", "April", "Mei", "Juni",
    "Juli", "Agustus", "September", "Oktober", "November", "Desember"
]

def format_id_date(value):
    if not value:
        return ""
    try:
        month_name = ID_MONTHS[value.month - 1]
    except (IndexError, AttributeError):
        return value.strftime("%d/%m/%Y")
    return f"{value.day}/{month_name}/{value.year}"

def str_to_bool(value, default=False):
    if value is None:
        return default
    return value.strip().lower() in {'1', 'true', 'yes', 'on'}

def ensure_config_columns():
    """Ensure Config table always has the latest optional columns."""
    engine = db.engine
    inspector = sa_inspect(engine)
    try:
        existing = {col['name'] for col in inspector.get_columns('config')}
    except Exception:
        return

    required_columns = {
        'smtp_host': 'TEXT',
        'smtp_port': 'INTEGER',
        'smtp_username': 'TEXT',
        'smtp_password': 'TEXT',
        'smtp_use_tls': 'BOOLEAN DEFAULT 1',
        'smtp_use_ssl': 'BOOLEAN DEFAULT 0',
        'from_email': 'TEXT',
        'brand_name': 'TEXT',
        'brand_tagline': 'TEXT',
        'email_provider': 'TEXT',
        'mailtrap_token': 'TEXT',
        'mailtrap_inbox_id': 'TEXT',
        'mailtrap_sandbox': 'BOOLEAN DEFAULT 1',
    }

    missing = [column for column in required_columns if column not in existing]
    if not missing:
        return

    dialect = engine.dialect.name
    with engine.connect() as conn:
        for column in missing:
            ddl = required_columns[column]
            if dialect in {'postgresql', 'postgres'}:
                conn.execute(text(f"ALTER TABLE config ADD COLUMN IF NOT EXISTS {column} {ddl}"))
            else:
                conn.execute(text(f"ALTER TABLE config ADD COLUMN {column} {ddl}"))

def ensure_asset_columns():
    engine = db.engine
    if engine.dialect.name != 'sqlite':
        return

    required_columns = {
        'start_date': 'DATETIME',
        'platform_name': 'TEXT',
        'project_name': 'TEXT',
        'deputy': 'TEXT',
        'asset_type': 'TEXT',
        'vendor': 'TEXT',
        'annual_cost': 'FLOAT',
        'billing_cycle': 'TEXT',
        'tor_link': 'TEXT',
        'pic_it': 'TEXT',
        'pic_project': 'TEXT',
        'notes': 'TEXT',
    }
    with engine.connect() as conn:
        existing = {row[1] for row in conn.execute(text("PRAGMA table_info(asset)"))}
        for column, ddl in required_columns.items():
            if column not in existing:
                conn.execute(text(f"ALTER TABLE asset ADD COLUMN {column} {ddl}"))

def ensure_user_columns():
    engine = db.engine
    if engine.dialect.name != 'sqlite':
        return

    required_columns = {
        'mfa_secret': 'TEXT',
        'mfa_enabled': 'BOOLEAN DEFAULT 0',
    }

    with engine.connect() as conn:
        existing = {row[1] for row in conn.execute(text("PRAGMA table_info(user)"))}
        for column, ddl in required_columns.items():
            if column not in existing:
                conn.execute(text(f"ALTER TABLE user ADD COLUMN {column} {ddl}"))

def seed_notification_config():
    from .models import Config
    if Config.query.first():
        return

    port = os.getenv('MAIL_PORT')
    config = Config(
        tg_token=os.getenv('DEFAULT_TG_TOKEN'),
        tg_chat_id=os.getenv('DEFAULT_TG_CHAT_ID'),
        global_emails=os.getenv('DEFAULT_GLOBAL_EMAILS'),
        email_provider=os.getenv('EMAIL_PROVIDER', 'smtp'),
        smtp_host=os.getenv('MAIL_SERVER'),
        smtp_port=int(port) if port else None,
        smtp_username=os.getenv('MAIL_USERNAME'),
        smtp_password=os.getenv('MAIL_PASSWORD'),
        smtp_use_tls=str_to_bool(os.getenv('MAIL_USE_TLS'), default=True),
        smtp_use_ssl=str_to_bool(os.getenv('MAIL_USE_SSL'), default=False),
        from_email=os.getenv('MAIL_DEFAULT_SENDER'),
        brand_name=os.getenv('DEFAULT_BRAND_NAME', 'DLI Assets'),
        brand_tagline=os.getenv('DEFAULT_BRAND_TAGLINE', 'Data Lab Indonesia'),
        mailtrap_token=os.getenv('MAILTRAP_API_TOKEN'),
        mailtrap_inbox_id=os.getenv('MAILTRAP_INBOX_ID'),
        mailtrap_sandbox=str_to_bool(os.getenv('MAILTRAP_SANDBOX'), default=True),
    )
    db.session.add(config)
    db.session.commit()

def seed_billing_cycles():
    from .models import BillingCycle
    defaults = ['Monthly', 'Annually', 'Bi-annually']
    existing = {cycle.name.lower() for cycle in BillingCycle.query.all()}
    created = False
    for label in defaults:
        if label.lower() not in existing:
            db.session.add(BillingCycle(name=label))
            created = True
    if created:
        db.session.commit()

def build_database_uri():
    uri = os.getenv('SQLALCHEMY_DATABASE_URI')
    if uri:
        return uri

    db_type = (os.getenv('DB_TYPE') or 'sqlite').strip().lower()
    if db_type == 'sqlite':
        sqlite_path = os.getenv('SQLITE_PATH', 'assets.db')
        sqlite_full = (BASE_DIR / sqlite_path).resolve()
        return f"sqlite:///{sqlite_full.as_posix()}"

    driver_map = {
        'postgres': 'postgresql+psycopg2',
        'postgresql': 'postgresql+psycopg2',
        'neon': 'postgresql+psycopg2',
        'mysql': 'mysql+pymysql',
    }
    driver = driver_map.get(db_type)
    if not driver:
        raise RuntimeError("Unsupported DB_TYPE. Use sqlite, mysql, postgres, or neon.")

    user = os.getenv('DB_USER')
    password = os.getenv('DB_PASSWORD')
    host = os.getenv('DB_HOST', 'localhost')
    port = os.getenv('DB_PORT')
    name = os.getenv('DB_NAME')
    params = os.getenv('DB_OPTIONS')

    if not all([user, password, name]):
        raise RuntimeError("DB_USER, DB_PASSWORD, and DB_NAME are required when using DB_TYPE.")

    auth = f"{quote_plus(user)}:{quote_plus(password)}"
    port_part = f":{port}" if port else ''
    base = f"{driver}://{auth}@{host}{port_part}/{name}"
    if params:
        return f"{base}?{params}"
    return base


def create_app():
    app = Flask(__name__, template_folder='../templates', static_folder='../static')

    secret_key = os.getenv('FLASK_SECRET_KEY')
    if not secret_key:
        raise RuntimeError("FLASK_SECRET_KEY must be set for the application to start securely.")

    db_uri = build_database_uri()

    app.config['SECRET_KEY'] = secret_key
    app.config['SQLALCHEMY_DATABASE_URI'] = db_uri
    app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
    app.config['SESSION_COOKIE_HTTPONLY'] = True
    app.config['REMEMBER_COOKIE_HTTPONLY'] = True
    app.config['SESSION_COOKIE_SECURE'] = str_to_bool(os.getenv('SESSION_COOKIE_SECURE'), default=False)
    app.config['REMEMBER_COOKIE_SECURE'] = app.config['SESSION_COOKIE_SECURE']

    db.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = 'auth.login'
    login_manager.login_message_category = 'login'
    csrf.init_app(app)
    app.config['MAIL_SERVER'] = os.getenv('MAIL_SERVER', 'localhost')
    app.config['MAIL_PORT'] = int(os.getenv('MAIL_PORT', 25))
    app.config['MAIL_USERNAME'] = os.getenv('MAIL_USERNAME')
    app.config['MAIL_PASSWORD'] = os.getenv('MAIL_PASSWORD')
    app.config['MAIL_USE_TLS'] = str_to_bool(os.getenv('MAIL_USE_TLS'), default=True)
    app.config['MAIL_USE_SSL'] = str_to_bool(os.getenv('MAIL_USE_SSL'), default=False)
    app.config['MAIL_DEFAULT_SENDER'] = os.getenv('MAIL_DEFAULT_SENDER')
    mail.init_app(app)

    @app.context_processor
    def inject_globals():
        from .models import Config
        config = Config.query.first()
        default_name = os.getenv('DEFAULT_BRAND_NAME', 'DLI Assets')
        default_tagline = os.getenv('DEFAULT_BRAND_TAGLINE', 'Data Lab Indonesia')
        brand_name = config.brand_name if config and config.brand_name else default_name
        brand_tagline = config.brand_tagline if config and config.brand_tagline else default_tagline
        return {
            'csrf_token': generate_csrf,
            'brand_name': brand_name,
            'brand_tagline': brand_tagline,
            'format_id_date': format_id_date,
        }
    
    with app.app_context():
        from . import routes, auth
        app.register_blueprint(auth.bp)
        app.register_blueprint(routes.bp)
        db.create_all()
        ensure_config_columns()
        ensure_asset_columns()
        ensure_user_columns()
        seed_notification_config()
        seed_billing_cycles()
        
        # Start Scheduler logic...
        if not scheduler.running:
            from .helpers import run_expiry_check
            scheduler.add_job(id='expiry_check', func=run_expiry_check, args=[app], trigger='interval', hours=24)
            scheduler.start()
            
    return app
