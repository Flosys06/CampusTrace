import re
from functools import wraps
from flask import Blueprint, render_template, redirect, url_for, flash, request, session
from werkzeug.security import generate_password_hash, check_password_hash
from utils.database import query_db, execute_db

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

@auth_bp.route('/register', methods=['GET', 'POST'])
def register():
    """Handle new user registration and save user details in SQLite."""
    if session.get('user_id'):
        return redirect(url_for('index'))

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        confirm_password = request.form.get('confirm_password', '')

        # Input validation
        if not name or not email or not password or not confirm_password:
            flash('All fields are required. Please fill in the entire form.', 'danger')
            return render_template('register.html', name=name, email=email)

        # Basic email format check
        email_regex = r'^[\w\.-]+@[\w\.-]+\.\w+$'
        if not re.match(email_regex, email):
            flash('Please enter a valid college email address.', 'danger')
            return render_template('register.html', name=name, email=email)

        # Password matching & length check
        if len(password) < 6:
            flash('Password must be at least 6 characters long.', 'danger')
            return render_template('register.html', name=name, email=email)

        if password != confirm_password:
            flash('Passwords do not match. Please verify and try again.', 'danger')
            return render_template('register.html', name=name, email=email)

        # Check for existing email in SQLite database
        existing_user = query_db(
            "SELECT user_id FROM users WHERE LOWER(email) = LOWER(?)",
            (email,),
            one=True
        )

        if existing_user:
            flash('An account with this email already exists. Please sign in.', 'warning')
            return render_template('register.html', name=name, email=email)

        # Hash password and insert into users table
        password_hash = generate_password_hash(password)
        try:
            user_id = execute_db(
                """
                INSERT INTO users (name, email, password_hash, role)
                VALUES (?, ?, ?, 'student')
                """,
                (name, email, password_hash)
            )
            flash('Registration successful! You can now sign in with your credentials.', 'success')
            return redirect(url_for('auth.login'))
        except Exception as e:
            flash(f'An error occurred during registration. Please try again.', 'danger')
            return render_template('register.html', name=name, email=email)

    return render_template('register.html')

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

        if next_url and next_url.startswith('/'):
            return redirect(next_url)

        return redirect(url_for('index'))

    return render_template('login.html')

@auth_bp.route('/logout')
def logout():
    """Clear session and log user out."""
    session.clear()
    flash('You have been logged out successfully.', 'info')
    return redirect(url_for('index'))
