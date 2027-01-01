import copy
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from unittest.mock import patch

from factory import automatic_publication, construction, worker
from factory.common import FactoryError, read_json, write_json
from workers import dataset_package, dataset_run, executor, get_dataset, release_publish, source_io

ROOT = Path(__file__).resolve().parents[1]


class Response(io.BytesIO):
    url = 'https://publisher.example/data.csv'


class RewriteWorkerTests(unittest.TestCase):
    def test_private_runner_copy_uses_feature_list_and_source_calendar(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp)/'source.csv', Path(tmp)/'runner.csv'
            src.write_text('id,day,zone,extra,label\n1,20190102,001,90,0\n2,2020-12-31T23:00:00-05:00,002,99,1\n')
            q = dict(features=['zone'], time_column='day', target='label', id_columns=['id'],
                     carry_columns=['day', 'extra'])
            years, keys = dataset_run.runner_input(src, dst, q, ['zone'])
            self.assertEqual('zone,label\n001,0\n002,1\n', dst.read_text())
            self.assertEqual([2019, 2020], years)
            self.assertEqual([('001', 1), ('002', 12)], keys)
            with self.assertRaisesRegex(ValueError, 'declared features'):
                dataset_run.runner_input(src, dst, q, ['extra'])

    def test_calendar_skips_all_unseen_and_counts_partial_fallback(self):
        reference = dataset_run.calendar_reference
        self.assertEqual((None, 1), reference(['a'], ['b'], [1], .2))
        self.assertEqual(([.5, .2], 1), reference(['a', 'a'], ['a', 'b'], [0, 1], .2))

    def test_persistence_missing_history_keeps_rows_and_uses_training_prior(self):
        predictions, details = dataset_run.persistence_predictions(
            [None, 2., 6., float('nan')], [None, 0., 4., 10., float('nan')], .25, -1)
        self.assertEqual([.25, 1., .5, 0., .25], predictions)
        self.assertEqual(2, details['prior_fallback_rows'])
        self.assertEqual(2, details['training_missing_rows'])
        self.assertEqual((2., 6.), (details['training_min'], details['training_max']))
        self.assertFalse(details['uninformative_training_range'])

    def test_persistence_absent_or_constant_training_history_is_explicitly_uninformative(self):
        for training in ([None, float('nan')], [3., None, 3.]):
            with self.subTest(training=training):
                predictions, details = dataset_run.persistence_predictions(training, [None, 1., 8.], .75, -1)
                self.assertEqual([.75, .75, .75], predictions)
                self.assertEqual(3, details['prior_fallback_rows'])
                self.assertTrue(details['uninformative_training_range'])

    def test_persistence_invalid_values_do_not_become_missing_history(self):
        for bad in ('not a concentration', float('inf'), -float('inf')):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    dataset_run.persistence_predictions([0., 1.], [bad], .5)

    def test_finalize_counts_agree_with_existing_gate_for_long_event_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            extract = Path(tmp) / 'extract'
            shutil.copytree(ROOT / 'skills/dataset-qualification/fixtures/corrected', extract)
            quality = read_json(extract / 'quality.json')
            quality['event_key_column'] = 'incident_number'
            quality = dataset_run.finalize(extract, {'quality': quality},
                {'dataset_id': 'counter-fixture', 'task': {'question': 'fixture', 'split_policy': 'fixture'}})
            spec = importlib.util.spec_from_file_location('counter_gate',
                ROOT / 'skills/dataset-qualification/scripts/qualify_dataset.py')
            gate = importlib.util.module_from_spec(spec); spec.loader.exec_module(gate)
            columns = {name: gate.read_columns(extract / path) for name, path in quality['splits'].items()}
            report = gate.Report(extract); gate.check_splits(quality, report, columns)
            check = next(r for r in report.results if r['check'] == 'splits.distinct_events_match_rows')
            self.assertTrue(check['ok'], check)
            self.assertLess(quality['positive_events']['eval']['distinct_events'],
                            quality['positive_events']['eval']['positives'])

    def test_declared_target_mismatch_reports_headers_before_measurement(self):
        with tempfile.TemporaryDirectory() as tmp:
            extract = Path(tmp)
            (extract / 'public').mkdir()
            (extract / 'public/train.csv').write_text('id,target\na,1\n')
            with self.assertRaisesRegex(ValueError, "train: declared columns .*ksi.*CSV headers .*target"):
                dataset_run.finalize(extract, {'quality': {'target': 'ksi', 'event_key_column': 'id'}},
                                     {'dataset_id': 'schema-mismatch'})
            self.assertFalse((extract / 'quality.json').exists())
            self.assertFalse((extract / 'meta.json').exists())

    def test_host_outcome_has_explicit_exit_status_without_changing_os_status(self):
        self.assertEqual(0, executor.operation_status({'status': 'succeeded'})['exit_code'])
        self.assertEqual(1, executor.operation_status({'status': 'failed'})['exit_code'])
        self.assertEqual(137, executor.operation_status({'status': 'failed', 'exit_code': 137})['exit_code'])

    def test_source_transport_retry_preserves_exact_bytes_and_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(source_io.urllib.request, 'urlopen', side_effect=[
                    urllib.error.HTTPError('https://publisher.example', 503, 'temporary', {}, None), Response(b'a,b\n1,2\n')]), \
                    patch.object(source_io.time, 'sleep'):
                path = source_io.fetch('https://publisher.example/data.csv', tmp, 'source.csv')
            lock = read_json(Path(tmp) / 'sources.json')
            self.assertEqual(2, lock['source.csv']['transport_attempts'])
            self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), lock['source.csv']['sha256'])
            with patch.object(source_io.urllib.request, 'urlopen', side_effect=AssertionError('must replay cached bytes')):
                self.assertEqual(path, source_io.fetch('https://publisher.example/data.csv', tmp, 'source.csv'))
            path.write_text('changed')
            with self.assertRaisesRegex(ValueError, 'Cached source changed'):
                source_io.fetch('https://publisher.example/data.csv', tmp, 'source.csv')

    def test_package_and_public_consumer_share_exact_manifest_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); out = root / 'output'; out.mkdir()
            workspace = root / 'workspace'; workspace.mkdir()
            cache = root / 'raw'; cache.mkdir()
            extract = out / 'extract'
            shutil.copytree(ROOT / 'skills/dataset-qualification/fixtures/corrected', extract)
            quality = read_json(extract / 'quality.json')
            source = {'dataset_id': 'unit-fixture', 'title': 'Software fixture, not a real dataset',
                      'source': {'publisher': 'Software fixture', 'license': 'CC0-1.0',
                        'metadata_url': 'https://example.invalid/api/views/abcd-1234.json',
                        'documentation_url': 'https://example.invalid/doc',
                        'urls': ['https://example.invalid/api/views/abcd-1234/rows.csv'],
                        'attribution': 'Unit fixture', 'redistribution': True},
                      'task': {'question': 'Software fixture', 'prediction_time': 'Synthetic',
                               'split_policy': 'Synthetic fixed windows'}, 'limitations': ['Synthetic test only']}
            from factory import terms_capture
            raw = json.dumps({'id':'abcd-1234', 'licenseId':'CC0-1.0', 'license':{
                'name':'CC0', 'termsLink':'https://creativecommons.org/publicdomain/zero/1.0/'}}).encode()
            with patch.object(terms_capture, 'fetch', return_value=raw):
                self.assertEqual('ready', terms_capture.decide(root, source['source'])[0])
            descriptor = {'quality': quality, 'references': {}}
            dataset_run.finalize(extract, descriptor, source)
            gate = ROOT / 'skills/dataset-qualification/scripts/qualify_dataset.py'
            result = subprocess.run([sys.executable, str(gate), str(extract), '--record-battery', '--json',
                                     '--report', str(out / 'qualification.json')], capture_output=True, text=True)
            self.assertEqual(0, result.returncode, result.stdout[-3000:] + result.stderr)
            write_json(out / 'evaluation.json', {'protocol': 'Synthetic software test only',
                       'metrics': {}, 'limitations': ['No empirical measurement']})
            for name in dataset_package.REPRODUCTION:
                (workspace / name).write_text('# Unit fixture content\n')
            shutil.copyfile(ROOT / 'workers/get_dataset.py', workspace / 'get_dataset.py')
            (cache / 'raw.csv').write_text('raw,fixture\n1,2\n')
            write_json(cache / 'sources.json', {'raw.csv': {'url':source['source']['urls'][0], 'sha256': source_io.sha(cache / 'raw.csv')}})
            dataset_package.package(workspace, out, cache, source, descriptor)
            manifest = read_json(out / 'MANIFEST.json')
            # Exercise the real qualification receipt boundary used by automatic
            # publishing, with only the remote transport replaced.
            report = read_json(out / 'qualification.json')
            data = {'source': source, 'job': {'id': 'fixture-build'},
                    'review': {'verdict': 'accept', 'findings': []},
                    'evidence': {'MANIFEST.json': manifest, 'qualification.json': report,
                                 'LICENSE-EVIDENCE.json': read_json(out / 'LICENSE-EVIDENCE.json')}}
            record = {'status': 'deleted', 'job': {'id': 'fixture-build'},
                      'result': {'exit_code': 0, 'release_id': 1}, 'staging_repo': 'owner/staging'}
            raw = {'assets': [{'file': 'output/' + str(p.relative_to(out)), 'offset': 0,
                              'size': p.stat().st_size, 'sha256': source_io.sha(p), 'id': i + 1}
                             for i, p in enumerate(out.rglob('*')) if p.is_file()]}
            def collect(root, record, logical, api):
                dest = root / '.factory/fixture-build' / logical
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(out / logical.removeprefix('output/'), dest)
            with patch.object(worker, 'load_record', return_value=record), \
                    patch.object(worker, 'verify_preserved_report'), \
                    patch.object(automatic_publication.worker_artifacts, 'collect_small', side_effect=collect), \
                    patch.object(automatic_publication.worker_artifacts, 'manifest', return_value=raw):
                spec = automatic_publication.publication_spec(root, {'publication': {
                    'github_owner': 'owner', 'hf_owner': 'owner', 'repo_prefix': 'factory-'}}, data, None)
            self.assertEqual('owner/factory-unit-fixture', spec['github_repo'])
            changed = copy.deepcopy(data)
            changed['evidence']['MANIFEST.json']['source']['attribution'] = 'Changed'
            with self.assertRaisesRegex(FactoryError, 'Release rights'):
                automatic_publication.publication_spec(root, {}, changed, None)
            changed = copy.deepcopy(data)
            changed['evidence']['LICENSE-EVIDENCE.json']['approval'] = 'wrong'
            with self.assertRaisesRegex(FactoryError, 'Release rights'):
                automatic_publication.publication_spec(root, {}, changed, None)
            with tempfile.TemporaryDirectory() as altered:
                rejected = Path(altered)
                shutil.copyfile(out / 'qualification.json', rejected / 'qualification.json')
                changed = copy.deepcopy(source)
                changed['source']['urls'] = ['https://other.invalid/example']
                with self.assertRaisesRegex(ValueError, 'outside the licensed dataset'):
                    dataset_package.package(workspace, rejected, cache, changed, descriptor)
            verification = subprocess.run([sys.executable, str(out / 'verify_dataset.py')], capture_output=True, text=True)
            self.assertEqual(0, verification.returncode, verification.stderr)
            by_asset = {entry['asset_name']: (out / name).read_bytes() for name, entry in manifest['assets'].items()}
            by_asset['MANIFEST.json'] = (out / 'MANIFEST.json').read_bytes()
            def public_open(request, timeout):
                self.assertNotIn('Authorization', request.headers)
                response = Response(by_asset[request.full_url.rsplit('/', 1)[1]])
                response.url = request.full_url
                return response
            with patch.object(get_dataset.urllib.request, 'urlopen', side_effect=public_open):
                loaded = get_dataset.retrieve('owner/unit-fixture', manifest['version'], root / 'consumer', 'github')
            self.assertEqual(manifest, loaded)
            subprocess.run([sys.executable, str(root / 'consumer/verify_dataset.py')], check=True, capture_output=True)
            by_asset[manifest['assets']['extract/public/train.csv']['asset_name']] = b'corrupt'
            with patch.object(get_dataset.urllib.request, 'urlopen', side_effect=public_open), self.assertRaises(ValueError):
                get_dataset.retrieve('owner/unit-fixture', manifest['version'], root / 'corrupt-consumer', 'github')

    def test_release_policy_rejects_unsafe_or_incomplete_spec_before_cloud(self):
        with self.assertRaises(ValueError):
            release_publish.validate({'policy': 'unapproved'})
        spec = {'policy': 'FACTORY-REWRITE-2026-11-08', 'source_repo': 'owner/staging',
                'github_repo': 'owner/factory-test', 'hf_repo': 'owner/factory-test',
                'dataset': 'test', 'artifact_version': 'a' * 64, 'version': 'v-' + 'b' * 16,
                'assets': [{'path': '../escape', 'target_name': 'data', 'source_asset_id': 1,
                            'size': 1, 'sha256': 'c' * 64}]}
        with self.assertRaisesRegex(ValueError, 'Invalid release asset'):
            release_publish.validate(spec)


if __name__ == '__main__':
    unittest.main()
