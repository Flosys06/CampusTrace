import secrets
import time
from functools import wraps
from flask import Blueprint, render_template, redirect, url_for, flash, request, session, jsonify
from werkzeug.security import generate_password_hash, check_password_hash
from utils.database import query_db, execute_db
from utils.notifications import DeliveryConfigError, DeliveryError, send_email_otp
from utils.validation import validate_email, validate_phone, validate_student_id
from utils.constants import DEPARTMENTS, STAFF_ROLES

auth_bp = Blueprint('auth', __name__, url_prefix='/auth')

OTP_EXPIRY_SECONDS = 300
MAX_OTP_ATTEMPTS = 5
RESEND_COOLDOWN_SECONDS = 60


def _generate_otp() -> str:
    """Return a cryptographically secure 6-digit numeric OTP."""
    return f"{secrets.randbelow(1_000_000):06d}"


def _purge_expired_pending(now: float | None = None) -> None:
    """Remove expired temporary registrations from the database."""
    cutoff = time.time() if now is None else now
    execute_db("DELETE FROM pending_registrations WHERE expires_at < ?", (cutoff,))


def _get_active_pending():
    """Return (pending_row, expired_flag) for the current session's pending registration."""
    pending_id = session.get('pending_registration_id')
    if not pending_id:
        return None, False

    row = query_db(
        "SELECT * FROM pending_registrations WHERE pending_id = ?",
        (pending_id,),
        one=True,
    )
    if not row:
        session.pop('pending_registration_id', None)
        return None, False

    if time.time() > row['expires_at']:
        execute_db("DELETE FROM pending_registrations WHERE pending_id = ?", (pending_id,))
        session.pop('pending_registration_id', None)
        return None, True

    return row, False

def login_required(view):
    """Decorator to require login for protected routes."""
    @wraps(view)
    def wrapped_view(**kwargs):
        if not session.get('user_id'):
            flash('Please sign in to access this page.', 'warning')
            return redirect(url_for('auth.login', next=request.url))
        return view(**kwargs)
    return wrapped_view

def admin_required(view):
    """Decorator to require admin privileges."""
    @wraps(view)
    def wrapped_view(**kwargs):
        if not session.get('user_id'):
            flash('Please sign in with administrator credentials.', 'warning')
            return redirect(url_for('auth.login', next=request.url))
        if session.get('role') != 'admin':
            flash('Access denied. Administrator privileges required.', 'danger')
            return redirect(url_for('index'))
        return view(**kwargs)
    return wrapped_view

def staff_required(view):
    """Decorator for pages usable by faculty custodians and administrators."""
    @wraps(view)
    def wrapped_view(**kwargs):
        if not session.get('user_id'):
            flash('Please sign in with a faculty or administrator account.', 'warning')
            return redirect(url_for('auth.login', next=request.url))
        if session.get('role') not in STAFF_ROLES:
            flash('Access denied. Faculty or administrator privileges required.', 'danger')
            return redirect(url_for('index'))
        return view(**kwargs)
    return wrapped_view

