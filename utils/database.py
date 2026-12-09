import sqlite3
import os
import secrets
import string
from flask import g, current_app
from werkzeug.security import generate_password_hash

DATABASE_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'database.db')


def _new_item_code():
    alphabet = string.ascii_uppercase + string.digits
    while True:
        code = ''.join(secrets.choice(alphabet) for _ in range(6))
        if any(c.isalpha() for c in code) and any(c.isdigit() for c in code):
            return code


def insert_item(sql, args):
    """Insert a report with a random identifier, retrying unique-code collisions."""
    while True:
        try:
            return execute_db(sql, tuple(args) + (_new_item_code(),))
        except sqlite3.IntegrityError as exc:
            if 'items.item_code' not in str(exc):
                raise

def get_db():
    """Get database connection for current request context, or create a new one."""
    try:
        # If running inside a Flask request context, use g
        if 'db' not in g:
            g.db = sqlite3.connect(DATABASE_PATH)
            g.db.row_factory = sqlite3.Row
            g.db.execute("PRAGMA foreign_keys = ON;")
        return g.db
    except RuntimeError:
        # Outside Flask application/request context
        conn = sqlite3.connect(DATABASE_PATH)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

def close_db(e=None):
    """Close the database connection on request teardown."""
    db = g.pop('db', None)
    if db is not None:
        db.close()

def query_db(query, args=(), one=False):
    """Convenience helper to run a SELECT query with parameterized inputs."""
    db = get_db()
    cur = db.execute(query, args)
    rv = cur.fetchall()
    cur.close()
    return (rv[0] if rv else None) if one else rv

def execute_db(query, args=(), commit=True):
    """Convenience helper to run an INSERT/UPDATE/DELETE query with parameterized inputs."""
    db = get_db()
    cur = db.execute(query, args)
    if commit:
        db.commit()
    last_id = cur.lastrowid
    cur.close()
    return last_id

def log_event(item_id, actor_id, action, details=None, commit=True):
    """Append an entry to an item's audit trail."""
    execute_db(
        "INSERT INTO item_events (item_id, actor_id, action, details) VALUES (?, ?, ?, ?)",
        (item_id, actor_id, action, details),
        commit=commit,
    )


