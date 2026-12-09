import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import app as app_module
import utils.database as db


class ItemCodeTests(unittest.TestCase):
    def test_backfill_collision_retry_and_persistence(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(db, 'DATABASE_PATH', os.path.join(directory, 'test.db')):
                db.init_db()
                with app_module.app.app_context():
                    user = db.query_db('SELECT user_id FROM users LIMIT 1', one=True)['user_id']
                    fields = (user, 'Code test', 'Description', 'Other', 'Library', '2026-01-01')
                    legacy_id = db.execute_db("INSERT INTO items (user_id,title,description,category,location,incident_date,item_type) VALUES (?,?,?,?,?,?,'Lost')", fields)
                db.init_db()
                with app_module.app.app_context():
                    legacy = db.query_db('SELECT item_code FROM items WHERE item_id=?', (legacy_id,), one=True)['item_code']
                    self.assertRegex(legacy, r'^[A-Z0-9]{6}$')
                    self.assertTrue(any(c.isalpha() for c in legacy))
                    self.assertTrue(any(c.isdigit() for c in legacy))
                    sql = "INSERT INTO items (user_id,title,description,category,location,incident_date,item_type,item_code) VALUES (?,?,?,?,?,?,'Found',?)"
                    with patch.object(db, '_new_item_code', side_effect=[legacy, 'AB12CD']):
                        new_id = db.insert_item(sql, fields)
                    self.assertEqual(db.query_db('SELECT item_code FROM items WHERE item_id=?', (new_id,), one=True)['item_code'], 'AB12CD')
                    with self.assertRaises(sqlite3.IntegrityError):
                        db.execute_db('UPDATE items SET item_code=? WHERE item_id=?', (legacy, new_id))
                db.init_db()
                with app_module.app.app_context():
                    self.assertEqual(db.query_db('SELECT item_code FROM items WHERE item_id=?', (legacy_id,), one=True)['item_code'], legacy)


if __name__ == '__main__':
    unittest.main()