@auth_bp.route('/register', methods=['GET', 'POST'])
def register():
    """Validate registration details, store pending record, and send email/SMS OTPs."""
    if session.get('user_id'):
        return redirect(url_for('index'))

    if request.method == 'GET' and request.args.get('reset') == '1':
        pending_id = session.pop('pending_registration_id', None)
        if pending_id:
            execute_db("DELETE FROM pending_registrations WHERE pending_id = ?", (pending_id,))
        return redirect(url_for('auth.register'))

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        email = request.form.get('email', '').strip().lower()
        phone = request.form.get('phone', '').strip()
        student_id = request.form.get('student_id', '').strip()
        department = request.form.get('department', '').strip()
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password', '')
        form = dict(name=name, email=email, phone=phone, student_id=student_id, department=department)

        # Input validation
        if not all([name, email, phone, student_id, department, password, confirm_password]):
            flash('All fields are required. Please fill in the entire form.', 'danger')
            return render_template('register.html', **form)

        if department not in DEPARTMENTS:
            flash('Please select a valid department.', 'danger')
            return render_template('register.html', **form)

        sid_valid, sid_result = validate_student_id(student_id)
        if not sid_valid:
            flash(sid_result, 'danger')
            return render_template('register.html', **form)
        student_id = form['student_id'] = sid_result

        email_valid, email_result = validate_email(email)
        if not email_valid:
            flash(email_result, 'danger')
            return render_template('register.html', **form)
        email = email_result

        phone_valid, phone_result = validate_phone(phone)
        if not phone_valid:
            flash(phone_result, 'danger')
            return render_template('register.html', **form)
        normalized_phone = phone_result

        # Password matching & length check
        if len(password) < 6:
            flash('Password must be at least 6 characters long.', 'danger')
            return render_template('register.html', **form)

        if password != confirm_password:
            flash('Passwords do not match. Please verify and try again.', 'danger')
            return render_template('register.html', **form)

        # Check for existing account without revealing whether email or phone is taken
        existing_user = query_db(
            "SELECT user_id FROM users WHERE LOWER(email) = LOWER(?) OR phone = ?",
            (email, normalized_phone),
            one=True,
        )
        if existing_user:
            flash('Unable to register with the provided details. If you already have an account, please sign in.', 'warning')
            return render_template('register.html', **form)

        existing_sid = query_db(
            "SELECT user_id FROM users WHERE UPPER(student_id) = UPPER(?)",
            (student_id,),
            one=True,
        )
        if existing_sid:
            flash('An account with this roll / registration number already exists.', 'warning')
            return render_template('register.html', **form)

        email_otp = _generate_otp()

        try:
            send_email_otp(email, email_otp)
        except (DeliveryConfigError, DeliveryError) as exc:
            flash(str(exc), 'danger')
            return render_template('register.html', **form)

        now = time.time()
        _purge_expired_pending(now)
        execute_db(
            "DELETE FROM pending_registrations WHERE LOWER(email) = LOWER(?) OR phone = ?",
            (email, normalized_phone),
        )

        password_hash = generate_password_hash(password)
        email_otp_hash = generate_password_hash(email_otp)

        pending_id = execute_db(
            """
            INSERT INTO pending_registrations (
                name, email, phone, student_id, department, password_hash,
                email_otp_hash, email_verified, email_attempts,
                expires_at, last_email_sent_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?)
            """,
            (
                name,
                email,
                normalized_phone,
                student_id,
                department,
                password_hash,
                email_otp_hash,
                now + OTP_EXPIRY_SECONDS,
                now,
            ),
        )
        session['pending_registration_id'] = pending_id
        flash('A verification code has been sent to your email address.', 'info')
        return redirect(url_for('auth.register_verify'))

    return render_template('register.html')


@auth_bp.route('/register/verify', methods=['GET', 'POST'])
def register_verify():
    """Verify email OTP before creating the user account."""
    if session.get('user_id'):
        return redirect(url_for('index'))

    pending, expired = _get_active_pending()
    if expired:
        flash('Your verification code has expired. Please register again to request a new code.', 'danger')
        return redirect(url_for('auth.register'))
    if not pending:
        flash('No pending registration found. Please fill in the registration form.', 'warning')
        return redirect(url_for('auth.register'))

    if request.method == 'POST':
        email_otp = request.form.get('email_otp', '').strip()
        email_verified = bool(pending['email_verified'])
        email_attempts = pending['email_attempts']
        error = None

        if not email_verified:
            if email_attempts >= MAX_OTP_ATTEMPTS:
                error = 'Too many incorrect email code attempts. Please resend a new verification code.'
            elif not email_otp:
                error = 'Please enter the 6-digit email verification code.'
            elif len(email_otp) == 6 and email_otp.isdigit() and check_password_hash(pending['email_otp_hash'], email_otp):
                email_verified = True
            else:
                email_attempts += 1
                if email_attempts >= MAX_OTP_ATTEMPTS:
                    error = 'Incorrect email code. Maximum attempts reached; please resend a new verification code.'
                else:
                    error = f'Incorrect email verification code. {MAX_OTP_ATTEMPTS - email_attempts} attempt(s) remaining.'

        execute_db(
            """
            UPDATE pending_registrations
            SET email_verified = ?, email_attempts = ?
            WHERE pending_id = ?
            """,
            (int(email_verified), email_attempts, pending['pending_id']),
        )

        if email_verified:
            existing = query_db(
                "SELECT user_id FROM users WHERE LOWER(email) = LOWER(?) OR phone = ? OR UPPER(student_id) = UPPER(?)",
                (pending['email'], pending['phone'], pending['student_id']),
                one=True,
            )
            execute_db("DELETE FROM pending_registrations WHERE pending_id = ?", (pending['pending_id'],))
            session.pop('pending_registration_id', None)

            if existing:
                flash('Unable to complete registration with the provided details. Please sign in or try again.', 'warning')
                return redirect(url_for('auth.register'))

            execute_db(
                """
                INSERT INTO users (name, email, phone, student_id, department, password_hash, role)
                VALUES (?, ?, ?, ?, ?, ?, 'student')
                """,
                (
                    pending['name'],
                    pending['email'],
                    pending['phone'],
                    pending['student_id'],
                    pending['department'],
                    pending['password_hash'],
                ),
            )
            flash('Registration successful! You can now sign in with your credentials.', 'success')
            return redirect(url_for('auth.login'))

        if error:
            flash(error, 'danger')

        pending = query_db(
            "SELECT * FROM pending_registrations WHERE pending_id = ?",
            (pending['pending_id'],),
            one=True,
        )

    return render_template('register.html', verify_mode=True, pending=pending)


