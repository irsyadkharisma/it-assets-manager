import os

from io import BytesIO
from flask import Blueprint, render_template, request, redirect, url_for, flash, current_app, send_file
from flask_login import login_required, current_user
from werkzeug.security import generate_password_hash
from datetime import datetime, date
import urllib.parse

from . import format_id_date
from .models import db, Asset, Category, BillingCycle, Config, User
from .helpers import (
    send_telegram,
    send_email_message,
    normalize_email,
    _collect_recipients,
    format_rupiah,
    markdown_escape,
    compose_telegram_message,
    compose_email_body,
)
from sqlalchemy.schema import CreateTable
from .mfa import generate_mfa_secret, otpauth_uri, verify_totp, qr_data_uri

bp = Blueprint('routes', __name__)
PROTECTED_ADMIN_IDS = {0, 1}

def is_protected_admin(user):
    if not user:
        return False
    env_username = os.getenv('ADMIN_USERNAME')
    normalized_env = None
    if env_username:
        try:
            normalized_env = normalize_email(env_username, required=False)
        except ValueError:
            normalized_env = env_username.strip().lower()
    return user.id in PROTECTED_ADMIN_IDS or (normalized_env and user.username == normalized_env)

def parse_date(value, field_name):
    if not value:
        raise ValueError(f"{field_name} is required.")
    value = value.strip()
    for fmt in ('%d/%m/%Y', '%Y-%m-%d'):
        try:
            return datetime.strptime(value, fmt)
        except ValueError:
            continue
    raise ValueError(f"{field_name} must be in DD/MM/YYYY format.")

def _require_value(value, label):
    if value is None:
        value = ''
    value = str(value).strip()
    if not value:
        raise ValueError(f"{label} is required.")
    return value

def get_required_text(field_name, label):
    return _require_value(request.form.get(field_name), label)

def parse_required_float(value, field_name="Value"):
    numeric = _require_value(value, field_name)
    try:
        return float(numeric)
    except ValueError:
        raise ValueError(f"{field_name} must be a number.")

def format_rupiah(value):
    if value is None:
        return "-"
    try:
        return "Rp {:,.0f}".format(float(value)).replace(",", ".")
    except (ValueError, TypeError):
        return f"Rp {value}"

def markdown_escape(text):
    if text is None:
        return ""
    replacements = {
        '\\': '\\\\',
        '`': r'\`',
        '*': r'\*',
        '_': r'\_',
        '{': r'\{',
        '}': r'\}',
        '[': r'\[',
        ']': r'\]',
        '(': r'\(',
        ')': r'\)',
        '#': r'\#',
        '+': r'\+',
        '-': r'\-',
        '.': r'\.',
        '!': r'\!',
    }
    return ''.join(replacements.get(ch, ch) for ch in text)

@bp.route('/')
def home():
    if current_user.is_authenticated:
        return redirect(url_for('routes.assets_page'))
    return redirect(url_for('auth.login'))

@bp.route('/assets')
@login_required
def assets_page():
    assets = Asset.query.order_by(Asset.expiry_date).all()
    categories = Category.query.order_by(Category.name).all()
    billing_cycles = BillingCycle.query.order_by(BillingCycle.name).all()
    deputy_options = sorted({asset.deputy for asset in assets if asset.deputy})
    today = datetime.utcnow().date()
    for asset in assets:
        if asset.expiry_date:
            try:
                days_left = (asset.expiry_date.date() - today).days
            except AttributeError:
                days_left = (asset.expiry_date - datetime.combine(today, datetime.min.time())).days
            asset.days_left = days_left
        else:
            asset.days_left = None
    return render_template(
        'assets.html',
        assets=assets,
        categories=categories,
        billing_cycles=billing_cycles,
        deputy_options=deputy_options,
    )

