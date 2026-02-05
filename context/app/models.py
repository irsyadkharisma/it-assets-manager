from . import db  # This imports 'db' from app/__init__.py
from flask_login import UserMixin

class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(191), unique=True, nullable=False)
    password = db.Column(db.String(255), nullable=False)
    can_edit = db.Column(db.Boolean, default=False)
    mfa_secret = db.Column(db.String(32))
    mfa_enabled = db.Column(db.Boolean, default=False)

class Category(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), unique=True, nullable=False)


class BillingCycle(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(50), unique=True, nullable=False)


class Asset(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    platform_name = db.Column(db.String(120), nullable=False)
    project_name = db.Column(db.String(120), nullable=False)
    deputy = db.Column(db.String(120), nullable=False)
    asset_type = db.Column(db.String(80), nullable=False)
    vendor = db.Column(db.String(120), nullable=False)
    start_date = db.Column(db.DateTime, nullable=False)
    expiry_date = db.Column(db.DateTime, nullable=False)
    annual_cost = db.Column(db.Float, nullable=False)
    billing_cycle = db.Column(db.String(50), nullable=False)
    tor_link = db.Column(db.String(2048))
    pic_it = db.Column(db.String(120), nullable=False)
    pic_project = db.Column(db.String(120), nullable=False)
    notes = db.Column(db.Text, nullable=False)
    category = db.Column(db.String(50), nullable=False)
    emails = db.Column(db.Text, nullable=False)
    notified = db.Column(db.Boolean, default=False)

class Config(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    tg_token = db.Column(db.String(100))
    tg_chat_id = db.Column(db.String(50))
    global_emails = db.Column(db.Text)
    email_provider = db.Column(db.String(50), default='smtp')
    smtp_host = db.Column(db.String(120))
    smtp_port = db.Column(db.Integer)
    smtp_username = db.Column(db.String(120))
    smtp_password = db.Column(db.String(255))
    smtp_use_tls = db.Column(db.Boolean, default=True)
    smtp_use_ssl = db.Column(db.Boolean, default=False)
    from_email = db.Column(db.String(120))
    brand_name = db.Column(db.String(120))
    brand_tagline = db.Column(db.String(200))
    mailtrap_token = db.Column(db.String(255))
    mailtrap_inbox_id = db.Column(db.String(120))
    mailtrap_sandbox = db.Column(db.Boolean, default=True)
