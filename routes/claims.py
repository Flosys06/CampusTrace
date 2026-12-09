from datetime import date
from flask import Blueprint, render_template, redirect, url_for, flash, request, session
from routes.auth import login_required
from utils.database import query_db, execute_db, log_event
from utils.constants import STAFF_ROLES

claims_bp = Blueprint('claims', __name__, url_prefix='/claims')

MIN_PROOF_LENGTH = 20


@claims_bp.route('/my-claims')
@login_required
def my_claims():
    claims = query_db("""
        SELECT c.*,
               i.title, i.category, i.image_filename, i.item_status, i.location AS found_location,
               f.name AS custodian_name, f.department AS custodian_department,
               f.office_location AS custodian_office, f.email AS custodian_email,
               r.return_id, r.returned_at, r.owner_confirmed_at, r.owner_disputed,
               r.id_proof_type, r.item_condition
        FROM claims c
        JOIN items i ON i.item_id = c.item_id
        LEFT JOIN users f ON f.user_id = i.custodian_id
        LEFT JOIN returns r ON r.claim_id = c.claim_id
        WHERE c.user_id = ?
        ORDER BY c.updated_at DESC
    """, (session['user_id'],))
    return render_template('my_claims.html', claims=claims)


@claims_bp.route('/claim/<int:item_id>', methods=['POST'])
@login_required
def submit_claim(item_id):
    item = query_db("SELECT * FROM items WHERE item_id = ?", (item_id,), one=True)
    if not item or item['item_type'] != 'Found' or item['verification_status'] != 'Approved':
        flash('This item is not available for claims.', 'danger')
        return redirect(url_for('items.found_items'))

    back = redirect(url_for('items.item_details', item_id=item_id))

    if query_db('SELECT 1 FROM lost_item_claims WHERE item_id = ?', (item_id,), one=True):
        flash('A claim has already been filed for this item by staff.', 'info')
        return back

    if item['item_status'] != 'Active':
        flash('This item has already been claimed or returned.', 'warning')
        return back
    if session.get('role') in STAFF_ROLES:
        flash('Faculty and admin accounts cannot claim items.', 'warning')
        return back
    if item['user_id'] == session['user_id']:
        flash('You reported finding this item, so you cannot claim it.', 'warning')
        return back

    existing = query_db(
        "SELECT claim_id FROM claims WHERE item_id = ? AND user_id = ? AND status IN ('Pending', 'Approved')",
        (item_id, session['user_id']), one=True)
    if existing:
        flash('You already have an open claim on this item.', 'info')
        return redirect(url_for('claims.my_claims'))

    proof = request.form.get('claim_description', '').strip()
    lost_location = request.form.get('lost_location', '').strip()
    lost_date = request.form.get('lost_date', '').strip()

    if len(proof) < MIN_PROOF_LENGTH:
        flash(f'Please describe proof of ownership in at least {MIN_PROOF_LENGTH} characters '
              '(unique marks, contents, lock screen, serial number, etc.).', 'danger')
        return back
    if not lost_location or not lost_date:
        flash('Please tell us where and when you lost the item.', 'danger')
        return back
    try:
        if date.fromisoformat(lost_date) > date.today():
            raise ValueError
    except ValueError:
        flash('Please enter a valid date (not in the future).', 'danger')
        return back

    claim_id = execute_db(
        """
        INSERT INTO claims (item_id, user_id, claim_description, lost_location, lost_date, status)
        VALUES (?, ?, ?, ?, ?, 'Pending')
        """,
        (item_id, session['user_id'], proof, lost_location, lost_date),
    )
    log_event(item_id, session['user_id'], 'Claim submitted', f'Claim #{claim_id} by {session.get("user_name")}.')

    flash('Claim submitted! The faculty member holding the item will review your proof.', 'success')
    return redirect(url_for('claims.my_claims'))


@claims_bp.route('/<int:claim_id>/withdraw', methods=['POST'])
@login_required
def withdraw_claim(claim_id):
    claim = query_db("SELECT * FROM claims WHERE claim_id = ? AND user_id = ?",
                     (claim_id, session['user_id']), one=True)
    if not claim or claim['status'] != 'Pending':
        flash('Only pending claims can be withdrawn.', 'warning')
        return redirect(url_for('claims.my_claims'))

    execute_db("""
        UPDATE claims SET status = 'Rejected', admin_remarks = 'Withdrawn by claimant',
               updated_at = CURRENT_TIMESTAMP
        WHERE claim_id = ?
    """, (claim_id,))
    log_event(claim['item_id'], session['user_id'], 'Claim withdrawn', f'Claim #{claim_id}.')
    flash('Claim withdrawn.', 'info')
    return redirect(url_for('claims.my_claims'))


@claims_bp.route('/<int:claim_id>/acknowledge', methods=['POST'])
@login_required
def acknowledge_return(claim_id):
    """Owner confirms they received the item (or flags a problem with the handover)."""
    record = query_db("""
        SELECT r.* FROM returns r
        WHERE r.claim_id = ? AND r.owner_id = ?
    """, (claim_id, session['user_id']), one=True)
    if not record:
        flash('No return record found for this claim.', 'danger')
        return redirect(url_for('claims.my_claims'))
    if record['owner_confirmed_at']:
        flash('You have already responded to this return.', 'info')
        return redirect(url_for('claims.my_claims'))

    disputed = request.form.get('action') == 'dispute'
    feedback = request.form.get('feedback', '').strip() or None
    if disputed and not feedback:
        flash('Please describe the problem so the faculty and admin can follow up.', 'danger')
        return redirect(url_for('claims.my_claims'))

    execute_db("""
        UPDATE returns SET owner_confirmed_at = CURRENT_TIMESTAMP, owner_feedback = ?, owner_disputed = ?
        WHERE return_id = ?
    """, (feedback, 1 if disputed else 0, record['return_id']))

    if disputed:
        log_event(record['item_id'], session['user_id'], 'Owner disputed return', feedback)
        flash('Your concern has been recorded. The faculty and admin will follow up with you.', 'warning')
    else:
        log_event(record['item_id'], session['user_id'], 'Owner confirmed receipt', feedback)
        flash('Thanks for confirming! The return is now fully closed.', 'success')
    return redirect(url_for('claims.my_claims'))