@bp.route('/add_asset', methods=['POST'])
@login_required
def add_asset():
    if not current_user.can_edit:
        flash("No permission")
        return redirect(url_for('routes.assets_page'))
    try:
        start_date = parse_date(request.form.get('start_date'), "Start date")
        expiry_date = parse_date(request.form.get('expiry'), "Expiry date")
        annual_cost = parse_required_float(request.form.get('annual_cost'), "Cost (Rp)")
        asset_name = get_required_text('name', "Nama Asset")
        category_value = get_required_text('category', "Category")
        project_value = get_required_text('project_name', "Project")
        deputy_value = get_required_text('deputy', "Deputy")
        vendor_value = get_required_text('vendor', "Vendor")
        billing_cycle_value = get_required_text('billing_cycle', "Billing cycle")
        pic_it_value = get_required_text('pic_it', "PIC IT")
        pic_project_value = get_required_text('pic_project', "PIC Project")
        emails_value = get_required_text('emails', "PIC Emails")
        notes_value = get_required_text('notes', "Notes")
        tor_link_value = request.form.get('tor_link', '').strip() or None
    except ValueError as exc:
        flash(str(exc))
        return redirect(url_for('routes.assets_page'))

    if not Category.query.filter_by(name=category_value).first():
        flash("Selected category is invalid.")
        return redirect(url_for('routes.assets_page'))

    if not BillingCycle.query.filter_by(name=billing_cycle_value).first():
        flash("Selected billing cycle is invalid.")
        return redirect(url_for('routes.assets_page'))

    new_asset = Asset(
        name=asset_name,
        platform_name=asset_name,
        project_name=project_value,
        deputy=deputy_value,
        asset_type=category_value,
        vendor=vendor_value,
        start_date=start_date,
        expiry_date=expiry_date,
        annual_cost=annual_cost,
        billing_cycle=billing_cycle_value,
        tor_link=tor_link_value,
        pic_it=pic_it_value,
        pic_project=pic_project_value,
        notes=notes_value,
        category=category_value,
        emails=emails_value
    )
    if new_asset.start_date > new_asset.expiry_date:
        flash("Start date cannot be after expiry date.")
        return redirect(url_for('routes.assets_page'))
    db.session.add(new_asset)
    db.session.commit()
    return redirect(url_for('routes.assets_page'))

@bp.route('/assets/export/excel')
@login_required
def export_assets_excel():
    assets = Asset.query.order_by(Asset.expiry_date).all()
    try:
        from openpyxl import Workbook
    except ImportError:
        flash("Excel export requires openpyxl. Add it to requirements and restart.")
        return redirect(url_for('routes.assets_page'))

    wb = Workbook()
    ws = wb.active
    ws.title = "Assets"

    headers = [
        "Nama Asset", "Tipe/Kategori", "Project", "Deputy", "Vendor",
        "Billing Cycle", "Mulai", "Berakhir", "Cost (Rp)", "TOR Link",
        "PIC IT", "PIC Project", "PIC Emails", "Notes"
    ]
    ws.append(headers)

    for asset in assets:
        ws.append([
            asset.name,
            asset.category,
            asset.project_name,
            asset.deputy,
            asset.vendor,
            asset.billing_cycle,
            format_id_date(asset.start_date),
            format_id_date(asset.expiry_date),
            asset.annual_cost,
            asset.tor_link or "",
            asset.pic_it,
            asset.pic_project,
            asset.emails,
            asset.notes
        ])

    output = BytesIO()
    wb.save(output)
    output.seek(0)
    filename = f"assets_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return send_file(
        output,
        as_attachment=True,
        download_name=filename,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )

