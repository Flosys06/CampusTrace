import io
import os
import tempfile
import unittest
from unittest.mock import patch

import app as app_module
import utils.database as db


class LostWorkflowTests(unittest.TestCase):
    def test_verification_and_staff_claim(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(db, 'DATABASE_PATH', os.path.join(directory, 'test.db')):
                db.init_db()
                app = app_module.app
                with patch.dict(app.config, TESTING=True, UPLOAD_FOLDER=directory):
                    with app.app_context():
                        admin_id = db.query_db("SELECT user_id FROM users WHERE role='admin'", one=True)['user_id']
                        item_id = db.execute_db("INSERT INTO items (user_id,title,description,category,location,incident_date,item_type) VALUES (?, 'Workflow test wallet', 'Blue wallet', 'Other', 'Library', '2026-01-01', 'Lost')", (admin_id,))
                    client = app.test_client()
                    self.assertNotIn(b'Workflow test wallet', client.get('/items/lost').data)
                    self.assertEqual(client.get(f'/items/{item_id}').status_code, 404)
                    with client.session_transaction() as session:
                        session['user_id'] = admin_id
                        session['role'] = 'admin'

                    def dashboard_stats():
                        with patch('routes.admin.render_template', return_value='') as render:
                            self.assertEqual(client.get('/admin/dashboard').status_code, 200)
                            return render.call_args.kwargs['stats']

                    initial_stats = dashboard_stats()
                    dashboard = client.get('/admin/dashboard')
                    self.assertIn(b'>View</a>', dashboard.data)
                    self.assertNotIn(b'>Verify</button>', dashboard.data)
                    self.assertIn(b'>Verify Listing</button>', client.get(f'/admin/items/{item_id}').data)
                    self.assertNotIn(b'>File Claim</a>', dashboard.data)
                    self.assertEqual(client.get(f'/admin/reports/{item_id}/claim').status_code, 302)
                    client.post(f'/admin/reports/{item_id}/verify', data={'decision': 'Approved'})
                    self.assertEqual(dashboard_stats(), {
                        'awaiting_handover': initial_stats['awaiting_handover'] + 1,
                        'returned': initial_stats['returned'],
                    })
                    self.assertIn(b'Workflow test wallet', client.get('/items/lost').data)
                    with app.app_context():
                        db.execute_db('UPDATE items SET item_code = ? WHERE item_id = ?', ('AB12CD', item_id))
                    for query in ('wallet', 'WORKFLOW', 'ab12cd', '12c'):
                        results = client.get('/admin/reports', query_string={'type': 'All', 'q': query})
                        self.assertEqual(results.status_code, 200)
                        self.assertIn(b'Workflow test wallet', results.data)
                    for query in ('missing item', '%', "' OR 1=1 --"):
                        results = client.get('/admin/reports', query_string={'type': 'All', 'q': query})
                        self.assertNotIn(b'Workflow test wallet', results.data)
                        self.assertIn(b'No matching items', results.data)
                    self.assertNotIn(b'Workflow test wallet', client.get('/admin/reports?type=Found&q=wallet').data)
                    self.assertNotIn(b'Workflow test wallet', client.get('/admin/reports?type=All&status=Pending&q=wallet').data)
                    self.assertIn(b'>File Claim</a>', client.get('/admin/dashboard').data)
                    self.assertEqual(client.get('/admin/reports?type=Lost').status_code, 200)
                    form = client.get(f'/admin/reports/{item_id}/claim')
                    self.assertIn(b'id="claim_date"', form.data)
                    self.assertIn(b'id="claim_time"', form.data)
                    self.assertIn(b'name="phone"', form.data)
                    self.assertIn(b'name="email"', form.data)
                    client.post(f'/admin/reports/{item_id}/claim', data={'name': 'Test Owner', 'usn': '1cs001', 'department': 'Computer Science'})
                    with app.app_context():
                        self.assertIsNone(db.query_db('SELECT * FROM lost_item_claims', one=True))
                    self.assertEqual(dashboard_stats()['returned'], initial_stats['returned'])
                    claim_data = {'name': 'Test Owner', 'usn': '1cs001', 'department': 'Computer Science', 'phone': '9876543212', 'email': 'owner@example.com'}
                    for invalid_contact in ({'phone': ''}, {'phone': 'bad'}, {'email': ''}, {'email': 'bad'}):
                        invalid_data = dict(claim_data, **invalid_contact)
                        invalid_data['photo'] = (io.BytesIO(b'test-image'), 'photo.png')
                        self.assertEqual(client.post(f'/admin/reports/{item_id}/claim', data=invalid_data, content_type='multipart/form-data').status_code, 200)
                        with app.app_context():
                            self.assertIsNone(db.query_db('SELECT * FROM lost_item_claims', one=True))
                    response = client.post(f'/admin/reports/{item_id}/claim', data={**claim_data, 'photo': (io.BytesIO(b'test-image'), 'photo.png')}, content_type='multipart/form-data')
                    self.assertEqual(response.status_code, 302)
                    expected_stats = {
                        'awaiting_handover': initial_stats['awaiting_handover'],
                        'returned': initial_stats['returned'] + 1,
                    }
                    self.assertEqual(dashboard_stats(), expected_stats)
                    # Refreshes must not increment a counter again.
                    self.assertEqual(dashboard_stats(), expected_stats)
                    with app.app_context():
                        claim = db.query_db('SELECT * FROM lost_item_claims', one=True)
                        self.assertEqual(claim['usn'], '1CS001')
                        self.assertEqual(claim['phone'], claim_data['phone'])
                        self.assertEqual(claim['email'], claim_data['email'])
                        self.assertTrue(claim['filed_at'])
                        self.assertTrue(os.path.isfile(os.path.join(directory, claim['photo_filename'])))
                    self.assertIn(b'Test Owner', client.get(f'/admin/items/{item_id}').data)
                    self.assertIn(b'9876543212', client.get(f'/admin/items/{item_id}').data)
                    self.assertIn(b'owner@example.com', client.get(f'/admin/items/{item_id}').data)
                    self.assertNotIn(b'Workflow test wallet', client.get('/items/lost').data)
                    self.assertIn(b'Workflow test wallet', client.get('/items/found').data)
                    self.assertNotIn(b'Workflow test wallet', client.get('/admin/dashboard').data)
                    self.assertIn(b'Workflow test wallet', client.get('/admin/reports?type=Found').data)
                    self.assertNotIn(b'Workflow test wallet', client.get('/admin/reports?type=Lost').data)
                    client.get('/auth/logout')
                    with client.session_transaction() as session:
                        session.clear()
                    details = client.get(f'/items/{item_id}')
                    self.assertIn(b'Claim Information', details.data)
                    self.assertIn(b'Test Owner', details.data)
                    self.assertIn(b'1CS001', details.data)
                    self.assertIn(b'Computer Science', details.data)
                    self.assertIn(b'9876543212', details.data)
                    self.assertIn(b'owner@example.com', details.data)
                    self.assertIn(claim['photo_filename'].encode(), details.data)
                    self.assertNotIn(b'Is this yours?', details.data)
                    self.assertEqual(client.get(f'/admin/reports/{item_id}/claim').status_code, 302)


if __name__ == '__main__':
    unittest.main()
