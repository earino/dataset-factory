import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from factory import terms_capture
from workers import source_io


class TermsCaptureTests(unittest.TestCase):
    def test_contiguous_match_ignores_whitespace_and_entities(self):
        text = 'You may  redistribute this data,\n provided that the source is credited.'
        self.assertEqual('contiguous', terms_capture.excerpt_match(
            text, 'You may redistribute this data, provided that the source is credited.'))

    def test_explicit_omissions_match_in_order(self):
        text = 'Open data. Redistribution is permitted with attribution. No endorsement.'
        self.assertEqual('ordered-verbatim-spans-with-explicit-omissions',
                         terms_capture.excerpt_match(text, 'Open data. ... with attribution.'))

    def test_paraphrase_does_not_match(self):
        self.assertIsNone(terms_capture.excerpt_match('Open data may be reused.', 'You are free to use it.'))

    def test_capture_stores_the_snapshot_and_hash(self):
        raw = b'<html><body>Redistribution is permitted with attribution.</body></html>'
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(terms_capture, 'fetch', return_value=raw):
                evidence = terms_capture.capture(tmp, {
                    'dataset_id': 'example-source', 'terms_url': 'https://example.test/terms',
                    'terms_excerpt': 'Redistribution is permitted with attribution.'})
            self.assertTrue(evidence['ok'])
            self.assertEqual('contiguous', evidence['match'])
            stored = Path(tmp) / evidence['path']
            self.assertEqual(raw, stored.read_bytes())

    def test_worker_uses_the_shipped_snapshot_without_refetching(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp)
            (workspace / 'publisher-terms.snapshot').write_bytes(
                b'<html><body>Redistribution is permitted with attribution.</body></html>')
            source = {'terms_url': 'https://example.test/terms',
                      'documentation_url': 'https://example.test/docs',
                      'terms_excerpt': 'Redistribution is permitted with attribution.'}
            with patch.object(source_io, 'fetch', side_effect=OSError('offline')):
                import os
                previous = os.getcwd()
                os.chdir(workspace)
                try:
                    evidence = source_io.capture_terms(source, workspace / 'cache')
                finally:
                    os.chdir(previous)
            self.assertEqual('discovery snapshot', evidence['terms_origin'])
            self.assertTrue(evidence['excerpt_found'])
            self.assertIsNone(evidence['documentation_sha256'])


if __name__ == '__main__':
    unittest.main()