@bp.route('/assets/export/pdf')
@login_required
def export_assets_pdf():
    assets = Asset.query.order_by(Asset.expiry_date).all()
    try:
        from reportlab.lib.pagesizes import A4, landscape
        from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
        from reportlab.lib import colors
        from reportlab.lib.styles import getSampleStyleSheet
    except ImportError:
        flash("PDF export requires reportlab. Add it to requirements and restart.")
        return redirect(url_for('routes.assets_page'))

    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=landscape(A4), rightMargin=20, leftMargin=20, topMargin=20, bottomMargin=20)
    styles = getSampleStyleSheet()
    title = Paragraph("DLI Asset Export", styles['Heading2'])
    subtitle = Paragraph(f"Generated: {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}", styles['Normal'])

    data = [[
        "Nama Asset", "Kategori", "Project", "Deputy", "Vendor", "Billing",
        "Mulai", "Berakhir", "Cost (Rp)", "TOR Link", "PIC IT", "PIC Project", "Notes"
    ]]
    for asset in assets:
        data.append([
            asset.name,
            asset.category,
            asset.project_name,
            asset.deputy,
            asset.vendor,
            asset.billing_cycle,
            format_id_date(asset.start_date),
            format_id_date(asset.expiry_date),
            f"Rp {asset.annual_cost}",
            asset.tor_link or "",
            asset.pic_it,
            asset.pic_project,
            asset.notes
        ])

    table = Table(data, repeatRows=1, colWidths=[70, 70, 90, 70, 70, 70, 70, 70, 70, 80, 70, 80, 150])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.HexColor("#0f172a")),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#cbd5f5")),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
    ]))

    doc.build([title, subtitle, Spacer(1, 12), table])
    buffer.seek(0)
    filename = f"assets_{datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"
    return send_file(buffer, as_attachment=True, download_name=filename, mimetype="application/pdf")

@bp.route('/assets/<int:asset_id>/update', methods=['POST'])
@login_required
def update_asset(asset_id):
    if not current_user.can_edit:
        return "Unauthorized", 403
    asset = Asset.query.get(asset_id)
    if not asset:
        flash("Asset not found.")
        return redirect(url_for('routes.assets_page'))
    try:
        asset.name = get_required_text('name', "Nama Asset")
        asset.platform_name = asset.name
        category_value = get_required_text('category', "Category")
        billing_cycle_value = get_required_text('billing_cycle', "Billing cycle")
        if not Category.query.filter_by(name=category_value).first():
            raise ValueError("Selected category is invalid.")
        if not BillingCycle.query.filter_by(name=billing_cycle_value).first():
            raise ValueError("Selected billing cycle is invalid.")
        asset.category = category_value
        asset.asset_type = category_value
        asset.project_name = get_required_text('project_name', "Project")
        asset.deputy = get_required_text('deputy', "Deputy")
        asset.vendor = get_required_text('vendor', "Vendor")
        asset.billing_cycle = billing_cycle_value
        asset.pic_it = get_required_text('pic_it', "PIC IT")
        asset.pic_project = get_required_text('pic_project', "PIC Project")
        asset.emails = get_required_text('emails', "PIC Emails")
        asset.notes = get_required_text('notes', "Notes")
        asset.tor_link = request.form.get('tor_link', '').strip() or None
        asset.annual_cost = parse_required_float(request.form.get('annual_cost'), "Cost (Rp)")
        start_val = request.form.get('start_date')
        expiry_val = request.form.get('expiry') or request.form.get('expiry_date')
        asset.start_date = parse_date(start_val, "Start date")
        asset.expiry_date = parse_date(expiry_val, "Expiry date")
    except ValueError as exc:
        flash(str(exc))
        return redirect(url_for('routes.assets_page'))

    if asset.start_date > asset.expiry_date:
        flash("Start date cannot be after expiry date.")
        return redirect(url_for('routes.assets_page'))

    db.session.commit()
    flash(f"{asset.name} updated.")
    return redirect(url_for('routes.assets_page'))

@bp.route('/assets/<int:asset_id>/notify', methods=['POST'])
@login_required
def notify_asset(asset_id):
    if not current_user.can_edit:
        return "Unauthorized", 403

    asset = Asset.query.get(asset_id)
    if not asset:
        flash("Asset not found.")
        return redirect(url_for('routes.assets_page'))

    config = Config.query.first()
    if not config or not config.tg_token or not config.tg_chat_id:
        flash("Telegram settings are incomplete.")
        return redirect(url_for('routes.assets_page'))

    message = compose_telegram_message(asset)

    try:
        send_telegram(config.tg_token, config.tg_chat_id, message)
        flash("Telegram notification sent.")
    except Exception as exc:
        current_app.logger.exception("Manual notification failed")
        flash(f"Failed to send notification: {exc}")
    return redirect(url_for('routes.assets_page'))

