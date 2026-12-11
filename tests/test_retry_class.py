import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from factory.common import FactoryError
from factory.engine import Driver
from factory.state import Store


class RetryClassTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.store = Store(self.root)
        self.store.add('candidate', {})

    def build_candidate(self):
        self.store.finish(self.store.begin('candidate')['id'], {'status': 'done'})
        return self.store.get('candidate')

    def test_identical_failure_defers_instead_of_retrying_again(self):
        candidate = self.build_candidate()
        driver = Driver(self.root, {'worker': {}}, model=object())
        attempt = self.store.begin('candidate')
        with patch.object(driver, 'build', side_effect=FactoryError('Construction/qualification failed')):
            first = driver.execute(candidate, attempt, lambda data: self.store.save(attempt['id'], data))
        self.store.finish(attempt['id'], first)
        self.assertEqual('retry', first['status'])
        candidate = self.store.get('candidate')
        attempt = self.store.begin('candidate')
        with patch.object(driver, 'build', side_effect=FactoryError('Construction/qualification failed')):
            second = driver.execute(candidate, attempt, lambda data: self.store.save(attempt['id'], data))
        self.assertEqual('defer', second['status'])
        self.assertTrue(second['reason'].startswith('Repeated identical failure'))

    def test_a_different_failure_still_retries(self):
        candidate = self.build_candidate()
        driver = Driver(self.root, {'worker': {}}, model=object())
        attempt = self.store.begin('candidate')
        with patch.object(driver, 'build', side_effect=FactoryError('first failure')):
            outcome = driver.execute(candidate, attempt, lambda data: self.store.save(attempt['id'], data))
        self.store.finish(attempt['id'], outcome)
        self.assertEqual('retry', outcome['status'])
        candidate = self.store.get('candidate')
        attempt = self.store.begin('candidate')
        with patch.object(driver, 'build', side_effect=FactoryError('second failure')):
            self.assertEqual('retry', driver.execute(candidate, attempt, lambda data: self.store.save(attempt['id'], data))['status'])


if __name__ == '__main__':
    unittest.main()
