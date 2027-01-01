import tempfile
import unittest
from pathlib import Path

from factory.state import Store


class BuildOrderTests(unittest.TestCase):
    def test_started_builds_are_finished_before_fresh_ones(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            for name in ('fresh', 'started'):
                store.add(name, {})
                store.finish(store.begin(name)['id'], {'status': 'done'})   # discover -> build
            for _ in range(2):
                attempt = store.begin('started')
                store.finish(attempt['id'], {'status': 'retry', 'reason': 'x', 'delay': 0},
                             max_attempts=8, max_stage_attempts=8)
            self.assertEqual(['started', 'fresh'], [c['id'] for c in store.eligible()])

    def test_ready_work_still_outranks_builds(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            store.add('ready', {})
            for _ in range(2):
                store.finish(store.begin('ready')['id'], {'status': 'done'})   # -> evaluate? no: 2 dones -> evaluate
            store.add('build', {})
            store.finish(store.begin('build')['id'], {'status': 'done'})
            for _ in range(3):
                attempt = store.begin('build')
                store.finish(attempt['id'], {'status': 'retry', 'reason': 'x', 'delay': 0},
                             max_attempts=8, max_stage_attempts=8)
            self.assertEqual('ready', store.eligible()[0]['id'])


if __name__ == '__main__':
    unittest.main()
