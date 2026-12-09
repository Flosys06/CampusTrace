"""Staff portal for faculty custodians and administrators.

Workflow for a found item:
  1. A student (finder) reports it and names the faculty member they are handing it to.
  2. That faculty member confirms physical receipt -> item is listed publicly ("In Custody").
  3. The owner finds it (fuzzy search) and submits a claim with proof of ownership.
  4. The faculty member approves/rejects the claim.
  5. At pickup the faculty member verifies the owner's roll number + ID and records the return.
  6. The owner acknowledges receipt (or flags a problem) from My Claims.
Every step is written to item_events; returns are kept in the returns table.

Faculty see only items in their custody; admins see everything.
"""
import csv
import io
from datetime import datetime
from flask import Blueprint, render_template, redirect, url_for, flash, request, session, abort, Response
from werkzeug.security import generate_password_hash
from routes.auth import admin_required, staff_required
from utils.database import query_db, execute_db, log_event, get_db
from utils.constants import DEPARTMENTS, ID_PROOF_TYPES, ITEM_CONDITIONS
from utils.validation import validate_email, validate_phone
from routes.items import _save_image

admin_bp = Blueprint('admin', __name__, url_prefix='/admin')


def _is_admin():
    return session.get('role') == 'admin'


def _scope(alias='i'):
    """SQL condition limiting rows to items the current staff member manages."""
    if _is_admin():
        return '1 = 1', ()
    return f'{alias}.custodian_id = ?', (session['user_id'],)


def _managed_item(item_id):
    item = query_db("SELECT * FROM items WHERE item_id = ?", (item_id,), one=True)
    if not item:
        abort(404)
    if not _is_admin() and item['custodian_id'] != session['user_id']:
        abort(403)
    return item


def _managed_claim(claim_id):
    claim = query_db("""
        SELECT c.*, u.name AS claimant_name, u.email AS claimant_email, u.phone AS claimant_phone,
               u.student_id AS claimant_student_id, u.department AS claimant_department
        FROM claims c JOIN users u ON u.user_id = c.user_id
        WHERE c.claim_id = ?
    """, (claim_id,), one=True)
    if not claim:
        abort(404)
    item = _managed_item(claim['item_id'])
    return claim, item


def _back(default_endpoint, **kwargs):
    target = request.form.get('next', '')
    if target.startswith('/') and not target.startswith('//'):
        return redirect(target)
    return redirect(url_for(default_endpoint, **kwargs))


# --------------------------------------------------------------------------- dashboard

@admin_bp.route('/dashboard')
@staff_required
def dashboard():
    cond, params = _scope()

    def count(extra_sql, extra_params=()):
        row = query_db(f"SELECT COUNT(*) AS n FROM items i WHERE {cond} AND {extra_sql}",
                       params + tuple(extra_params), one=True)
        return row['n']

    stats = {
        'awaiting_handover': count("i.item_type = 'Found' AND i.custody_status = 'Awaiting Handover'"),
        'returned': count("i.item_status = 'Returned'"),
    }
    disputes = query_db(f"""
        SELECT r.*, i.title, o.name AS owner_name
        FROM returns r JOIN items i ON i.item_id = r.item_id JOIN users o ON o.user_id = r.owner_id
        WHERE {cond} AND r.owner_disputed = 1
        ORDER BY r.owner_confirmed_at DESC
    """, params)
    # Same data as /admin/reports?type=Lost (lost reports are visible to all staff).
    lost_reports = query_db("""
        SELECT i.*, u.name AS reporter_name, u.student_id AS reporter_student_id
        FROM items i
        JOIN users u ON u.user_id = i.user_id
        WHERE i.item_type = 'Lost'
        ORDER BY i.created_at DESC
    """)
    return render_template('admin/dashboard.html', stats=stats, disputes=disputes,
                           lost_reports=lost_reports)


# --------------------------------------------------------------------------- handovers

