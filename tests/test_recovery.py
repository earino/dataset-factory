import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from factory.pipeline import recover_interrupted
from factory.state import Store


class RecoveryTests(unittest.TestCase):
    def test_an_old_running_attempt_is_closed_and_its_candidate_deferred(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root)
            store.add('candidate', {})
            store.finish(store.begin('candidate')['id'], {'status': 'done'})
            attempt = store.begin('candidate')
            with sqlite3.connect(root / '.factory/pipeline.sqlite3') as db:
                db.execute('UPDATE attempts SET started=? WHERE id=?', (time.time() - 3600, attempt['id']))
            self.assertEqual(1, recover_interrupted(store))
            candidate = store.get('candidate')
            self.assertEqual('deferred', candidate['stage'])
            self.assertIn('Interrupted', candidate['reason'])

    def test_a_recent_attempt_is_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            store.add('candidate', {})
            store.finish(store.begin('candidate')['id'], {'status': 'done'})
            store.begin('candidate')
            self.assertEqual(0, recover_interrupted(store))


if __name__ == '__main__':
    unittest.main()
