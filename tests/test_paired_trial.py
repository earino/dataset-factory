import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from factory import paired_trial as trial
from factory.common import FactoryError, write_json
from factory.state import Store


class Paired(unittest.TestCase):
    def test_locked_pairs_and_no_live_queue_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_json(root / 'config/local.json', {'max_workers': 1, 'pipeline_enabled': True})
            write_json(root / 'config/pipeline.json', {'model': {}})
            plan = trial.plan(root)
            self.assertEqual(plan, trial.plan(root))
            for i in range(5):
                self.assertEqual({trial.OLD, trial.NEW}, {t['commit'] for t in plan if t['index'] == i})
            with patch('factory.model_tasks.ModelTasks.run', return_value={'verdict': 'defer'}) as model:
                trial.run(root)
                trial.run(root)
                self.assertEqual(10, model.call_count)
                for i, call in enumerate(model.call_args_list):
                    self.assertIn(trial.SOURCES[i//2], call.args[1])
            self.assertEqual([], trial.report(root))
            self.assertEqual(10, len(trial.report(root, True)))
            self.assertEqual([], Store(root).listing())

    def test_pinned_workers_and_publication_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_json(root / 'config/local.json', {})
            spec = dict(dataset='d', version='v', artifact_version='a', source_repo='r', source_release=1)
            for commit in [trial.OLD, trial.NEW]:
                driver = trial.driver(root, {'model': {}}, dict(commit=commit, index=0, id='pair-id'))
                terms = driver.discover.__globals__['terms_capture']
                self.assertEqual(commit == trial.NEW, hasattr(terms, 'decide'))
                self.assertEqual(commit == trial.OLD, hasattr(terms, 'capture'))
                construction = driver.build.__globals__['construction']
                construction.shutil.copyfile(root/'workers/dataset_run.py', root/'runner.py')
                self.assertEqual((root/'runner.py').read_bytes(), trial.pinned(commit, 'workers/dataset_run.py'))
                with patch('factory.automatic_publication.publish') as public, patch('factory.worker.github'), \
                        patch('factory.automatic_publication.publication_spec', return_value=spec):
                    data = {'construction': {}}
                    with self.assertRaises(FactoryError):
                        driver.publish({}, {'id':'rw-job'}, data, lambda _: None)
                    driver.publish({}, {'id':'pv-job'}, data, lambda _: None)
                    self.assertEqual(spec, data['private_receipt'])
                    public.assert_not_called()
