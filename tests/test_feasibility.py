import io
import unittest
import zipfile
from unittest.mock import patch

from factory import feasibility


def source(url='https://example.test/data.csv'):
    return {
        'dataset_id': 'example',
        'source': {'urls': [url], 'terms_url': 'https://example.test/terms'},
        'task': {'target_column': 'event', 'positive_values': ['1'], 'event_key': 'entity',
                 'time_column': 'date'},
    }


ROWS = ['entity,date,event'] + [f'e{i % 20},{2020 + i % 4}-01-{i % 28 + 1:02d},1' for i in range(40)] + \
       [f'e{i % 20},{2020 + i % 4}-02-{i % 28 + 1:02d},0' for i in range(400)]


class FeasibilityTests(unittest.TestCase):
    def assess(self, rows, task=None, header=None):
        payload = source()
        if task is not None:
            payload['task'].update(task)
        with patch.object(feasibility, 'sample_rows', return_value=(header, rows, None)):
            return feasibility.assess(payload)

    def test_a_source_with_clustered_positives_passes(self):
        header, rows = feasibility.rows_from_text('\n'.join(ROWS))
        result = self.assess(rows, header=header)
        self.assertEqual('ok', result['status'])
        self.assertEqual(40, result['positives'])
        self.assertGreaterEqual(result['entities_with_repeated_positives'], 5)

    def test_too_few_positives_is_infeasible(self):
        rows_text = ['entity,date,event'] + [f'e{i},{2020 + i % 4}-03-01,1' for i in range(10)] + \
                    [f'z{i},{2020 + i % 4}-04-01,0' for i in range(300)]
        header, rows = feasibility.rows_from_text('\n'.join(rows_text))
        result = self.assess(rows, header=header)
        self.assertEqual('infeasible', result['status'])
        self.assertIn('positives', result['reason'])

    def test_absent_target_column_is_infeasible(self):
        header, rows = feasibility.rows_from_text('entity,date,other\n1,2020-01-01,0')
        result = self.assess(rows * 300, header=header)
        self.assertEqual('infeasible', result['status'])
        self.assertIn('target column', result['reason'])

    def test_unclustered_positives_are_infeasible(self):
        rows = [['entity', 'date', 'event']] + [[f'k{i}', '2020-01-01', '1'] for i in range(40)] + \
               [[f'k{i}', '2020-01-02', '0'] for i in range(400)]
        header, parsed = feasibility.rows_from_text('\n'.join(','.join(r) for r in rows))
        result = self.assess(parsed, header=header)
        self.assertEqual('infeasible', result['status'])
        self.assertIn('clustered', result['reason'])

    def test_a_non_tabular_source_is_unverified_not_blocked(self):
        payload = source('https://example.test/api')
        with patch.object(feasibility, 'sample_rows') as sample:
            result = feasibility.assess(payload)
        self.assertEqual('unverified', result['status'])
        sample.assert_not_called()

    def test_zip_member_is_sampled(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            archive.writestr('data.csv', '\n'.join(ROWS))
        with patch.object(feasibility, 'fetch', return_value=(buffer.getvalue(), 'bytes 0-1/100')):
            header, rows, error = feasibility.sample_rows('https://example.test/data.zip')
        self.assertIsNone(error)
        self.assertEqual(['entity', 'date', 'event'], header)
        self.assertEqual(440, len(rows))


if __name__ == '__main__':
    unittest.main()
