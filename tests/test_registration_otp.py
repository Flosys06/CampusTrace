import os
import tempfile
import time
import unittest
from unittest.mock import patch

import app as app_module
import utils.database as db_module
import routes.auth as auth_module


class RegistrationOTPTests(unittest.TestCase):
    def setUp(self):
        self.db_fd, self.db_path = tempfile.mkstemp(suffix='.db')
        self.orig_db_path = db_module.DATABASE_PATH
        db_module.DATABASE_PATH = self.db_path
        db_module.init_db()

        app_module.app.config['TESTING'] = True
        self.client = app_module.app.test_client()

        self.sent_emails = []

        self.email_patch = patch.object(
            auth_module,
            'send_email_otp',
            side_effect=lambda to, code: self.sent_emails.append((to, code)),
        )
        self.validate_email_patch = patch.object(
            auth_module,
            'validate_email',
            side_effect=lambda e: (True, (e or '').strip().lower()),
        )
        self.email_patch.start()
        self.validate_email_patch.start()

    def tearDown(self):
        self.email_patch.stop()
        self.validate_email_patch.stop()
        db_module.DATABASE_PATH = self.orig_db_path
        os.close(self.db_fd)
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def _register_payload(self, **overrides):
        data = {
            'name': 'Test Student',
            'email': 'student1@college.edu',
            'phone': '9820112345',
            'student_id': '1RV22CS001',
            'department': 'Computer Science',
            'password': 'Password123!',
            'confirm_password': 'Password123!',
        }
        data.update(overrides)
        return data

    def test_blocked_until_email_verified_and_no_plaintext_secrets(self):
        resp = self.client.post('/auth/register', data=self._register_payload(), follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(self.sent_emails), 1)

        email_otp = self.sent_emails[0][1]

        with app_module.app.app_context():
            user = db_module.query_db("SELECT * FROM users WHERE email = ?", ('student1@college.edu',), one=True)
            self.assertIsNone(user)

            pending = db_module.query_db("SELECT * FROM pending_registrations WHERE email = ?", ('student1@college.edu',), one=True)
            self.assertIsNotNone(pending)
            self.assertNotEqual(pending['password_hash'], 'Password123!')
            self.assertNotEqual(pending['email_otp_hash'], email_otp)

        # Wrong OTP does not create account
        wrong_otp = '000000' if email_otp != '000000' else '111111'
        resp = self.client.post('/auth/register/verify', data={'email_otp': wrong_otp}, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        with app_module.app.app_context():
            user = db_module.query_db("SELECT * FROM users WHERE email = ?", ('student1@college.edu',), one=True)
            self.assertIsNone(user)

        # Correct OTP creates account and removes pending row
        resp = self.client.post('/auth/register/verify', data={'email_otp': email_otp}, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        with app_module.app.app_context():
            user = db_module.query_db("SELECT * FROM users WHERE email = ?", ('student1@college.edu',), one=True)
            self.assertIsNotNone(user)
            pending = db_module.query_db("SELECT * FROM pending_registrations WHERE email = ?", ('student1@college.edu',), one=True)
            self.assertIsNone(pending)

    def test_expired_code_does_not_create_account_and_deletes_pending(self):
        self.client.post('/auth/register', data=self._register_payload(), follow_redirects=True)
        email_otp = self.sent_emails[0][1]

        with app_module.app.app_context():
            db_module.execute_db(
                "UPDATE pending_registrations SET expires_at = ? WHERE email = ?",
                (time.time() - 10, 'student1@college.edu'),
            )

        resp = self.client.post('/auth/register/verify', data={'email_otp': email_otp}, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b'expired', resp.data.lower())

        with app_module.app.app_context():
            user = db_module.query_db("SELECT * FROM users WHERE email = ?", ('student1@college.edu',), one=True)
            self.assertIsNone(user)
            pending = db_module.query_db("SELECT * FROM pending_registrations WHERE email = ?", ('student1@college.edu',), one=True)
            self.assertIsNone(pending)

    def test_attempt_limit_and_resend_cooldown(self):
        self.client.post('/auth/register', data=self._register_payload(), follow_redirects=True)
        email_otp = self.sent_emails[0][1]
        wrong_email = '000000' if email_otp != '000000' else '111111'

        for _ in range(5):
            self.client.post('/auth/register/verify', data={'email_otp': wrong_email})

        resp = self.client.post('/auth/register/verify', data={'email_otp': email_otp}, follow_redirects=True)
        self.assertIn(b'too many incorrect email code attempts', resp.data.lower())

        with app_module.app.app_context():
            user = db_module.query_db("SELECT * FROM users WHERE email = ?", ('student1@college.edu',), one=True)
            self.assertIsNone(user)

        resp = self.client.post('/auth/register/resend', follow_redirects=True)
        self.assertIn(b'please wait', resp.data.lower())
        self.assertEqual(len(self.sent_emails), 1)

        with app_module.app.app_context():
            db_module.execute_db(
                "UPDATE pending_registrations SET last_email_sent_at = ? WHERE email = ?",
                (time.time() - 65, 'student1@college.edu'),
            )

        self.client.post('/auth/register/resend', follow_redirects=True)
        self.assertEqual(len(self.sent_emails), 2)
        new_email_otp = self.sent_emails[1][1]

        self.client.post('/auth/register/verify', data={'email_otp': new_email_otp}, follow_redirects=True)
        with app_module.app.app_context():
            user = db_module.query_db("SELECT * FROM users WHERE email = ?", ('student1@college.edu',), one=True)
            self.assertIsNotNone(user)

    def test_unconfigured_smtp_shows_setup_error(self):
        self.email_patch.stop()
        try:
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop('SMTP_HOST', None)
                os.environ.pop('SMTP_FROM_EMAIL', None)
                os.environ.pop('SMTP_USERNAME', None)
                resp = self.client.post('/auth/register', data=self._register_payload(), follow_redirects=True)
                self.assertEqual(resp.status_code, 200)
                self.assertIn(b'email delivery is not configured', resp.data.lower())
                with app_module.app.app_context():
                    pending = db_module.query_db("SELECT * FROM pending_registrations", one=True)
                    self.assertIsNone(pending)
        finally:
            self.email_patch.start()


if __name__ == '__main__':
    unittest.main()