@bp.route('/assets/<int:asset_id>/notify/email', methods=['POST'])
@login_required
def notify_asset_email(asset_id):
    if not current_user.can_edit:
        return "Unauthorized", 403

    asset = Asset.query.get(asset_id)
    if not asset:
        flash("Asset not found.")
        return redirect(url_for('routes.assets_page'))

    config = Config.query.first()
    if not config:
        flash("Email settings are incomplete.")
        return redirect(url_for('routes.assets_page'))

    recipients = _collect_recipients(config.global_emails, asset.emails)
    if not recipients:
        flash("No email recipients configured for this asset.")
        return redirect(url_for('routes.assets_page'))

    days_left = None
    if asset.expiry_date:
        days_left = (asset.expiry_date.date() - date.today()).days
    expiry_text = format_id_date(asset.expiry_date) if asset.expiry_date else "-"
    days_text = f"{max(days_left, 0)} days" if days_left is not None else "unknown days"
    expiry_text_dash = expiry_text.replace('/', '-') if expiry_text != "-" else "-"
    expiry_line = f"Akan berakhir dalam {days_text} pada {expiry_text_dash}."
    body = compose_email_body(asset, expiry_line)

    try:
        send_email_message(
            config,
            recipients,
            f"Asset expiry notice: {asset.name}",
            body
        )
        flash("Email notification sent.")
    except Exception as exc:
        current_app.logger.exception("Manual email notification failed")
        flash(f"Failed to send email notification: {exc}")
    return redirect(url_for('routes.assets_page'))

@bp.route('/settings/sql-dump', methods=['POST'])
@login_required
def sql_dump():
    if not current_user.can_edit:
        return "Unauthorized", 403

    db_type = (os.getenv('DB_TYPE') or 'sqlite').strip().lower()
    if db_type not in {'mysql', 'postgres', 'postgresql', 'neon'}:
        flash("SQL dump is available only for MySQL or PostgreSQL.")
        return redirect(url_for('routes.settings'))

    dialect = db.engine.dialect
    lines = [f"-- SQL dump generated {datetime.now().isoformat()}"]
    for table in db.metadata.sorted_tables:
        lines.append(str(CreateTable(table).compile(dialect=dialect)) + ";")
        rows = db.session.execute(table.select()).mappings().all()
        for row in rows:
            stmt = table.insert().values(**row).compile(
                dialect=dialect,
                compile_kwargs={"literal_binds": True}
            )
            lines.append(str(stmt) + ";")
        lines.append("")

    buffer = BytesIO("\n".join(lines).encode("utf-8"))
    filename = f"itam_dump_{datetime.now().strftime('%Y%m%d_%H%M%S')}.sql"
    return send_file(buffer, as_attachment=True, download_name=filename, mimetype="application/sql")

