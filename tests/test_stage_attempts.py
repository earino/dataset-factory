import tempfile
import time
import unittest
from pathlib import Path

from factory.state import Store


class StageAttemptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Store(self.root)
        self.store.add('candidate', {})

    def advance_to_build(self):
        self.store.finish(self.store.begin('candidate')['id'], {'status': 'done'})

    def retry(self, scope, reason='failed'):
        attempt = self.store.begin('candidate')
        return self.store.finish(attempt['id'], {'status': 'retry', 'reason': reason,
                                                 'retry_scope': scope},
                                 max_attempts=100, max_stage_attempts=8)

    def test_total_attempts_across_scopes_stop_the_stage(self):
        self.advance_to_build()
        for i in range(7):
            self.assertEqual('build', self.retry('worker' if i % 2 else 'task')['stage'])
        self.assertEqual('deferred', self.retry('worker')['stage'])

    def test_revival_opens_a_fresh_attempt_window(self):
        self.advance_to_build()
        for i in range(8):
            self.retry('worker' if i % 2 else 'task')
        candidate = self.store.get('candidate')
        # The boundary must fall after the closed attempts (attempts record whole seconds).
        time.sleep(1.1)
        candidate['data']['revived_at'] = time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())
        import sqlite3, json
        with sqlite3.connect(self.root / '.factory/pipeline.sqlite3') as db:
            db.execute('UPDATE candidates SET stage=?,reason=?,next_run=0,data=? WHERE id=?',
                       ('build', '', json.dumps(candidate['data']), 'candidate'))
        self.assertEqual('build', self.retry('worker', 'new failure after revival')['stage'])


if __name__ == '__main__':
    unittest.main()
