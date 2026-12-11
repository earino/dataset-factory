import tempfile
import unittest

from factory.state import Store


class RetryClassTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(tmp.name)
        self.store.add('candidate', {})
        # Advance to the build stage; retry semantics are the same at every stage.
        first = self.store.begin('candidate')
        self.store.finish(first['id'], {'status': 'done'})

    def retry(self, reason):
        attempt = self.store.begin('candidate')
        return self.store.finish(attempt['id'], {'status': 'retry', 'reason': reason, 'delay': 0})

    def test_identical_failure_defers_instead_of_retrying_again(self):
        self.assertEqual('build', self.retry('Construction/qualification failed').get('stage'))
        result = self.retry('Construction/qualification failed')
        self.assertEqual('deferred', result['stage'])
        self.assertTrue(result['reason'].startswith('Repeated identical failure'))

    def test_a_different_failure_still_retries(self):
        self.retry('first failure')
        result = self.retry('second failure')
        self.assertEqual('build', result['stage'])


if __name__ == '__main__':
    unittest.main()