@bp.route('/settings/sql-import', methods=['POST'])
@login_required
def sql_import():
    if not current_user.can_edit:
        return "Unauthorized", 403

    db_type = (os.getenv('DB_TYPE') or 'sqlite').strip().lower()
    if db_type not in {'mysql', 'postgres', 'postgresql', 'neon'}:
        flash("SQL import is available only for MySQL or PostgreSQL.")
        return redirect(url_for('routes.settings'))

    uploaded = request.files.get('sql_file')
    if not uploaded or uploaded.filename == '':
        flash("Choose an .sql file to import.")
        return redirect(url_for('routes.settings'))

    try:
        content = uploaded.read().decode('utf-8')
    except UnicodeDecodeError:
        flash("SQL file must be UTF-8 encoded.")
        return redirect(url_for('routes.settings'))

    statements = []
    buffer = []
    in_block_comment = False
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith('/*'):
            in_block_comment = True
        if in_block_comment:
            if line.endswith('*/'):
                in_block_comment = False
            continue
        if line.startswith('--'):
            continue
        buffer.append(raw_line)
        if line.endswith(';'):
            stmt = '\n'.join(buffer).rstrip().rstrip(';').strip()
            if stmt:
                statements.append(stmt)
            buffer = []
    if buffer:
        stmt = '\n'.join(buffer).rstrip().strip()
        if stmt:
            statements.append(stmt)

    if not statements:
        flash("No SQL statements detected in the uploaded file.")
        return redirect(url_for('routes.settings'))

    try:
        with db.engine.begin() as connection:
            for stmt in statements:
                connection.exec_driver_sql(stmt)
        flash(f"SQL import completed. Executed {len(statements)} statement(s).")
    except Exception as exc:
        current_app.logger.exception("SQL import failed")
        flash(f"SQL import failed: {exc}")
    return redirect(url_for('routes.settings'))

@bp.route('/settings/notifications', methods=['POST'])
@login_required
def update_notifications():
    if not current_user.can_edit:
        return "Unauthorized", 403

    config = Config.query.first() or Config()
    section = request.form.get('section', 'all')

    def set_text(attr, key):
        if key in request.form:
            value = request.form.get(key, '').strip()
            setattr(config, attr, value or None)

    def set_bool(attr, key):
        if key in request.form:
            values = request.form.getlist(key)
            setattr(config, attr, '1' in values)

    def set_int(attr, key):
        if key in request.form:
            value = request.form.get(key)
            setattr(config, attr, int(value) if value else None)

    if section in {'all', 'branding'}:
        set_text('brand_name', 'brand_name')
        set_text('brand_tagline', 'brand_tagline')

    if section in {'all', 'telegram'}:
        set_text('tg_token', 'tg_token')
        set_text('tg_chat_id', 'tg_chat_id')

    if section in {'all', 'email'}:
        if 'email_provider' in request.form:
            provider = (request.form.get('email_provider') or 'smtp').strip().lower()
            if provider not in {'smtp', 'mailtrap_api'}:
                provider = 'smtp'
            config.email_provider = provider
        set_text('smtp_host', 'smtp_host')
        set_int('smtp_port', 'smtp_port')
        set_text('smtp_username', 'smtp_username')
        if 'smtp_password' in request.form:
            password = request.form.get('smtp_password')
            if password:
                config.smtp_password = password
        set_bool('smtp_use_tls', 'smtp_use_tls')
        set_bool('smtp_use_ssl', 'smtp_use_ssl')
        if config.smtp_use_tls and config.smtp_use_ssl:
            config.smtp_use_ssl = False
        set_text('from_email', 'from_email')
        set_text('global_emails', 'global_emails')
        set_text('mailtrap_token', 'mailtrap_token')
        set_text('mailtrap_inbox_id', 'mailtrap_inbox_id')
        set_bool('mailtrap_sandbox', 'mailtrap_sandbox')

    if not config.id:
        db.session.add(config)
    db.session.commit()
    flash("Settings saved!")
    return redirect(url_for('routes.settings') + '#notifications')

@bp.route('/notifications')
@login_required
def notifications():
    flash("Notification settings moved under Settings.")
    return redirect(url_for('routes.settings') + '#notifications')

@bp.route('/categories', methods=['GET', 'POST'])
@login_required
def categories():
    if request.method == 'POST':
        if not current_user.can_edit:
            return "Unauthorized", 403
        name = request.form.get('name', '').strip()
        if not name:
            flash("Category name is required.")
        elif Category.query.filter_by(name=name).first():
            flash("Category already exists.")
        else:
            db.session.add(Category(name=name))
            db.session.commit()
            flash(f"Category {name} added.")
        return redirect(url_for('routes.categories'))
    all_cats = Category.query.order_by(Category.name).all()
    usage = {cat.name: Asset.query.filter_by(category=cat.name).count() for cat in all_cats}
    billing_cycles = BillingCycle.query.order_by(BillingCycle.name).all()
    cycle_usage = {
        cycle.name: Asset.query.filter_by(billing_cycle=cycle.name).count()
        for cycle in billing_cycles
    }
    return render_template(
        'categories.html',
        categories=all_cats,
        usage=usage,
        billing_cycles=billing_cycles,
        cycle_usage=cycle_usage,
    )

