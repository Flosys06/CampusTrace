from functools import wraps
from flask import Blueprint, render_template, redirect, url_for, flash, request, session, jsonify
from werkzeug.security import generate_password_hash, check_password_hash
from utils.database import query_db, execute_db
from utils.validation import validate_email, validate_phone, validate_student_id
from utils.constants import DEPARTMENTS, STAFF_ROLES

auth_bp = Blueprint('auth', __name__, url_prefix='/auth')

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
    """Handle new user registration and save user details in SQLite."""
    if session.get('user_id'):
        return redirect(url_for('index'))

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

        # Check for existing email in SQLite database
        existing_user = query_db(
            "SELECT user_id FROM users WHERE LOWER(email) = LOWER(?)",
            (email,),
            one=True
        )

        if existing_user:
            flash('An account with this email already exists. Please sign in.', 'warning')
            return render_template('register.html', **form)

        existing_sid = query_db(
            "SELECT user_id FROM users WHERE UPPER(student_id) = UPPER(?)",
            (student_id,),
            one=True
        )
        if existing_sid:
            flash('An account with this roll / registration number already exists.', 'warning')
            return render_template('register.html', **form)

        # Hash password and insert into users table
        password_hash = generate_password_hash(password)
        try:
            user_id = execute_db(
                """
                INSERT INTO users (name, email, phone, student_id, department, password_hash, role)
                VALUES (?, ?, ?, ?, ?, ?, 'student')
                """,
                (name, email, normalized_phone, student_id, department, password_hash)
            )
            flash('Registration successful! You can now sign in with your credentials.', 'success')
            return redirect(url_for('auth.login'))
        except Exception as e:
            flash('An error occurred during registration. Please try again.', 'danger')
            return render_template('register.html', **form)

    return render_template('register.html')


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
        return redirect(url_for('index'))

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

        if next_url and next_url.startswith('/') and not next_url.startswith('//'):
            return redirect(next_url)

        if user['role'] in STAFF_ROLES:
            return redirect(url_for('admin.dashboard'))
        return redirect(url_for('index'))

    return render_template('login.html')

@auth_bp.route('/logout')
def logout():
    """Clear session and log user out."""
    session.clear()
    flash('You have been logged out successfully.', 'info')
    return redirect(url_for('index'))
