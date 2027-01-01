import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from factory import terms_capture as rights
from factory.engine import Driver


class LicenseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = dict(metadata_url='https://city.test/api/views/abcd-1234.json',
                           documentation_url='https://city.test/doc', attribution='City',
                           urls=['https://city.test/api/views/abcd-1234/rows.csv?accessType=DOWNLOAD'])
        self.record = dict(id='abcd-1234', licenseId='PDDL', attribution='Exact credit',
                           license=dict(name='Open Data Commons Public Domain Dedication and License',
                                        termsLink='http://opendatacommons.org/licenses/pddl/1.0/'))

    def decision(self):
        with patch.object(rights, 'fetch', return_value=json.dumps(self.record).encode()):
            return rights.decide(self.root, self.source)[0]

    def test_one_capture_binds_credit_url_and_bytes(self):
        self.assertEqual('ready', self.decision())
        self.assertEqual('Exact credit', self.source['attribution'])
        self.assertEqual('PDDL-1.0', self.source['license_id'])
        self.assertTrue(rights.verified(self.root, self.source))
        for key in ('urls', 'license_id', 'attribution', 'terms_url', 'metadata_url'):
            self.assertFalse(rights.verified(self.root, {**self.source, key: 'changed'}))
        (self.root / '.factory/terms' / self.source['approval']).write_bytes(b'changed')
        self.assertFalse(rights.verified(self.root, self.source))

    def test_absent_closed_ambiguous_mismatch_and_transport_do_not_build(self):
        for code, verdict in [(None, 'skip'), ('other-closed', 'skip'), ('USGOV_WORKS', 'review'),
                              ('custom', 'review'), ('CC-BY-4.0', 'review')]:
            self.record['licenseId'] = code
            self.assertEqual(verdict, self.decision())
        self.record['licenseId'] = 'PDDL'
        for url in ['https://city.test/resource/wxyz-9876.csv','https://other.test/resource/abcd-1234.csv']:
            self.source['urls'] = [url]
            self.assertEqual('review', self.decision())
        with patch.object(rights, 'fetch', side_effect=TimeoutError):
            self.assertEqual('review', rights.decide(self.root, self.source)[0])
        self.assertFalse(rights.verified(self.root, self.source))

    def test_ckan_only_approved_resources(self):
        url = 'https://city.test/files/data.csv'
        self.source.update(metadata_url='https://city.test/api/3/action/package_show?id=311', urls=[url])
        record = dict(name='311', id='abc', license_id='odc-pddl', license_title='PDDL',
                      license_url='http://www.opendefinition.org/licenses/odc-pddl',
                      resources=[dict(url=url)])
        self.record = dict(success=True, result=record)
        self.assertEqual('ready', self.decision())
        record['resources'][0]['license_id'] = 'other-closed'
        self.assertEqual('review', self.decision())
        self.source['urls'] = [url + '.other']
        self.assertEqual('review', self.decision())

    def test_no_license_retry_or_model_grant(self):
        from unittest.mock import Mock
        model = Mock()
        self.source.update(publisher='Fixture', redistribution=True, license='PDDL')
        model.run.return_value = dict(verdict='ready', dataset_id='demo', source=self.source,
            task=dict.fromkeys(('question','prediction_time','target','features','population',
                                'split_policy','usefulness'), 'fixture'), evidence=['fixture'], limitations=[])
        self.record.pop('licenseId')
        with patch.object(rights, 'fetch', return_value=json.dumps(self.record).encode()):
            result = Driver(self.root, {}, model).discover({'id':'demo'}, {'id':'try'}, {}, Mock())
        self.assertEqual('defer', result['status'])
        self.assertTrue(result['reason'].startswith('skip'))
        model.run.assert_called_once()