@admin_bp.route('/verification')
@staff_required
def verification():
    """Queue of found items that finders say they are handing over."""
    cond, params = _scope()
    items = query_db(f"""
        SELECT i.*, u.name AS finder_name, u.email AS finder_email, u.phone AS finder_phone,
               u.student_id AS finder_student_id, f.name AS custodian_name
        FROM items i
        JOIN users u ON u.user_id = i.user_id
        LEFT JOIN users f ON f.user_id = i.custodian_id
        WHERE {cond} AND i.item_type = 'Found' AND i.custody_status = 'Awaiting Handover'
        ORDER BY i.created_at ASC
    """, params)
    return render_template('admin/verification.html', items=items)


@admin_bp.route('/items/<int:item_id>/receive', methods=['POST'])
@staff_required
def receive_item(item_id):
    item = _managed_item(item_id)
    if item['item_type'] != 'Found' or item['custody_status'] != 'Awaiting Handover':
        flash('This item is not awaiting handover.', 'warning')
        return redirect(url_for('admin.verification'))

    storage = request.form.get('storage_location', '').strip()
    remarks = request.form.get('remarks', '').strip() or None
    if not storage:
        flash('Please note where the item is being stored.', 'danger')
        return redirect(url_for('admin.verification'))

    execute_db("""
        UPDATE items SET verification_status = 'Approved', custody_status = 'In Custody',
               storage_location = ?, received_at = CURRENT_TIMESTAMP
        WHERE item_id = ?
    """, (storage, item_id), commit=False)
    execute_db("""
        INSERT INTO verification (item_id, admin_id, verification_status, remarks)
        VALUES (?, ?, 'Approved', ?)
    """, (item_id, session['user_id'], remarks), commit=False)
    log_event(item_id, session['user_id'], 'Item received from finder',
              f'Stored at: {storage}.' + (f' {remarks}' if remarks else ''), commit=False)
    get_db().commit()

    flash(f"Receipt confirmed. '{item['title']}' is now listed on the Found board.", 'success')
    return redirect(url_for('admin.verification'))


@admin_bp.route('/items/<int:item_id>/decline', methods=['POST'])
@staff_required
def decline_item(item_id):
    item = _managed_item(item_id)
    if item['custody_status'] != 'Awaiting Handover':
        flash('This item is not awaiting handover.', 'warning')
        return redirect(url_for('admin.verification'))

    remarks = request.form.get('remarks', '').strip()
    if not remarks:
        flash('Please give a reason (e.g. item never handed over, duplicate report).', 'danger')
        return redirect(url_for('admin.verification'))

    execute_db("""
        UPDATE items SET verification_status = 'Rejected', custody_status = 'Handover Rejected'
        WHERE item_id = ?
    """, (item_id,), commit=False)
    execute_db("""
        INSERT INTO verification (item_id, admin_id, verification_status, remarks)
        VALUES (?, ?, 'Rejected', ?)
    """, (item_id, session['user_id'], remarks), commit=False)
    log_event(item_id, session['user_id'], 'Handover rejected', remarks, commit=False)
    get_db().commit()

    flash('Handover rejected and the finder\'s report closed.', 'info')
    return redirect(url_for('admin.verification'))


# --------------------------------------------------------------------------- reports

