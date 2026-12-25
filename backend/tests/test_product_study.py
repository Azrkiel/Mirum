import asyncio
import tempfile
import unittest
from pathlib import Path
from cad_evaluations import study


class StudyTests(unittest.TestCase):
    def test_native_controls_and_missing(self):
        from cad_evaluations.service import fixture_bytes
        from cad_evaluations.cases import case_by_id
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'study'
            name = 'plate-01-repair'
            pin = study.freeze(root, [name], 3, 'calibration', 'controls', 'none', 30)
            for i, variant in enumerate(('reference', 'starter'), 1):
                data = asyncio.run(fixture_bytes(case_by_id(name), variant))
                study.record(root, pin, f'{name}-r{i}', 'submitted', data)
            result = asyncio.run(study.report(root, pin))
            self.assertEqual([result[k] for k in ('planned','submitted','scored','passed')], [3,2,2,1])
            self.assertEqual(result['rows'][1]['grade']['passed'], False)
            self.assertEqual(result['rows'][2]['status'], 'missing')
            with self.assertRaises((ValueError, FileExistsError)):
                study.record(root, pin, name+'-r1', 'timeout')
            with self.assertRaises(ValueError):
                study.record(root, pin, 'not-scheduled', 'timeout')
            with self.assertRaises(ValueError):
                asyncio.run(study.report(root, 'bad-pin'))
            (root / (name+'-r1') / 'candidate.step').write_bytes(b'changed')
            with self.assertRaises(ValueError):
                asyncio.run(study.report(root, pin))

    def test_product_mode_requires_named_route(self):
        with tempfile.TemporaryDirectory() as tmp, self.assertRaisesRegex(ValueError,'route'):
            study.freeze(Path(tmp)/'new', ['plate-01-design'], 1, 'product', 'ambiguous', 'unknown', 5)

    def test_product_run_never_substitutes_for_unsupported_slots(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / 'run'
            pin = study.freeze(directory, list(study.CASES), 1, 'product', 'editable-plate-form', 'none', 3)
            study.main(['run', str(directory), pin])
            result = asyncio.run(study.report(directory, pin))
            self.assertEqual([r['status'] for r in result['rows']], ['unsupported', 'unsupported'])
            self.assertEqual((result['planned'], result['submitted']), (2, 0))
            with self.assertRaisesRegex(ValueError, 'fresh'):
                study.main(['run', str(directory), pin])

    def test_cli_separates_calibration_and_product_modes(self):
        from contextlib import redirect_stdout
        from io import StringIO
        with tempfile.TemporaryDirectory() as tmp:
            directory = str(Path(tmp) / 'study')
            out = StringIO()
            with redirect_stdout(out):
                study.main(['freeze', directory, '--mode', 'calibration', '--system', 'controls', '--model', 'none'])
            digest = out.getvalue().strip()
            self.assertEqual(len(digest), 64)
            with self.assertRaisesRegex(ValueError, 'mode'):
                study.main(['run', directory, digest])

    def test_scheduled_but_unobserved_is_not_dropped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'experiment'
            pin = study.freeze(root, ['plate-01-design', 'plate-01-repair'], 1, 'calibration', 'known-controls', 'fixture', 30)
            report = asyncio.run(study.report(root, pin))
            self.assertEqual((report['planned'], report['submitted'], report['passed']), (2, 0, 0))
            self.assertEqual(report['pass_rate_planned'], 0)
            self.assertIsNone(report['pass_rate_scored'])
            self.assertEqual([r['status'] for r in report['rows']], ['missing', 'missing'])