def _add_missing_columns(cursor, table, columns):
    """ALTER TABLE ... ADD COLUMN for every column the table does not have yet."""
    cursor.execute(f"PRAGMA table_info({table})")
    existing = {row[1] for row in cursor.fetchall()}
    for name, ddl in columns.items():
        if name not in existing:
            cursor.execute(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


def init_db(app=None):
    """Initialize SQLite database tables and seed default admin account."""
    conn = sqlite3.connect(DATABASE_PATH)
    conn.execute("PRAGMA foreign_keys = ON;")
    cursor = conn.cursor()

    # 1. Users Table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            phone TEXT,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'student',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_login TIMESTAMP
        );
    """)

    # Add newer user columns to existing databases if missing
    _add_missing_columns(cursor, 'users', {
        'phone': 'TEXT',
        'student_id': 'TEXT',          # college roll / registration number (students)
        'department': 'TEXT',
        'designation': 'TEXT',         # e.g. Assistant Professor, Lab Incharge (faculty)
        'office_location': 'TEXT',     # where finders can drop items off (faculty)
        'is_active': 'INTEGER NOT NULL DEFAULT 1',
    })

    # 2. Items Table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS items (
            item_id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            description TEXT NOT NULL,
            category TEXT NOT NULL,
            location TEXT NOT NULL,
            incident_date TEXT NOT NULL,
            image_filename TEXT,
            item_type TEXT NOT NULL CHECK(item_type IN ('Lost', 'Found')),
            verification_status TEXT NOT NULL DEFAULT 'Pending' CHECK(verification_status IN ('Pending', 'Approved', 'Rejected')),
            item_status TEXT NOT NULL DEFAULT 'Active' CHECK(item_status IN ('Active', 'Claimed', 'Returned')),
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
        );
    """)

    _add_missing_columns(cursor, 'items', {
        'item_code': 'TEXT',
        # Found-item custody chain: finder (items.user_id) -> faculty custodian -> owner
        'custodian_id': 'INTEGER REFERENCES users(user_id) ON DELETE SET NULL',
        'custody_status': 'TEXT',      # Awaiting Handover / In Custody / Returned / Handover Rejected
        'handover_notes': 'TEXT',      # finder's notes for the faculty
        'storage_location': 'TEXT',    # where the faculty is keeping the item
        'received_at': 'TIMESTAMP',
    })
    cursor.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_items_item_code ON items(item_code)')
    missing_codes = cursor.execute("SELECT item_id FROM items WHERE item_code IS NULL OR item_code = ''").fetchall()
    for (item_id,) in missing_codes:
        while True:
            try:
                cursor.execute('UPDATE items SET item_code = ? WHERE item_id = ?', (_new_item_code(), item_id))
                break
            except sqlite3.IntegrityError:
                continue

    # 3. Claims Table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS claims (
            claim_id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            claim_description TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Pending' CHECK(status IN ('Pending', 'Approved', 'Rejected', 'Returned')),
            admin_remarks TEXT,
            reviewed_by INTEGER,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (item_id) REFERENCES items(item_id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
            FOREIGN KEY (reviewed_by) REFERENCES users(user_id) ON DELETE SET NULL
        );
    """)

    _add_missing_columns(cursor, 'claims', {
        'lost_location': 'TEXT',
        'lost_date': 'TEXT',
        'pickup_instructions': 'TEXT',
    })

    # Staff-filed claims for verified lost reports, including claimant snapshots.
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS lost_item_claims (
            claim_id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id INTEGER NOT NULL REFERENCES items(item_id) ON DELETE CASCADE,
            filed_by INTEGER NOT NULL REFERENCES users(user_id),
            name TEXT NOT NULL,
            usn TEXT NOT NULL,
            department TEXT NOT NULL,
            photo_filename TEXT NOT NULL,
            filed_at TEXT NOT NULL
        )
    """)
    _add_missing_columns(cursor, 'lost_item_claims', {
        'phone': 'TEXT',
        'email': 'TEXT',
    })
    # Apply the same board transition to claims filed before this workflow existed.
    cursor.execute("""
        UPDATE items SET item_type = 'Found', custody_status = 'In Custody',
            custodian_id = (SELECT filed_by FROM lost_item_claims c
                            WHERE c.item_id = items.item_id ORDER BY claim_id DESC LIMIT 1)
        WHERE item_type = 'Lost'
          AND EXISTS (SELECT 1 FROM lost_item_claims c WHERE c.item_id = items.item_id)
    """)

    # 4. Verification Table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS verification (
            verification_id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id INTEGER NOT NULL,
            admin_id INTEGER NOT NULL,
            verification_status TEXT NOT NULL,
            remarks TEXT,
            verified_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (item_id) REFERENCES items(item_id) ON DELETE CASCADE,
            FOREIGN KEY (admin_id) REFERENCES users(user_id) ON DELETE CASCADE
        );
    """)

    # 5. Login Logs Table (Tracks user sign-ins in SQLite)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS login_logs (
            log_id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            email TEXT NOT NULL,
            ip_address TEXT,
            user_agent TEXT,
            login_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
        );
    """)

    # 6. Returns Table (official record of an item handed back to its owner)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS returns (
            return_id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id INTEGER NOT NULL,
            claim_id INTEGER NOT NULL UNIQUE,
            owner_id INTEGER NOT NULL,
            finder_id INTEGER,
            faculty_id INTEGER NOT NULL,
            verified_student_id TEXT NOT NULL,
            id_proof_type TEXT NOT NULL,
            item_condition TEXT,
            remarks TEXT,
            returned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            owner_confirmed_at TIMESTAMP,
            owner_feedback TEXT,
            owner_disputed INTEGER NOT NULL DEFAULT 0,
            FOREIGN KEY (item_id) REFERENCES items(item_id) ON DELETE CASCADE,
            FOREIGN KEY (claim_id) REFERENCES claims(claim_id) ON DELETE CASCADE,
            FOREIGN KEY (owner_id) REFERENCES users(user_id) ON DELETE CASCADE,
            FOREIGN KEY (finder_id) REFERENCES users(user_id) ON DELETE SET NULL,
            FOREIGN KEY (faculty_id) REFERENCES users(user_id) ON DELETE CASCADE
        );
    """)

    # 7. Item Events Table (audit trail of every action on an item)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS item_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id INTEGER NOT NULL,
            actor_id INTEGER,
            action TEXT NOT NULL,
            details TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (item_id) REFERENCES items(item_id) ON DELETE CASCADE,
            FOREIGN KEY (actor_id) REFERENCES users(user_id) ON DELETE SET NULL
        );
    """)

    # 8. Pending Registrations Table (temporary storage until email OTP is verified)
    cursor.execute("PRAGMA table_info(pending_registrations)")
    pending_cols = {row[1] for row in cursor.fetchall()}
    if 'phone_otp_hash' in pending_cols:
        cursor.execute("DROP TABLE pending_registrations")

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS pending_registrations (
            pending_id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL,
            phone TEXT NOT NULL,
            student_id TEXT NOT NULL,
            department TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            email_otp_hash TEXT NOT NULL,
            email_verified INTEGER NOT NULL DEFAULT 0,
            email_attempts INTEGER NOT NULL DEFAULT 0,
            expires_at REAL NOT NULL,
            last_email_sent_at REAL NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """)

    conn.commit()

    # Seed Default Administrator if no admin exists
    cursor.execute("SELECT user_id FROM users WHERE role = 'admin' LIMIT 1")
    admin_exists = cursor.fetchone()
    if not admin_exists:
        default_admin_email = "admin@college.edu"
        default_admin_pass = "Admin123!"
        hashed = generate_password_hash(default_admin_pass)
        cursor.execute("""
            INSERT OR IGNORE INTO users (name, email, password_hash, role)
            VALUES (?, ?, ?, ?)
        """, ("Campus Administrator", default_admin_email, hashed, "admin"))
        conn.commit()
        print(f"[CampusTrace] Default admin created: {default_admin_email} (Password: {default_admin_pass})")

    # Seed a demo faculty account if none exists, so the handover flow can be tried out
    cursor.execute("SELECT user_id FROM users WHERE role = 'faculty' LIMIT 1")
    if not cursor.fetchone():
        default_faculty_email = "faculty@college.edu"
        default_faculty_pass = "Faculty123!"
        cursor.execute("""
            INSERT OR IGNORE INTO users (name, email, password_hash, role, department, designation, office_location)
            VALUES (?, ?, ?, 'faculty', ?, ?, ?)
        """, ("Demo Faculty", default_faculty_email, generate_password_hash(default_faculty_pass),
              "Computer Science", "Assistant Professor", "CS Block, Staff Room 2"))
        conn.commit()
        print(f"[CampusTrace] Default faculty created: {default_faculty_email} (Password: {default_faculty_pass})")

    cursor.close()
    conn.close()
    print("[CampusTrace] Database initialized successfully.")
