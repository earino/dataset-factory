import tempfile
import unittest
from pathlib import Path

from factory.engine import seed
from factory.state import Store


class SeedTests(unittest.TestCase):
    def test_backlog_limits_new_discovery_but_preserves_existing_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root)
            for name in ('build-a', 'build-b', 'build-c'):
                store.add(name, {})
                store.finish(store.begin(name)['id'], {'status': 'done'})   # discover -> build
            seed(root, {'max_pending_candidates': 2})
            stages = [c['stage'] for c in store.listing()]
            self.assertEqual(0, stages.count('discover'))
            self.assertEqual(3, stages.count('build'))
            store.add('existing', {})
            self.assertFalse(any(c['stage'] == 'discover' for c in store.eligible(max_pending=2)))
            self.assertEqual('discover', store.get('existing')['stage'])
            self.assertEqual(1, len(store.eligible(limit=1)))
            for name in ('build-a', 'build-b'):
                store.finish(store.begin(name)['id'], {'status': 'defer'})
            self.assertTrue(any(c['stage'] == 'discover' for c in store.eligible(max_pending=2)))


if __name__ == '__main__':
    unittest.main()
