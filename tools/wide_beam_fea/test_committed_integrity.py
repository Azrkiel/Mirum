"""Challenge historical evidence on disposable copies, never on the originals."""
import hashlib
import json
import shutil
import tempfile
import unittest
from unittest import mock
from pathlib import Path

from tools.wide_beam_fea import test_committed_controls as controls


class ArchiveIntegrity(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.archive = self.root / 'wide-beam-cli-evidence'
        for source in [controls.ARCHIVE / 'verification.json'] + [
            f for name, step, *_ in controls.CONTROLS
            for f in (step, controls.ARCHIVE / (name + '.json'))
        ]:
            target = self.root / source.relative_to(controls.EVALUATIONS)
            target.parent.mkdir(exist_ok=True)
            shutil.copyfile(source, target)

    def audit(self):
        with mock.patch.object(controls, 'ARCHIVE', self.archive), \
             mock.patch.object(controls, 'CONTROLS', tuple(
                 (name, self.root / step.relative_to(controls.EVALUATIONS), h, expected)
                 for name, step, h, expected in controls.CONTROLS)):
            controls.CommittedControlTests('test_archived_geometry_receipts_and_decisions').test_archived_geometry_receipts_and_decisions()

    def test_missing_receipt(self):
        (self.archive / 'reference.json').unlink()
        with self.assertRaises(FileNotFoundError):
            self.audit()

    def test_substituted_step(self):
        shutil.copyfile(self.archive / 'borderline.step', self.archive / 'alternate.step')
        with self.assertRaises(AssertionError):
            self.audit()

    def test_specific_field_guards(self):
        path = self.archive / 'alternate.json'
        original = path.read_bytes()
        for section, key, value, diagnostic in [
            ('measurement', 'reference_displacement_mm', 0.0, 'measurement disagreement'),
            ('binding', 'case_sha256', '0' * 64, 'case identity'),
            ('binding', 'case_id', 'unknown', 'case designation'),
            (None, 'schema', 'mirum-cad-wide-beam-score/2', 'historical schema'),
        ]:
            with self.subTest(field=key):
                record = json.loads(original)
                del record['receipt_sha256']
                target = record[section] if section else record
                target[key] = value
                data = json.dumps(record, sort_keys=True, separators=(',', ':')).encode()
                record['receipt_sha256'] = hashlib.sha256(data).hexdigest()
                path.write_text(json.dumps(record))
                with self.assertRaisesRegex(AssertionError, diagnostic):
                    self.audit()

    def test_ambiguous_case(self):
        path = self.archive / 'alternate.json'
        raw = path.read_bytes()
        key = b'"case_sha256":'
        self.assertEqual(raw.count(key), 1)
        path.write_bytes(raw.replace(key, key + b'"wrong",' + key))
        with self.assertRaisesRegex(ValueError, 'duplicate key: case_sha256'):
            self.audit()

    def test_resealed_wrong_case(self):
        self.audit()
        manifest = self.archive / 'verification.json'
        m = json.loads(manifest.read_bytes())
        m['case_sha256'] = '0' * 64
        for name, sample in m['samples'].items():
            receipt = self.archive / (name + '.json')
            r = json.loads(receipt.read_bytes())
            del r['receipt_sha256']
            r['binding']['case_sha256'] = m['case_sha256']
            data = json.dumps(r, sort_keys=True, separators=(',', ':')).encode()
            r['receipt_sha256'] = sample['receipt_sha256'] = hashlib.sha256(data).hexdigest()
            receipt.write_text(json.dumps(r))
        manifest.write_text(json.dumps(m))
        with self.assertRaisesRegex(AssertionError, 'manifest identity'):
            self.audit()