@auth_bp.route('/register/resend', methods=['POST'])
def register_resend():
    """Resend email OTP with cooldown enforcement."""
    if session.get('user_id'):
        return redirect(url_for('index'))

    pending, expired = _get_active_pending()
    if expired:
        flash('Your verification code has expired. Please register again to request a new code.', 'danger')
        return redirect(url_for('auth.register'))
    if not pending:
        flash('No pending registration found. Please fill in the registration form.', 'warning')
        return redirect(url_for('auth.register'))

    if pending['email_verified']:
        flash('Email is already verified.', 'info')
        return redirect(url_for('auth.register_verify'))

    now = time.time()
    if now - pending['last_email_sent_at'] < RESEND_COOLDOWN_SECONDS:
        wait_sec = int(RESEND_COOLDOWN_SECONDS - (now - pending['last_email_sent_at'])) + 1
        flash(f'Please wait {wait_sec} seconds before requesting a new verification code.', 'warning')
        return redirect(url_for('auth.register_verify'))

    new_email_otp = _generate_otp()
    try:
        send_email_otp(pending['email'], new_email_otp)
    except (DeliveryConfigError, DeliveryError) as exc:
        flash(str(exc), 'danger')
        return redirect(url_for('auth.register_verify'))

    execute_db(
        """
        UPDATE pending_registrations
        SET email_otp_hash = ?, email_attempts = 0, last_email_sent_at = ?, expires_at = ?
        WHERE pending_id = ?
        """,
        (
            generate_password_hash(new_email_otp),
            now,
            now + OTP_EXPIRY_SECONDS,
            pending['pending_id'],
        ),
    )

    flash('A new verification code has been sent to your email address.', 'info')
    return redirect(url_for('auth.register_verify'))


@auth_bp.route('/verify-contact', methods=['POST'])
def verify_contact():
    """Verify whether an email and/or phone number is valid and return JSON status."""
    data = request.get_json(silent=True) or {}
    response = {}

    if 'email' in data:
        is_valid, result = validate_email(data.get('email'))
        response['email'] = {
            'valid': is_valid,
            'message': 'Valid email address.' if is_valid else result,
        }

    if 'phone' in data:
        is_valid, result = validate_phone(data.get('phone'))
        response['phone'] = {
            'valid': is_valid,
            'message': 'Valid phone number.' if is_valid else result,
        }

    return jsonify(response)

@auth_bp.route('/login', methods=['GET', 'POST'])
def login():
    """Authenticate user credentials and persist login record in SQLite database."""
    if session.get('user_id'):
        return redirect(url_for('admin.dashboard' if session.get('role') in STAFF_ROLES else 'index'))

    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        next_url = request.args.get('next')

        if not email or not password:
            flash('Please enter both your college email and password.', 'danger')
            return render_template('login.html', email=email)

        # Retrieve user from SQLite
        user = query_db(
            "SELECT * FROM users WHERE LOWER(email) = LOWER(?)",
            (email,),
            one=True
        )

        if not user or not check_password_hash(user['password_hash'], password):
            flash('Invalid email or password. Please check your credentials.', 'danger')
            return render_template('login.html', email=email)

        if 'is_active' in user.keys() and not user['is_active']:
            flash('This account has been deactivated. Please contact the administrator.', 'danger')
            return render_template('login.html', email=email)

        # --- Persist Login in SQLite Database ---
        # 1. Update last_login timestamp on users table
        execute_db(
            "UPDATE users SET last_login = CURRENT_TIMESTAMP WHERE user_id = ?",
            (user['user_id'],)
        )

        # 2. Insert audit record in login_logs table
        user_agent_str = request.headers.get('User-Agent', 'Unknown')
        execute_db(
            """
            INSERT INTO login_logs (user_id, email, ip_address, user_agent)
            VALUES (?, ?, ?, ?)
            """,
            (user['user_id'], user['email'], request.remote_addr, user_agent_str)
        )

        # Establish user session
        session.clear()
        session['user_id'] = user['user_id']
        session['user_name'] = user['name']
        session['user_email'] = user['email']
        session['role'] = user['role']

        flash(f'Welcome back {user["name"]}!', 'success')

        if user['role'] in STAFF_ROLES:
            return redirect(url_for('admin.dashboard'))
        if next_url and next_url.startswith('/') and not next_url.startswith('//'):
            return redirect(next_url)
        return redirect(url_for('index'))

    return render_template('login.html')

@auth_bp.route('/logout')
def logout():
    """Clear session and log user out."""
    session.clear()
    flash('You have been logged out successfully.', 'info')
    return redirect(url_for('index'))
