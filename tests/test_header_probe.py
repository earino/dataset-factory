import unittest
from unittest.mock import patch

from factory import header_probe
from factory.task_prompts import construction


class _Response:
    def __init__(self, data, ctype='text/csv', status=200):
        self._data = data
        self.headers = {'Content-Type': ctype}
        self.status = status

    def read(self, size):
        return self._data[:size]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class HeaderProbeTests(unittest.TestCase):
    def source(self, url='https://example.com/data.csv'):
        return {'source': {'urls': [url]}}

    def test_text_header_is_captured(self):
        with patch('factory.header_probe._public_host', return_value=True), \
                patch('factory.header_probe.urllib.request.urlopen',
                      return_value=_Response(b'id,date,value\n1,2020-01-01,3\n')):
            probe = header_probe.probe_source(self.source())
        self.assertIsNotNone(probe)
        self.assertEqual('text', probe['kind'])
        self.assertEqual('id,date,value', probe['header'])

    def test_archive_is_not_parsed_as_text(self):
        with patch('factory.header_probe._public_host', return_value=True), \
                patch('factory.header_probe.urllib.request.urlopen',
                      return_value=_Response(b'PK\x03\x04binary')):
            probe = header_probe.probe_source(self.source())
        self.assertIsNotNone(probe)
        self.assertEqual('archive', probe['kind'])
        self.assertIsNone(probe['header'])

    def test_private_host_is_refused_without_a_request(self):
        with patch('factory.header_probe._public_host', return_value=False), \
                patch('factory.header_probe.urllib.request.urlopen') as urlopen:
            self.assertIsNone(header_probe.probe_source(self.source()))
        urlopen.assert_not_called()

    def test_network_errors_are_swallowed(self):
        with patch('factory.header_probe._public_host', return_value=True), \
                patch('factory.header_probe.urllib.request.urlopen', side_effect=OSError('down')):
            self.assertIsNone(header_probe.probe_source(self.source()))

    def test_zip_member_header_is_read(self):
        import io
        import zipfile
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as archive:
            archive.writestr('companies.csv', 'id,name,date\n1,a,2020-01-01')
        self.assertEqual('id,name,date', header_probe.zip_header(buffer.getvalue()))

    def test_construction_prompt_carries_the_observed_header(self):
        plain = construction({'source': {'urls': ['https://example.com/data.csv']}}, {})
        self.assertNotIn('observed_header', plain)
        advised = construction({'source': {'urls': ['https://example.com/data.csv']}}, {},
                               observed={'url': 'https://example.com/data.csv',
                                         'header': 'agency,record_id,award_date,amount'})
        self.assertIn('observed_header', advised)
        self.assertIn('agency,record_id,award_date,amount', advised)
        self.assertIn('do not invent or rename columns', advised)


if __name__ == '__main__':
    unittest.main()
