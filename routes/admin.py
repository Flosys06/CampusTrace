from flask import Blueprint, render_template
from routes.auth import admin_required

admin_bp = Blueprint('admin', __name__, url_prefix='/admin')

@admin_bp.route('/dashboard')
@admin_required
def dashboard():
    return render_template('admin/dashboard.html')

@admin_bp.route('/reports')
@admin_required
def reports():
    return render_template('admin/reports.html')

@admin_bp.route('/claims')
@admin_required
def claims():
    return render_template('admin/claims.html')

@admin_bp.route('/verification')
@admin_required
def verification():
    return render_template('admin/verification.html')
