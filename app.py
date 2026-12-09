import os
from datetime import date
from dotenv import load_dotenv
from flask import Flask, render_template, session, redirect, url_for

load_dotenv(override=True)

from utils.database import init_db, close_db, query_db
from utils.constants import CATEGORIES, DEPARTMENTS, ID_PROOF_TYPES, ITEM_CONDITIONS, STAFF_ROLES
from routes.auth import auth_bp
from routes.items import items_bp
from routes.claims import claims_bp
from routes.admin import admin_bp

def create_app():
    app = Flask(__name__)
    app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'campustrace-dev-secret-key-2026')
    
    # Configure upload folder
    upload_folder = os.path.join(app.root_path, 'static', 'uploads')
    images_folder = os.path.join(app.root_path, 'static', 'images')
    os.makedirs(upload_folder, exist_ok=True)
    os.makedirs(images_folder, exist_ok=True)
    
    app.config['UPLOAD_FOLDER'] = upload_folder
    app.config['MAX_CONTENT_LENGTH'] = 5 * 1024 * 1024  # 5 MB max upload

    # Teardown database connection
    app.teardown_appcontext(close_db)

    # Initialize database tables & seed initial admin
    with app.app_context():
        init_db(app)

    # Register blueprints
    app.register_blueprint(auth_bp)
    app.register_blueprint(items_bp)
    app.register_blueprint(claims_bp)
    app.register_blueprint(admin_bp)

    @app.context_processor
    def inject_globals():
        return {
            'CATEGORIES': CATEGORIES,
            'DEPARTMENTS': DEPARTMENTS,
            'ID_PROOF_TYPES': ID_PROOF_TYPES,
            'ITEM_CONDITIONS': ITEM_CONDITIONS,
            'is_staff': session.get('role') in STAFF_ROLES,
            'today': date.today().isoformat(),
        }

    @app.route('/')
    def index():
        recent_found = query_db("""
            SELECT * FROM items 
            WHERE item_type = 'Found' AND verification_status = 'Approved' AND item_status = 'Active'
            ORDER BY created_at DESC LIMIT 4
        """)
        verified_stat = query_db("SELECT COUNT(*) as count FROM items WHERE verification_status = 'Approved'", one=True)
        returned_stat = query_db("SELECT COUNT(*) as count FROM items WHERE item_status = 'Returned'", one=True)
        stats = {
            'verified_count': verified_stat['count'] if verified_stat else 0,
            'returned_count': returned_stat['count'] if returned_stat else 0
        }
        return render_template('index.html', recent_items=recent_found, stats=stats)

    return app

app = create_app()

if __name__ == '__main__':
    app.run(debug=True, host='127.0.0.1', port=5004)
