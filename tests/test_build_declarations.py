import json
from pathlib import Path
import shutil
import tempfile
import unittest

from factory import construction, task_prompts
from factory.model_tasks import TaskFailure
from workers import dataset_run

FIXTURE = Path(__file__).resolve().parents[1] / 'skills/dataset-qualification/fixtures/corrected'


class BuildDeclarations(unittest.TestCase):
    def setUp(self):
        self.quality = json.loads((FIXTURE / 'quality.json').read_text())

    def test_prompt_paths_and_thresholds(self):
        prompt = task_prompts.construction({}, self.quality)
        gate = construction._declaration_gate()
        for key in ('quality.vintage', 'quality.selection', 'quality.contract.limitations'):
            self.assertNotIn(key, prompt)
        for key in ('quality.evaluation_contract', 'outcome_conditioned', 'carry_columns',
                    f'at least {gate.MIN_EVAL_POSITIVES} positives',
                    f'at least {gate.MIN_DISTINCT_EVENTS} distinct'):
            self.assertIn(key, prompt)

    def test_preflight_before_new_bundle_only(self):
        q = self.quality
        construction.check_build_inputs(q)
        q['carry_columns'] = []
        with self.assertRaisesRegex(TaskFailure, 'declared_columns.*response_datetime'):
            construction.check_build_inputs(q)
        q['carry_columns'] = ['response_datetime', 'response_time']
        with self.assertRaisesRegex(TaskFailure, 'answer_source_absent.*response_time'):
            construction.check_build_inputs(q)
        q['carry_columns'].pop()
        q['timing']['features']['published_days_after_period_end'] = 1
        with self.assertRaisesRegex(TaskFailure, 'features_available_at_instant'):
            construction.check_build_inputs(q)

    def test_worker_measures_only_declared_inputs(self):
        gate = construction._declaration_gate()
        source = {'dataset_id': 'test', 'task': {'question': 'test', 'split_policy': 'fixed'}}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'extract'
            shutil.copytree(FIXTURE, root)
            q = self.quality
            q.pop('high_cardinality_columns')
            result = dataset_run.finalize(root, {'quality': q}, source, gate=gate)
            self.assertIn('response_datetime', result['high_cardinality_columns'])
            self.assertNotIn('high_cardinality_columns', q)
            q['carry_columns'] = []
            q['high_cardinality_columns'] = ['response_datetime']
            result = dataset_run.finalize(root, {'quality': q}, source, gate=gate)
            columns = {s: gate.read_columns(root / f) for s, f in result['splits'].items()}
            report = gate.Report(root)
            gate.check_leakage(root, result, report, columns)
            self.assertIn('leakage.declared_columns', report.failed_checks)
            self.assertIn('leakage.high_cardinality_declared', report.failed_checks)


class Cohort(unittest.TestCase):
    def test_waits_resumes_retries_and_cutoff(self):
        from contextlib import closing
        import runpy
        import sqlite3
        measure = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'scripts/build-cohort.py'))['measure']
        with closing(sqlite3.connect(':memory:')) as db:
            db.execute('CREATE TABLE attempts(stage,ordinal,status)')
            db.executemany('INSERT INTO attempts VALUES (?,?,?)',
                           [('build', 1, 'waiting'), ('evaluate', 1, 'done'),
                            ('build', 1, 'waiting'), ('build', 1, 'retry')] +
                           [('build', 2, 'done')] * 48 + [('build', 1, 'done')])
            self.assertIsNone(measure(db, 1)['first_success_rate'])
            db.execute("UPDATE attempts SET status='done' WHERE rowid=3")
            result = measure(db, 1)
            self.assertEqual((50, 2, .5), (result['builds'], result['first_attempts'], result['first_success_rate']))
