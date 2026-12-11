import datetime
import json
import tempfile
import unittest
from pathlib import Path

from factory.worker_artifacts import collected_paths, prune_collected


class CollectedPruneTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / 'jobs').mkdir()
        (self.root / '.factory').mkdir()

    def job(self, name, status='deleted', deleted_days=10):
        output = self.root / '.factory' / name / 'output'
        output.mkdir(parents=True)
        (output / 'file.txt').write_text('x' * 100)
        (self.root / '.factory' / name / 'result.json').write_text('{}')
        deleted = (datetime.datetime.now(datetime.timezone.utc)
                   - datetime.timedelta(days=deleted_days)).isoformat()
        (self.root / 'jobs' / f'{name}.json').write_text(
            json.dumps({'status': status, 'deleted_at': deleted}))

    def test_old_deleted_outputs_are_pruned(self):
        self.job('rw-old', deleted_days=10)
        self.assertEqual(2, prune_collected(self.root))
        self.assertEqual([], list(collected_paths(self.root)))

    def test_recent_and_active_jobs_keep_their_outputs(self):
        self.job('rw-new', deleted_days=1)
        self.job('rw-active', status='running', deleted_days=10)
        self.assertEqual(0, prune_collected(self.root))
        self.assertEqual(4, len(list(collected_paths(self.root))))

    def test_missing_job_record_is_left_alone(self):
        output = self.root / '.factory' / 'unknown-job' / 'output'
        output.mkdir(parents=True)
        (output / 'file.txt').write_text('x')
        self.assertEqual(0, prune_collected(self.root))
        self.assertTrue((output / 'file.txt').is_file())


if __name__ == '__main__':
    unittest.main()
