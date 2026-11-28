from flask import Blueprint, render_template, redirect, url_for, flash, request, session
from routes.auth import login_required

claims_bp = Blueprint('claims', __name__, url_prefix='/claims')

@claims_bp.route('/my-claims')
@login_required
def my_claims():
    return render_template('my_claims.html', claims=[])

@claims_bp.route('/claim/<int:item_id>', methods=['POST'])
@login_required
def submit_claim(item_id):
    flash('Claim submitted.', 'success')
    return redirect(url_for('claims.my_claims'))