@bp.route('/categories/<int:category_id>/update', methods=['POST'])
@login_required
def update_category(category_id):
    if not current_user.can_edit:
        return "Unauthorized", 403
    new_name = request.form.get('name', '').strip()
    category = Category.query.get(category_id)
    if not category:
        flash("Category not found.")
        return redirect(url_for('routes.categories'))
    if not new_name:
        flash("Category name cannot be empty.")
        return redirect(url_for('routes.categories'))
    if Category.query.filter(Category.name == new_name, Category.id != category_id).first():
        flash("Another category already uses that name.")
        return redirect(url_for('routes.categories'))
    old_name = category.name
    category.name = new_name
    assets = Asset.query.filter_by(category=old_name).all()
    for asset in assets:
        asset.category = new_name
    db.session.commit()
    flash(f"Category {old_name} renamed to {new_name}.")
    return redirect(url_for('routes.categories'))

@bp.route('/categories/<int:category_id>/delete', methods=['POST'])
@login_required
def delete_category(category_id):
    if not current_user.can_edit:
        return "Unauthorized", 403
    category = Category.query.get(category_id)
    if not category:
        flash("Category not found.")
        return redirect(url_for('routes.categories'))
    usage_count = Asset.query.filter_by(category=category.name).count()
    if usage_count:
        flash(f"Cannot delete category in use by {usage_count} asset(s).")
        return redirect(url_for('routes.categories'))
    db.session.delete(category)
    db.session.commit()
    flash(f"Category {category.name} deleted.")
    return redirect(url_for('routes.categories'))

@bp.route('/billing-cycles', methods=['POST'])
@login_required
def add_billing_cycle():
    if not current_user.can_edit:
        return "Unauthorized", 403
    name = request.form.get('name', '').strip()
    if not name:
        flash("Billing cycle name is required.")
    elif BillingCycle.query.filter_by(name=name).first():
        flash("Billing cycle already exists.")
    else:
        db.session.add(BillingCycle(name=name))
        db.session.commit()
        flash(f"Billing cycle {name} added.")
    return redirect(url_for('routes.categories'))

@bp.route('/billing-cycles/<int:cycle_id>/update', methods=['POST'])
@login_required
def update_billing_cycle(cycle_id):
    if not current_user.can_edit:
        return "Unauthorized", 403
    cycle = BillingCycle.query.get(cycle_id)
    if not cycle:
        flash("Billing cycle not found.")
        return redirect(url_for('routes.categories'))
    new_name = request.form.get('name', '').strip()
    if not new_name:
        flash("Billing cycle name cannot be empty.")
        return redirect(url_for('routes.categories'))
    if BillingCycle.query.filter(BillingCycle.name == new_name, BillingCycle.id != cycle_id).first():
        flash("Another billing cycle already uses that name.")
        return redirect(url_for('routes.categories'))
    old = cycle.name
    cycle.name = new_name
    assets = Asset.query.filter_by(billing_cycle=old).all()
    for asset in assets:
        asset.billing_cycle = new_name
    db.session.commit()
    flash(f"Billing cycle {old} renamed to {new_name}.")
    return redirect(url_for('routes.categories'))