@admin_bp.route('/reports')
@staff_required
def reports():
    item_type = request.args.get('type', 'Found')
    if item_type not in ('Lost', 'Found', 'All'):
        item_type = 'Found'

    if item_type in ('Found', 'All'):
        cond, params = _scope()
    else:
        cond, params = '1 = 1', ()   # lost reports can be moderated by any staff member

    status = request.args.get('status', '')
    search_query = request.args.get('q', '').strip()
    sql = f"""
        SELECT i.*, u.name AS reporter_name, u.student_id AS reporter_student_id,
               f.name AS custodian_name,
               (SELECT COUNT(*) FROM claims c WHERE c.item_id = i.item_id AND c.status = 'Pending') AS pending_claims
        FROM items i
        JOIN users u ON u.user_id = i.user_id
        LEFT JOIN users f ON f.user_id = i.custodian_id
        WHERE {cond}
    """
    args = list(params)
    if item_type != 'All':
        sql += ' AND i.item_type = ?'
        args.append(item_type)
    elif not _is_admin():
        # Lost reports remain accessible to all staff; found reports retain custody scope.
        sql = sql.replace(f'WHERE {cond}', 'WHERE (i.custodian_id = ? OR i.item_type = \'Lost\')')
    if search_query:
        sql += ' AND (instr(LOWER(i.item_code), LOWER(?)) > 0 OR instr(LOWER(i.title), LOWER(?)) > 0)'
        args.extend([search_query, search_query])
    if status:
        sql += " AND i.verification_status = ?"
        args.append(status)
    sql += " ORDER BY i.created_at DESC"
    items = query_db(sql, tuple(args))
    return render_template('admin/reports.html', items=items, item_type=item_type, status=status,
                           search_query=search_query)


@admin_bp.route('/reports/<int:item_id>/verify', methods=['POST'])
@staff_required
def verify_lost_report(item_id):
    item = query_db("SELECT * FROM items WHERE item_id = ? AND item_type = 'Lost'", (item_id,), one=True)
    if not item:
        abort(404)
    decision = request.form.get('decision')
    remarks = request.form.get('remarks', '').strip() or None
    if decision not in ('Approved', 'Rejected'):
        abort(400)
    if decision == 'Rejected' and not remarks:
        flash('Please give a reason for rejecting the report.', 'danger')
        return _back('admin.reports', type='Lost')

    execute_db("UPDATE items SET verification_status = ? WHERE item_id = ?", (decision, item_id), commit=False)
    execute_db("""
        INSERT INTO verification (item_id, admin_id, verification_status, remarks) VALUES (?, ?, ?, ?)
    """, (item_id, session['user_id'], decision, remarks), commit=False)
    log_event(item_id, session['user_id'], f'Lost report {decision.lower()}', remarks, commit=False)
    get_db().commit()
    flash(f"Lost report '{item['title']}' {decision.lower()}.", 'success')
    return _back('admin.reports', type='Lost')


# --------------------------------------------------------------------------- claims

