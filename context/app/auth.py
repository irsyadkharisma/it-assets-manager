from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from flask_login import login_user, logout_user, login_required
from werkzeug.security import check_password_hash
from .models import User
from .helpers import normalize_email
from . import login_manager
from .mfa import verify_totp

bp = Blueprint('auth', __name__)

@login_manager.user_loader
def load_user(user_id):
    return User.query.get(int(user_id))

@bp.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        try:
            email = normalize_email(request.form.get('email'))
        except ValueError as exc:
            flash(str(exc))
            return render_template('login.html')
        password = request.form.get('password')
        user = User.query.filter_by(username=email).first()
        
        if user and check_password_hash(user.password, password):
            if user.mfa_enabled and user.mfa_secret:
                session['mfa_pending_user'] = user.id
                flash('Enter your authentication code to continue.')
                return redirect(url_for('auth.mfa_challenge'))
            login_user(user)
            return redirect(url_for('routes.assets_page'))
        
        flash('Invalid email or password')
    return render_template('login.html')

@bp.route('/mfa', methods=['GET', 'POST'])
def mfa_challenge():
    user_id = session.get('mfa_pending_user')
    if not user_id:
        return redirect(url_for('auth.login'))

    user = User.query.get(user_id)
    if not user:
        session.pop('mfa_pending_user', None)
        return redirect(url_for('auth.login'))

    if request.method == 'POST':
        token = request.form.get('token', '').strip()
        if verify_totp(user.mfa_secret, token):
            session.pop('mfa_pending_user', None)
            login_user(user)
            return redirect(url_for('routes.assets_page'))
        flash('Invalid or expired authentication code.')
    return render_template('mfa_challenge.html', username=user.username)

@bp.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('auth.login'))