@bp.route('/billing-cycles/<int:cycle_id>/delete', methods=['POST'])
@login_required
def delete_billing_cycle(cycle_id):
    if not current_user.can_edit:
        return "Unauthorized", 403
    cycle = BillingCycle.query.get(cycle_id)
    if not cycle:
        flash("Billing cycle not found.")
        return redirect(url_for('routes.categories'))
    usage_count = Asset.query.filter_by(billing_cycle=cycle.name).count()
    if usage_count:
        flash(f"Cannot delete billing cycle in use by {usage_count} asset(s).")
        return redirect(url_for('routes.categories'))
    db.session.delete(cycle)
    db.session.commit()
    flash(f"Billing cycle {cycle.name} deleted.")
    return redirect(url_for('routes.categories'))

@bp.route('/settings')
@login_required
def settings():
    if not current_user.can_edit:
        flash("Only editors can access user settings.")
        return redirect(url_for('routes.assets_page'))
    users = User.query.order_by(User.username).all()
    config = Config.query.first() or Config()
    db_type = (os.getenv('DB_TYPE') or 'sqlite').strip().lower()
    env_admin = os.getenv('ADMIN_USERNAME')
    if env_admin:
        try:
            env_admin = normalize_email(env_admin, required=False)
        except ValueError:
            env_admin = env_admin.strip().lower()
    return render_template(
        'settings.html',
        users=users,
        config=config,
        primary_admin_username=env_admin,
        protected_admin_ids=list(PROTECTED_ADMIN_IDS),
        db_type=db_type,
    )

@bp.route('/add_user', methods=['POST'])
@login_required
def add_user():
    if not current_user.can_edit:
        return "Unauthorized", 403

    try:
        email = normalize_email(request.form.get('email'))
    except ValueError as exc:
        flash(str(exc))
        return redirect(url_for('routes.settings'))

    password = request.form.get('password', '')
    can_edit = bool(request.form.get('can_edit'))

    if len(password) < 12:
        flash("Passwords must be at least 12 characters.")
        return redirect(url_for('routes.settings'))

    if User.query.filter_by(username=email).first():
        flash("That email already exists.")
        return redirect(url_for('routes.settings'))

    new_user = User(
        username=email,
        password=generate_password_hash(password),
        can_edit=can_edit
    )
    db.session.add(new_user)
    db.session.commit()
    flash(f"User {email} created.")
    return redirect(url_for('routes.settings'))

@bp.route('/update_user', methods=['POST'])
@login_required
def update_user():
    if not current_user.can_edit:
        return "Unauthorized", 403

    user_id = request.form.get('user_id')
    user = User.query.get(user_id)
    if not user:
        flash("User not found.")
        return redirect(url_for('routes.settings'))

    new_password = request.form.get('password', '')
    role = request.form.get('role', 'viewer')
    mfa_token = request.form.get('mfa_token', '').strip()

    try:
        new_email = normalize_email(request.form.get('email'))
    except ValueError as exc:
        flash(str(exc))
        return redirect(url_for('routes.settings'))

    if new_email != user.username:
        if User.query.filter(User.username == new_email, User.id != user.id).first():
            flash("That email already exists.")
            return redirect(url_for('routes.settings'))
        if is_protected_admin(user):
            flash("Primary admin email is managed via environment variables.")
            return redirect(url_for('routes.settings'))
        user.username = new_email

    require_mfa = bool(new_password)
    if new_password:
        if not user.mfa_enabled:
            flash("Enable MFA before changing passwords.")
            return redirect(url_for('routes.settings'))
        if not verify_totp(user.mfa_secret, mfa_token):
            flash("MFA code invalid. Password unchanged.")
            return redirect(url_for('routes.settings'))
        if len(new_password) < 12:
            flash("Passwords must be at least 12 characters.")
            return redirect(url_for('routes.settings'))
        user.password = generate_password_hash(new_password)

    if is_protected_admin(user):
        user.can_edit = True
    else:
        user.can_edit = role == 'admin'

    db.session.commit()
    flash(f"{user.username} updated.")
    return redirect(url_for('routes.settings'))

