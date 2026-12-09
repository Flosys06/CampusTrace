import os
import uuid
from datetime import date
from flask import Blueprint, render_template, redirect, url_for, flash, request, session, current_app, jsonify, abort
from werkzeug.utils import secure_filename
from routes.auth import login_required
from utils.database import query_db, execute_db, log_event, insert_item
from utils.ai_vision import analyze_item_image
from utils.constants import CATEGORIES, STAFF_ROLES
from utils.fuzzy_search import fuzzy_filter, suggest_correction

items_bp = Blueprint('items', __name__, url_prefix='/items')

ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'webp'}
IMAGE_MIME_TYPES = {'png': 'image/png', 'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'webp': 'image/webp'}

ITEM_SELECT = """
    SELECT i.*,
           f.name AS custodian_name, f.department AS custodian_department,
           f.designation AS custodian_designation, f.office_location AS custodian_office
    FROM items i
    LEFT JOIN users f ON f.user_id = i.custodian_id
"""


def _allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def _save_image(image_file):
    """Save an uploaded image and return its filename, or None. Raises ValueError if invalid."""
    if not image_file or not image_file.filename:
        return None
    if not _allowed_file(image_file.filename):
        raise ValueError('Invalid image format. Allowed formats: JPG, JPEG, PNG, WEBP.')
    image_filename = f"{uuid.uuid4().hex}_{secure_filename(image_file.filename)}"
    image_file.save(os.path.join(current_app.config['UPLOAD_FOLDER'], image_filename))
    return image_filename


def _validate_date(value):
    """Return an error message if value is not a valid non-future YYYY-MM-DD date."""
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return 'Please enter a valid date.'
    if parsed > date.today():
        return 'The date cannot be in the future.'
    return None


def _active_faculty():
    return query_db("""
        SELECT user_id, name, department, designation, office_location
        FROM users WHERE role = 'faculty' AND is_active = 1
        ORDER BY department, name
    """)


def _search_items(item_type, args):
    """Filter items by category/location/date in SQL, then rank by fuzzy text match."""
    search_query = args.get('q', '').strip()
    selected_category = args.get('category', '').strip()
    selected_location = args.get('location', '').strip()
    selected_date = args.get('date', '').strip()

    sql = ITEM_SELECT + " WHERE i.item_status = 'Active'"
    params = []

    if item_type == 'Found':
        sql += " AND i.item_type = 'Found' AND i.verification_status = 'Approved'"
    else:
        sql += " AND i.item_type = 'Lost' AND i.verification_status = 'Approved'"

    if selected_category:
        sql += " AND i.category = ?"
        params.append(selected_category)

    if selected_location:
        sql += " AND i.location LIKE ?"
        params.append(f"%{selected_location}%")

    if selected_date:
        sql += " AND i.incident_date >= ?"
        params.append(selected_date)

    sql += " ORDER BY i.created_at DESC"
    candidates = [dict(row) for row in query_db(sql, tuple(params))]

    code_matches = [item for item in candidates if item.get('item_code') == search_query.upper()]
    items = code_matches or (fuzzy_filter(candidates, search_query) if search_query else candidates)
    suggestion = suggest_correction(search_query, candidates) if search_query else None

    return {
        'items': items,
        'suggestion': suggestion,
        'search_query': search_query,
        'selected_category': selected_category,
        'selected_location': selected_location,
        'selected_date': selected_date,
    }


@items_bp.route('/lost')
def lost_items():
    return render_template('lost_items.html', **_search_items('Lost', request.args))


@items_bp.route('/found')
def found_items():
    return render_template('found_items.html', **_search_items('Found', request.args))


@items_bp.route('/api/search')
def api_search():
    """Live search endpoint: returns the rendered result grid as HTML plus metadata."""
    item_type = 'Found' if request.args.get('type', '').lower() == 'found' else 'Lost'
    context = _search_items(item_type, request.args)
    html = render_template('partials/item_grid.html', items=context['items'], item_type=item_type)
    return jsonify({
        'count': len(context['items']),
        'suggestion': context['suggestion'],
        'html': html,
    })


def _read_item_form():
    fields = ['title', 'category', 'description',
              'location', 'incident_date', 'handover_notes', 'faculty_id']
    return {f: request.form.get(f, '').strip() for f in fields}


def _validate_common(form):
    required = ['title', 'category', 'description', 'location', 'incident_date']
    if any(not form[f] for f in required):
        return 'Please fill in all required fields.'
    if form['category'] not in CATEGORIES:
        return 'Please select a valid category.'
    if len(form['title']) > 120:
        return 'Item name must be 120 characters or fewer.'
    return _validate_date(form['incident_date'])


@items_bp.route('/report-lost', methods=['GET', 'POST'])
@login_required
def report_lost():
    if request.method == 'POST':
        form = _read_item_form()
        error = _validate_common(form)
        if error:
            flash(error, 'danger')
            return render_template('report_lost.html', **form)

        try:
            image_filename = _save_image(request.files.get('image'))
        except ValueError as e:
            flash(str(e), 'danger')
            return render_template('report_lost.html', **form)

        item_id = insert_item(
            """
            INSERT INTO items (
                user_id, title, description, category,
                location, incident_date, image_filename,
                item_type, verification_status, item_status, item_code
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'Lost', 'Pending', 'Active', ?)
            """,
            (session['user_id'], form['title'], form['description'], form['category'],
             form['location'], form['incident_date'], image_filename),
        )
        log_event(item_id, session['user_id'], 'Lost report submitted',
                  f"Last seen at {form['location']} on {form['incident_date']}.")

        flash('Lost item report submitted! Check the item page for possible matches among found items.', 'success')
        return redirect(url_for('items.item_details', item_id=item_id))

    return render_template('report_lost.html')


@items_bp.route('/report-found', methods=['GET', 'POST'])
@login_required
def report_found():
    """A finder reports an item and names the faculty member they will hand it to."""
    faculty = _active_faculty()

    if request.method == 'POST':
        form = _read_item_form()
        error = _validate_common(form)

        custodian = None
        if not error:
            if not form['faculty_id'].isdigit():
                error = 'Please choose the faculty member you are handing the item to.'
            else:
                custodian = query_db(
                    "SELECT * FROM users WHERE user_id = ? AND role = 'faculty' AND is_active = 1",
                    (int(form['faculty_id']),), one=True)
                if not custodian:
                    error = 'The selected faculty member is not available. Please choose another.'

        if error:
            flash(error, 'danger')
            return render_template('report_found.html', faculty=faculty, **form)

        try:
            image_filename = _save_image(request.files.get('image'))
        except ValueError as e:
            flash(str(e), 'danger')
            return render_template('report_found.html', faculty=faculty, **form)

        item_id = insert_item(
            """
            INSERT INTO items (
                user_id, title, description, category,
                location, incident_date, image_filename,
                item_type, verification_status, item_status,
                custodian_id, custody_status, handover_notes, item_code
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, 'Found', 'Pending', 'Active', ?, 'Awaiting Handover', ?, ?)
            """,
            (session['user_id'], form['title'], form['description'], form['category'],
             form['location'], form['incident_date'], image_filename,
             custodian['user_id'], form['handover_notes'] or None),
        )
        log_event(item_id, session['user_id'], 'Found report submitted',
                  f"Found at {form['location']} on {form['incident_date']}. "
                  f"Finder will hand it to {custodian['name']} ({custodian['department'] or 'Faculty'}).")

        office = f" at {custodian['office_location']}" if custodian['office_location'] else ''
        flash(f"Thank you! Please hand the item to {custodian['name']}{office}. "
              "It will be listed publicly once they confirm receipt.", 'success')
        return redirect(url_for('items.my_reports'))

    return render_template('report_found.html', faculty=faculty)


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
    if not image_bytes:
        return jsonify({'error': 'The selected image is empty or could not be read. Please choose it again.'}), 400
    if len(image_bytes) > 5 * 1024 * 1024:
        return jsonify({'error': 'Image must be 5 MB or smaller.'}), 400

    # Browsers sometimes send a blank or generic type; Gemini needs the real image type.
    mime_type = image_file.mimetype
    if not mime_type or not mime_type.startswith('image/'):
        ext = image_file.filename.rsplit('.', 1)[1].lower()
        mime_type = IMAGE_MIME_TYPES.get(ext, 'image/jpeg')

    try:
        result = analyze_item_image(image_bytes=image_bytes, mime_type=mime_type)
        return jsonify(result)
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    except RuntimeError as e:
        return jsonify({'error': str(e)}), 502
    except Exception:
        current_app.logger.exception('Image analysis failed')
        return jsonify({'error': 'Could not analyze this image. Please try again or fill the fields manually.'}), 500


@items_bp.route('/<int:item_id>')
def item_details(item_id):
    item = query_db(ITEM_SELECT + " WHERE i.item_id = ?", (item_id,), one=True)
    if not item:
        return render_template('item_details.html', item=None), 404

    user_id = session.get('user_id')
    role = session.get('role')
    is_reporter = user_id == item['user_id']
    is_staff = role in STAFF_ROLES
    is_custodian = is_staff and (role == 'admin' or user_id == item['custodian_id'])

    # Unverified found items and rejected reports are only visible to people involved.
    publicly_visible = (
        (item['item_type'] == 'Found' and item['verification_status'] == 'Approved')
        or (item['item_type'] == 'Lost' and item['verification_status'] == 'Approved')
    )
    if not (publicly_visible or is_reporter or is_custodian):
        abort(404)

    my_claim = None
    can_claim = False
    filed_claim = query_db(
        'SELECT * FROM lost_item_claims WHERE item_id = ? ORDER BY claim_id DESC LIMIT 1',
        (item_id,), one=True)
    if user_id and item['item_type'] == 'Found':
        my_claim = query_db(
            "SELECT * FROM claims WHERE item_id = ? AND user_id = ? ORDER BY created_at DESC LIMIT 1",
            (item_id, user_id), one=True)
        can_claim = (
            item['verification_status'] == 'Approved'
            and item['item_status'] == 'Active'
            and not is_reporter
            and not is_staff
            and not filed_claim
            and (my_claim is None or my_claim['status'] == 'Rejected')
        )

    possible_matches = []
    if item['item_type'] == 'Lost' and item['item_status'] == 'Active':
        found = [dict(r) for r in query_db(
            ITEM_SELECT + " WHERE i.item_type = 'Found' AND i.verification_status = 'Approved' "
                          "AND i.item_status = 'Active' "
                          "AND NOT EXISTS (SELECT 1 FROM lost_item_claims c WHERE c.item_id = i.item_id) "
                          "ORDER BY i.created_at DESC")]
        query = item['title']
        possible_matches = fuzzy_filter(found, query)[:4]

    return render_template(
        'item_details.html',
        item=item,
        my_claim=my_claim,
        can_claim=can_claim,
        show_private=is_reporter or is_custodian,
        is_custodian=is_custodian,
        possible_matches=possible_matches,
        filed_claim=filed_claim,
    )


@items_bp.route('/my-reports')
@login_required
def my_reports():
    reports = query_db(
        ITEM_SELECT + " WHERE i.user_id = ? ORDER BY i.created_at DESC",
        (session['user_id'],),
    )
    return render_template('my_reports.html', reports=reports)
