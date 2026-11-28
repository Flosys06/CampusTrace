import os
import uuid
from flask import Blueprint, render_template, redirect, url_for, flash, request, session, current_app, jsonify
from werkzeug.utils import secure_filename
from routes.auth import login_required
from utils.database import query_db, execute_db
from utils.ai_vision import analyze_item_image

items_bp = Blueprint('items', __name__, url_prefix='/items')

ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'webp'}


def _allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def _filter_items(item_type=None):
    """Query items from SQLite with optional search, category, location, and date filters."""
    search_query = request.args.get('q', '').strip()
    selected_category = request.args.get('category', '').strip()
    selected_location = request.args.get('location', '').strip()
    selected_date = request.args.get('date', '').strip()

    sql = "SELECT * FROM items WHERE item_status = 'Active'"
    params = []

    if item_type == 'Found':
        sql += " AND item_type = 'Found' AND verification_status = 'Approved'"
    elif item_type == 'Lost':
        sql += " AND item_type = 'Lost'"

    if search_query:
        sql += " AND (title LIKE ? OR description LIKE ?)"
        like_term = f"%{search_query}%"
        params.extend([like_term, like_term])

    if selected_category:
        sql += " AND category = ?"
        params.append(selected_category)

    if selected_location:
        sql += " AND location LIKE ?"
        params.append(f"%{selected_location}%")

    if selected_date:
        sql += " AND incident_date = ?"
        params.append(selected_date)

    sql += " ORDER BY created_at DESC"
    items = query_db(sql, tuple(params))

    return {
        'items': items,
        'search_query': search_query,
        'selected_category': selected_category,
        'selected_location': selected_location,
        'selected_date': selected_date,
    }


@items_bp.route('/report')
def report_menu():
    return render_template('report_menu.html')


@items_bp.route('/lost')
def lost_items():
    context = _filter_items(item_type='Lost')
    return render_template('lost_items.html', **context)


@items_bp.route('/found')
def found_items():
    context = _filter_items(item_type='Found')
    return render_template('found_items.html', **context)


@items_bp.route('/report-lost', methods=['GET', 'POST'])
@login_required
def report_lost():
    if request.method == 'POST':
        title = request.form.get('title', '').strip()
        category = request.form.get('category', '').strip()
        description = request.form.get('description', '').strip()
        location = request.form.get('location', '').strip()
        incident_date = request.form.get('incident_date', '').strip()
        image_file = request.files.get('image')

        form_data = {
            'title': title,
            'category': category,
            'description': description,
            'location': location,
            'incident_date': incident_date,
        }

        if not title or not category or not description or not location or not incident_date:
            flash('Please fill in all required fields.', 'danger')
            return render_template('report_lost.html', **form_data)

        image_filename = None
        if image_file and image_file.filename:
            if not _allowed_file(image_file.filename):
                flash('Invalid image format. Allowed formats: JPG, JPEG, PNG, WEBP.', 'danger')
                return render_template('report_lost.html', **form_data)

            safe_name = secure_filename(image_file.filename)
            image_filename = f"{uuid.uuid4().hex}_{safe_name}"
            save_path = os.path.join(current_app.config['UPLOAD_FOLDER'], image_filename)
            image_file.save(save_path)

        execute_db(
            """
            INSERT INTO items (
                user_id, title, description, category, location,
                incident_date, image_filename, item_type, verification_status, item_status
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'Lost', 'Pending', 'Active')
            """,
            (session['user_id'], title, description, category, location, incident_date, image_filename),
        )

        flash('Lost item report submitted successfully!', 'success')
        return redirect(url_for('items.my_reports'))

    return render_template('report_lost.html')


@items_bp.route('/analyze-image', methods=['POST'])
@login_required
def analyze_image():
    """Analyze an uploaded photo and return suggested form fields as JSON."""
    image_file = request.files.get('image')
    if not image_file or not image_file.filename:
        return jsonify({'error': 'Please select an image first.'}), 400

    if not _allowed_file(image_file.filename):
        return jsonify({'error': 'Invalid image format. Use JPG, JPEG, PNG, or WEBP.'}), 400

    image_bytes = image_file.read()
    if len(image_bytes) > 5 * 1024 * 1024:
        return jsonify({'error': 'Image must be 5 MB or smaller.'}), 400

    try:
        result = analyze_item_image(
            image_bytes=image_bytes,
            mime_type=image_file.mimetype or 'image/jpeg',
        )
        return jsonify(result)
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except RuntimeError as e:
        return jsonify({'error': str(e)}), 502


@items_bp.route('/<int:item_id>')
def item_details(item_id):
    item = query_db("SELECT * FROM items WHERE item_id = ?", (item_id,), one=True)
    return render_template('item_details.html', item=item)


@items_bp.route('/my-reports')
@login_required
def my_reports():
    reports = query_db(
        "SELECT * FROM items WHERE user_id = ? ORDER BY created_at DESC",
        (session['user_id'],),
    )
    return render_template('my_reports.html', reports=reports)