@bp.route('/delete_user', methods=['POST'])
@login_required
def delete_user():
    if not current_user.can_edit:
        return "Unauthorized", 403

    user_id = request.form.get('user_id')
    user = User.query.get(user_id)
    if not user:
        flash("User not found.")
        return redirect(url_for('routes.settings'))

    if is_protected_admin(user):
        flash("Primary admin cannot be removed.")
        return redirect(url_for('routes.settings'))

    if user.id == current_user.id:
        flash("You cannot delete the account you are currently logged in with.")
        return redirect(url_for('routes.settings'))

    db.session.delete(user)
    db.session.commit()
    flash(f"{user.username} deleted.")
    return redirect(url_for('routes.settings'))

@bp.route('/notifications/test/telegram', methods=['POST'])
@login_required
def test_telegram():
    if not current_user.can_edit:
        return "Unauthorized", 403

    config = Config.query.first()
    if not config or not config.tg_token:
        flash("Save Telegram Bot settings before testing.")
        return redirect(url_for('routes.settings') + '#notifications')

    chat_id = request.form.get('test_tg_chat_id') or config.tg_chat_id
    if not chat_id:
        flash("Provide a Telegram chat ID to send the test notification.")
        return redirect(url_for('routes.settings') + '#notifications')

    try:
        send_telegram(config.tg_token, chat_id, "DLI IT Asset Manager: Telegram notification test succeeded.")
        flash("Telegram test notification sent.")
    except Exception as exc:
        current_app.logger.exception("Telegram test failed")
        flash(f"Telegram test failed: {exc}")
    return redirect(url_for('routes.settings') + '#notifications')

@bp.route('/notifications/test/email', methods=['POST'])
@login_required
def test_email():
    if not current_user.can_edit:
        return "Unauthorized", 403

    config = Config.query.first()
    if not config:
        flash("Save notification settings before testing email.")
        return redirect(url_for('routes.settings') + '#notifications')

    recipients_raw = request.form.get('test_email')
    recipients = [addr.strip() for addr in (recipients_raw or '').split(',') if addr.strip()]
    if not recipients and config.global_emails:
        recipients = [addr.strip() for addr in config.global_emails.split(',') if addr.strip()]
    if not recipients:
        flash("Enter at least one recipient email or set global admin emails first.")
        return redirect(url_for('routes.settings') + '#notifications')

    try:
        send_email_message(
            config,
            recipients,
            "DLI IT Asset Manager Email Test",
            "Hello from DLI IT Asset Manager! This is a test email from the notification settings."
        )
        flash("Email test notification sent.")
    except Exception as exc:
        current_app.logger.exception("Email test failed")
        flash(f"Email test failed: {exc}")
    return redirect(url_for('routes.settings') + '#notifications')

@bp.route('/account/security', methods=['GET', 'POST'])
@login_required
def account_security():
    user = current_user
    qr_uri = otpauth_uri(user.mfa_secret, user.username) if user.mfa_secret else None
    qr_inline = qr_data_uri(qr_uri) if qr_uri else None
    qr_url = qr_inline or (f"https://chart.googleapis.com/chart?chs=220x220&cht=qr&chl={urllib.parse.quote(qr_uri)}" if qr_uri else None)

    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'generate':
            user.mfa_secret = generate_mfa_secret()
            user.mfa_enabled = False
            db.session.commit()
            flash("Secret generated. Scan the code and verify to enable MFA.")
            return redirect(url_for('routes.account_security'))
        elif action == 'enable':
            token = request.form.get('token')
            if verify_totp(user.mfa_secret, token):
                user.mfa_enabled = True
                db.session.commit()
                flash("Multi-factor authentication enabled.")
            else:
                flash("Invalid authentication code.")
            return redirect(url_for('routes.account_security'))
        elif action == 'disable':
            token = request.form.get('token')
            if verify_totp(user.mfa_secret, token):
                user.mfa_enabled = False
                db.session.commit()
                flash("MFA disabled for your account.")
            else:
                flash("Invalid code; unable to disable MFA.")
            return redirect(url_for('routes.account_security'))

    return render_template('account_security.html', qr_uri=qr_uri, qr_url=qr_url)