@admin_bp.route('/reports/<int:item_id>/claim', methods=['GET', 'POST'])
@staff_required
def file_lost_claim(item_id):
    item = query_db("SELECT * FROM items WHERE item_id = ? AND item_type = 'Lost'",
                    (item_id,), one=True)
    if not item:
        abort(404)
    if item['verification_status'] != 'Approved':
        flash('Verify the lost report before filing a claim.', 'warning')
        return redirect(url_for('admin.dashboard'))

    form = {}
    if request.method == 'POST':
        form = {key: request.form.get(key, '').strip() for key in ('name', 'usn', 'department')}
        photo = request.files.get('photo')
        error = None
        if not all(form.values()):
            error = 'Name, USN and Department are required.'
        elif any(len(value) > 150 for value in form.values()):
            error = 'Each field must be 150 characters or fewer.'
        elif not photo or not photo.filename:
            error = 'Please upload a photo.'
        if not error:
            try:
                filename = _save_image(photo)
            except ValueError as exc:
                error = str(exc)
        if error:
            flash(error, 'danger')
        else:
            filed_at = datetime.now().astimezone().isoformat(timespec='seconds')
            claim_id = execute_db("""
                INSERT INTO lost_item_claims (item_id, filed_by, name, usn, department, photo_filename, filed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (item_id, session['user_id'], form['name'], form['usn'].upper(),
                  form['department'], filename, filed_at), commit=False)
            execute_db("""
                UPDATE items SET item_type = 'Found', custodian_id = ?,
                       custody_status = 'In Custody'
                WHERE item_id = ?
            """, (session['user_id'], item_id), commit=False)
            log_event(item_id, session['user_id'], 'Lost item claim filed',
                      f"Claim #{claim_id}: {form['name']} ({form['usn'].upper()}).", commit=False)
            get_db().commit()
            flash('Claim filed successfully. The item has moved to Found Items.', 'success')
            return redirect(url_for('admin.item_record', item_id=item_id))
    return render_template('admin/lost_claim_form.html', item=item, form=form,
                           now=datetime.now().astimezone())

@admin_bp.route('/claims')
@staff_required
def claims():
    cond, params = _scope()
    status = request.args.get('status', 'Pending')
    sql = f"""
        SELECT c.*, i.title, i.image_filename, i.description, i.location AS found_location,
               i.incident_date AS found_date, i.item_status, i.storage_location,
               u.name AS claimant_name, u.email AS claimant_email, u.phone AS claimant_phone,
               u.student_id AS claimant_student_id, u.department AS claimant_department,
               (SELECT COUNT(*) FROM claims c2 WHERE c2.item_id = c.item_id AND c2.status = 'Pending') AS competing
        FROM claims c
        JOIN items i ON i.item_id = c.item_id
        JOIN users u ON u.user_id = c.user_id
        WHERE {cond}
    """
    args = list(params)
    if status:
        sql += " AND c.status = ?"
        args.append(status)
    sql += " ORDER BY c.created_at ASC"
    rows = query_db(sql, tuple(args))
    return render_template('admin/claims.html', claims=rows, status=status)


@admin_bp.route('/claims/<int:claim_id>/decide', methods=['POST'])
@staff_required
def decide_claim(claim_id):
    claim, item = _managed_claim(claim_id)
    decision = request.form.get('decision')
    remarks = request.form.get('remarks', '').strip() or None
    pickup = request.form.get('pickup_instructions', '').strip() or None

    if decision == 'approve':
        if claim['status'] != 'Pending':
            flash('Only pending claims can be approved.', 'warning')
            return _back('admin.claims')
        if item['item_status'] != 'Active':
            flash('Another claim on this item is already approved. Revoke it first.', 'warning')
            return _back('admin.claims')
        if not pickup:
            flash('Please give pickup instructions (where/when the owner should collect it).', 'danger')
            return _back('admin.claims')
        execute_db("""
            UPDATE claims SET status = 'Approved', admin_remarks = ?, pickup_instructions = ?,
                   reviewed_by = ?, updated_at = CURRENT_TIMESTAMP
            WHERE claim_id = ?
        """, (remarks, pickup, session['user_id'], claim_id), commit=False)
        execute_db("UPDATE items SET item_status = 'Claimed' WHERE item_id = ?", (item['item_id'],), commit=False)
        log_event(item['item_id'], session['user_id'], 'Claim approved',
                  f"Claim #{claim_id} by {claim['claimant_name']}. Pickup: {pickup}", commit=False)
        msg = f"Claim approved. {claim['claimant_name']} can now collect the item."

    elif decision == 'reject':
        if claim['status'] not in ('Pending', 'Approved'):
            flash('This claim can no longer be rejected.', 'warning')
            return _back('admin.claims')
        if not remarks:
            flash('Please give a reason for rejecting the claim.', 'danger')
            return _back('admin.claims')
        was_approved = claim['status'] == 'Approved'
        execute_db("""
            UPDATE claims SET status = 'Rejected', admin_remarks = ?, reviewed_by = ?,
                   updated_at = CURRENT_TIMESTAMP
            WHERE claim_id = ?
        """, (remarks, session['user_id'], claim_id), commit=False)
        if was_approved:
            execute_db("UPDATE items SET item_status = 'Active' WHERE item_id = ?", (item['item_id'],), commit=False)
        log_event(item['item_id'], session['user_id'],
                  'Approved claim revoked' if was_approved else 'Claim rejected',
                  f"Claim #{claim_id} by {claim['claimant_name']}: {remarks}", commit=False)
        msg = 'Claim rejected.' + (' The item is listed as available again.' if was_approved else '')
    else:
        abort(400)

    get_db().commit()
    flash(msg, 'success')
    return _back('admin.claims')


@admin_bp.route('/claims/<int:claim_id>/return', methods=['GET', 'POST'])
@staff_required
def record_return(claim_id):
    """Faculty verifies the owner's identity in person and records the handover."""
    claim, item = _managed_claim(claim_id)
    if claim['status'] != 'Approved':
        flash('Only approved claims can be marked as returned.', 'warning')
        return redirect(url_for('admin.claims'))

    form = {}
    if request.method == 'POST':
        form = {k: request.form.get(k, '').strip() for k in
                ('verified_student_id', 'id_proof_type', 'item_condition', 'remarks')}
        form['identity_confirmed'] = request.form.get('identity_confirmed') == 'on'
        entered_sid = form['verified_student_id'].replace(' ', '').upper()

        error = None
        if not entered_sid:
            error = "Enter the roll / registration number shown on the owner's ID."
        elif claim['claimant_student_id'] and entered_sid != claim['claimant_student_id'].upper():
            error = ("The roll number does not match the claimant's registered roll number. "
                     "Do not hand over the item; verify the person's identity again.")
        elif form['id_proof_type'] not in ID_PROOF_TYPES:
            error = 'Select the ID document you checked.'
        elif form['item_condition'] not in ITEM_CONDITIONS:
            error = 'Select the condition of the item at handover.'
        elif not form['identity_confirmed']:
            error = 'Please confirm you have verified the owner in person.'

        if error:
            flash(error, 'danger')
        else:
            execute_db("""
                INSERT INTO returns (item_id, claim_id, owner_id, finder_id, faculty_id,
                                     verified_student_id, id_proof_type, item_condition, remarks)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (item['item_id'], claim_id, claim['user_id'], item['user_id'], session['user_id'],
                  entered_sid, form['id_proof_type'], form['item_condition'], form['remarks'] or None),
                commit=False)
            execute_db("""
                UPDATE claims SET status = 'Returned', reviewed_by = ?, updated_at = CURRENT_TIMESTAMP
                WHERE claim_id = ?
            """, (session['user_id'], claim_id), commit=False)
            execute_db("""
                UPDATE items SET item_status = 'Returned', custody_status = 'Returned' WHERE item_id = ?
            """, (item['item_id'],), commit=False)
            # Close any other open claims on the same item.
            execute_db("""
                UPDATE claims SET status = 'Rejected', admin_remarks = 'Item was returned to its verified owner.',
                       reviewed_by = ?, updated_at = CURRENT_TIMESTAMP
                WHERE item_id = ? AND claim_id != ? AND status IN ('Pending', 'Approved')
            """, (session['user_id'], item['item_id'], claim_id), commit=False)
            log_event(item['item_id'], session['user_id'], 'Item returned to owner',
                      f"Handed to {claim['claimant_name']} ({entered_sid}), verified with "
                      f"{form['id_proof_type']}. Condition: {form['item_condition']}.", commit=False)
            get_db().commit()
            flash(f"Return recorded. {claim['claimant_name']} will be asked to acknowledge receipt.", 'success')
            return redirect(url_for('admin.item_record', item_id=item['item_id']))

    finder = query_db("SELECT name, student_id FROM users WHERE user_id = ?", (item['user_id'],), one=True)
    return render_template('admin/return_form.html', claim=claim, item=item, finder=finder, form=form)


# --------------------------------------------------------------------------- records

@admin_bp.route('/items/<int:item_id>')
@staff_required
def item_record(item_id):
    """Complete record of an item: finder, custodian, claims, return and audit trail."""
    item = query_db("SELECT * FROM items WHERE item_id = ?", (item_id,), one=True)
    if not item:
        abort(404)
    # Faculty may view found items in their custody and any lost report.
    if not _is_admin() and item['item_type'] == 'Found' and item['custodian_id'] != session['user_id']:
        abort(403)

    reporter = query_db("SELECT * FROM users WHERE user_id = ?", (item['user_id'],), one=True)
    custodian = query_db("SELECT * FROM users WHERE user_id = ?", (item['custodian_id'],), one=True) \
        if item['custodian_id'] else None
    claim_rows = query_db("""
        SELECT c.*, u.name AS claimant_name, u.email AS claimant_email, u.phone AS claimant_phone,
               u.student_id AS claimant_student_id, u.department AS claimant_department,
               rv.name AS reviewer_name
        FROM claims c JOIN users u ON u.user_id = c.user_id
        LEFT JOIN users rv ON rv.user_id = c.reviewed_by
        WHERE c.item_id = ? ORDER BY c.created_at
    """, (item_id,))
    return_record = query_db("""
        SELECT r.*, o.name AS owner_name, o.email AS owner_email, o.phone AS owner_phone,
               fa.name AS faculty_name
        FROM returns r JOIN users o ON o.user_id = r.owner_id JOIN users fa ON fa.user_id = r.faculty_id
        WHERE r.item_id = ?
    """, (item_id,), one=True)
    events = query_db("""
        SELECT e.*, u.name AS actor_name, u.role AS actor_role
        FROM item_events e LEFT JOIN users u ON u.user_id = e.actor_id
        WHERE e.item_id = ? ORDER BY e.created_at, e.event_id
    """, (item_id,))
    faculty_options = query_db(
        "SELECT user_id, name, department FROM users WHERE role = 'faculty' AND is_active = 1 ORDER BY name"
    ) if _is_admin() else []
    lost_claims = query_db('SELECT * FROM lost_item_claims WHERE item_id = ? ORDER BY claim_id DESC', (item_id,))
    return render_template('admin/item_record.html', item=item, reporter=reporter, custodian=custodian,
                           claims=claim_rows, return_record=return_record, events=events,
                           faculty_options=faculty_options, lost_claims=lost_claims)


RETURNS_SQL = """
    SELECT r.*, i.title, i.category, i.location AS found_location, i.incident_date AS found_date,
           o.name AS owner_name, o.student_id AS owner_student_id, o.department AS owner_department,
           o.phone AS owner_phone, o.email AS owner_email,
           fi.name AS finder_name, fi.student_id AS finder_student_id,
           fa.name AS faculty_name, fa.department AS faculty_department
    FROM returns r
    JOIN items i ON i.item_id = r.item_id
    JOIN users o ON o.user_id = r.owner_id
    LEFT JOIN users fi ON fi.user_id = r.finder_id
    JOIN users fa ON fa.user_id = r.faculty_id
    WHERE {cond}
    ORDER BY r.returned_at DESC
"""


@admin_bp.route('/returns')
@staff_required
def returns():
    cond, params = _scope()
    rows = query_db(RETURNS_SQL.format(cond=cond), params)
    return render_template('admin/returns.html', returns=rows)


@admin_bp.route('/returns.csv')
@staff_required
def returns_csv():
    cond, params = _scope()
    rows = query_db(RETURNS_SQL.format(cond=cond), params)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(['Return ID', 'Returned At', 'Item ID', 'Item', 'Category', 'Found At', 'Found On',
                     'Owner', 'Owner Roll No', 'Owner Department', 'Owner Phone', 'Owner Email',
                     'Verified Roll No', 'ID Proof', 'Condition', 'Finder', 'Finder Roll No',
                     'Faculty', 'Faculty Department', 'Remarks', 'Owner Confirmed At',
                     'Disputed', 'Owner Feedback'])
    for r in rows:
        writer.writerow([r['return_id'], r['returned_at'], r['item_id'], r['title'], r['category'],
                         r['found_location'], r['found_date'], r['owner_name'], r['owner_student_id'],
                         r['owner_department'], r['owner_phone'], r['owner_email'],
                         r['verified_student_id'], r['id_proof_type'], r['item_condition'],
                         r['finder_name'], r['finder_student_id'], r['faculty_name'],
                         r['faculty_department'], r['remarks'], r['owner_confirmed_at'],
                         'Yes' if r['owner_disputed'] else 'No', r['owner_feedback']])
    return Response(out.getvalue(), mimetype='text/csv',
                    headers={'Content-Disposition': 'attachment; filename=campustrace_returns.csv'})


# --------------------------------------------------------------------------- faculty accounts

@admin_bp.route('/faculty', methods=['GET', 'POST'])
@admin_required
def faculty():
    form = {}
    if request.method == 'POST':
        form = {k: request.form.get(k, '').strip() for k in
                ('name', 'email', 'phone', 'department', 'designation', 'office_location', 'password')}
        error = None
        if not all(form[k] for k in ('name', 'email', 'department', 'password')):
            error = 'Name, email, department and a temporary password are required.'
        elif form['department'] not in DEPARTMENTS:
            error = 'Select a valid department.'
        elif len(form['password']) < 6:
            error = 'Password must be at least 6 characters.'

        if not error:
            ok, email = validate_email(form['email'], check_existence=False)
            if not ok:
                error = email
            elif query_db("SELECT 1 FROM users WHERE LOWER(email) = LOWER(?)", (email,), one=True):
                error = 'An account with this email already exists.'
            else:
                form['email'] = email

        phone = None
        if not error and form['phone']:
            ok, phone = validate_phone(form['phone'])
            if not ok:
                error = phone

        if error:
            flash(error, 'danger')
        else:
            execute_db("""
                INSERT INTO users (name, email, phone, password_hash, role, department, designation, office_location)
                VALUES (?, ?, ?, ?, 'faculty', ?, ?, ?)
            """, (form['name'], form['email'], phone, generate_password_hash(form['password']),
                  form['department'], form['designation'] or None, form['office_location'] or None))
            flash(f"Faculty account created for {form['name']}. Share the temporary password with them.", 'success')
            return redirect(url_for('admin.faculty'))

    members = query_db("""
        SELECT u.*,
               (SELECT COUNT(*) FROM items i WHERE i.custodian_id = u.user_id AND i.custody_status = 'In Custody') AS holding,
               (SELECT COUNT(*) FROM items i WHERE i.custodian_id = u.user_id AND i.custody_status = 'Awaiting Handover') AS incoming,
               (SELECT COUNT(*) FROM returns r WHERE r.faculty_id = u.user_id) AS returned
        FROM users u WHERE u.role = 'faculty'
        ORDER BY u.is_active DESC, u.department, u.name
    """)
    form.pop('password', None)
    return render_template('admin/faculty.html', members=members, form=form)


@admin_bp.route('/faculty/<int:user_id>/toggle', methods=['POST'])
@admin_required
def toggle_faculty(user_id):
    member = query_db("SELECT * FROM users WHERE user_id = ? AND role = 'faculty'", (user_id,), one=True)
    if not member:
        abort(404)
    execute_db("UPDATE users SET is_active = ? WHERE user_id = ?", (0 if member['is_active'] else 1, user_id))
    flash(f"{member['name']} {'deactivated' if member['is_active'] else 'reactivated'}.", 'info')
    return redirect(url_for('admin.faculty'))


@admin_bp.route('/items/<int:item_id>/transfer', methods=['POST'])
@admin_required
def transfer_custody(item_id):
    """Admin reassigns an item to another faculty member (e.g. staff on leave)."""
    item = _managed_item(item_id)
    target = request.form.get('faculty_id', '')
    new = query_db("SELECT * FROM users WHERE user_id = ? AND role = 'faculty' AND is_active = 1",
                   (int(target) if target.isdigit() else -1,), one=True)
    if not new or item['item_type'] != 'Found' or item['item_status'] == 'Returned':
        flash('Cannot transfer this item to that faculty member.', 'danger')
        return redirect(url_for('admin.item_record', item_id=item_id))
    execute_db("UPDATE items SET custodian_id = ? WHERE item_id = ?", (new['user_id'], item_id), commit=False)
    log_event(item_id, session['user_id'], 'Custody transferred', f"Now held by {new['name']}.", commit=False)
    get_db().commit()
    flash(f"Custody transferred to {new['name']}.", 'success')
    return redirect(url_for('admin.item_record', item_id=item_id))
