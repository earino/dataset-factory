import json
from pathlib import Path
import unittest

from factory import construction, task_prompts
from factory.model_tasks import TaskFailure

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
        normalized = construction.check_build_inputs(q)
        self.assertEqual(['response_datetime'], normalized['carry_columns'])
        self.assertEqual([], q['carry_columns'])
        q['post_hoc_columns'].append('response_datetime')
        with self.assertRaisesRegex(TaskFailure, 'answer_source_absent.*response_datetime'):
            construction.check_build_inputs(q)
        q['post_hoc_columns'].pop()
        q['carry_columns'] = ['response_datetime', 'response_time']
        with self.assertRaisesRegex(TaskFailure, 'answer_source_absent.*response_time'):
            construction.check_build_inputs(q)
        q['carry_columns'].pop()
        q['timing']['features']['published_days_after_period_end'] = 1
        with self.assertRaisesRegex(TaskFailure, 'features_available_at_instant'):
            construction.check_build_inputs(q)

    def test_cardinality_is_observed_but_cannot_authorize_headers(self):
        gate = construction._declaration_gate()
        q = self.quality
        q.pop('high_cardinality_columns')
        columns = {s: gate.read_columns(FIXTURE / f) for s, f in q['splits'].items()}
        report = gate.Report(FIXTURE)
        gate.check_leakage(FIXTURE, q, report, columns)
        self.assertTrue(report.ok, report.failed_checks)
        observed = next(r for r in report.results if r['check'] == 'leakage.no_single_column_determines_the_target')
        self.assertIn('response_datetime', {r['column'] for r in observed['evidence']['high_cardinality_levels']})
        q['carry_columns'] = []
        q['high_cardinality_columns'] = ['response_datetime']
        report = gate.Report(FIXTURE)
        gate.check_leakage(FIXTURE, q, report, columns)
        self.assertIn('leakage.declared_columns', report.failed_checks)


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
