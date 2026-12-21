import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from factory.pipeline import recover_interrupted, tick
from factory.state import Store


class WaitingStateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Store(self.root)
        self.store.add('candidate', {})
        self.store.finish(self.store.begin('candidate')['id'], {'status': 'done'})

    def test_a_budget_hold_is_recorded_as_waiting_not_running(self):
        attempt = self.store.begin('candidate')
        self.store.finish(attempt['id'], {'status': 'waiting', 'reason': 'held', 'delay': 3600})
        rows = self.store.attempts('candidate')
        self.assertEqual('waiting', rows[-1]['status'])

    def test_begin_resumes_the_same_waiting_attempt(self):
        attempt = self.store.begin('candidate')
        self.store.finish(attempt['id'], {'status': 'waiting', 'reason': 'held', 'delay': 3600})
        resumed = self.store.begin('candidate')
        self.assertEqual(attempt['id'], resumed['id'])
        self.assertEqual('running', self.store.attempts('candidate')[-1]['status'])

    def test_recovery_leaves_waiting_attempts_alone(self):
        attempt = self.store.begin('candidate')
        self.store.finish(attempt['id'], {'status': 'waiting', 'reason': 'held', 'delay': 3600})
        with sqlite3.connect(self.root / '.factory/pipeline.sqlite3') as db:
            db.execute('UPDATE attempts SET started=? WHERE id=?', (time.time() - 7200, attempt['id']))
        self.assertEqual(0, recover_interrupted(self.store))
        self.assertEqual('build', self.store.get('candidate')['stage'])

    def test_a_held_gate_starts_no_attempt(self):
        class Driver:
            def execute(self, *args, **kwargs):
                raise AssertionError('must not run')

        before = len(self.store.attempts('candidate'))
        result = tick(self.root, Driver(), gate=lambda: (False, 'budget held'))
        self.assertEqual('waiting', result['status'])
        self.assertEqual(before, len(self.store.attempts('candidate')))


if __name__ == '__main__':
    unittest.main()
