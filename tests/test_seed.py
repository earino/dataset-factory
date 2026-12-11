import tempfile
import unittest
from pathlib import Path

from factory.engine import seed
from factory.state import Store


class SeedTests(unittest.TestCase):
    def test_build_backlog_does_not_stop_discovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root)
            for name in ('build-a', 'build-b', 'build-c'):
                store.add(name, {})
                store.finish(store.begin(name)['id'], {'status': 'done'})   # discover -> build
            seed(root, {'max_pending_candidates': 2})
            stages = [c['stage'] for c in store.listing()]
            self.assertEqual(2, stages.count('discover'))
            self.assertEqual(3, stages.count('build'))


if __name__ == '__main__':
    unittest.main()
