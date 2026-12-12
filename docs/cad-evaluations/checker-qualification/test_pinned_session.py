import unittest
from pathlib import Path
import json

import pinned_session as extract_session

BASE = Path(__file__).parent


class PinnedStudy(unittest.TestCase):
    def test_substituted_job_fails_even_when_every_raw_hash_is_unchanged(self):
        pin = json.loads((BASE / 'raw-reconstruction.json').read_bytes())[0]
        row = {k: v for k, v in pin.items() if k != 'raw_reconstruction'}
        row['job_id'] = '0' * 32
        validate = getattr(extract_session, 'check_attempt_pin', None)
        self.assertTrue(callable(validate), 'missing independent attempt pin comparison')
        with self.assertRaisesRegex(ValueError, 'job_id'):
            validate(row, pin)
