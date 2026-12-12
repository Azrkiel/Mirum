"""Regression controls for inspected bay fit, idealized mechanics and declared readings."""

from copy import deepcopy
from dataclasses import replace
from functools import lru_cache
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from backend.vendor.mirum_kernel import parse_design, structural, thermal
from tools.wide_beam_fea.test_tray_study import CASE, MOUNT, STEP
from tools.wide_beam_fea.tray_native import (
    Reading, bay_fit_evidence, measured_fit_evidence, measured_stiffness_evidence,
    solve_bar_control, solve_beam_stiffness_control,
)
from tools.wide_beam_fea.tray_study import FitEvidence, Mount, Occurrence, Region, TrayStudy


CATALOG = Path('backend/engineering/fixtures/equipment_bay')


@lru_cache
def bay_fixture(shift=None):
    from backend.vendor.mirum_kernel import build_delivery, inspect_step
    from backend.vendor.mirum_kernel.exchange import STEP as BAY_STEP

    supplier = None
    if shift is not None:
        supplier = (CATALOG / 'supplier.json').read_bytes()
        if shift != 2:
            supplier = json.dumps({**json.loads(supplier), 'hole_shift_mm': [shift, 0]}).encode()
    design = parse_design((CATALOG / 'design.json').read_bytes(), substitution=supplier)
    mounts = tuple(Mount(Region(module.id, hole), Region(design.tray.id, f'{module.id}.{hole}'))
                   for module in design.modules for hole, _ in design.module_holes)
    revisions = tuple(Occurrence(row.id, '@'.join(row.definition), row.definition[1])
                      for row in design.occurrences)
    case = replace(CASE, occurrences=(CASE.occurrences[1], *revisions), mounts=mounts,
                   fit_limit_mm=design.alignment_tolerance, bay_spec_sha256=design.source_sha256,
                   bay_substitution_sha256=design.substitution_sha256,
                   payload=replace(CASE.payload, region=Region(design.modules[0].id, 'fixture-footprint')))
    with TemporaryDirectory() as directory:
        build_delivery(design, Path(directory) / 'delivery')
        step = (Path(directory) / 'delivery' / BAY_STEP).read_bytes()
    study = TrayStudy(case, 'candidate' if supplier else 'nominal', 'parent', step)
    return study, design, inspect_step(design, step)


class BayFitTests(unittest.TestCase):
    def test_inspects_nominal_and_shifted_step(self):
        for shift, value, status in ((None, 0., 'pass'), (2., 2., 'fail')):
            study, design, report = bay_fixture(shift)
            evidence = bay_fit_evidence(study, design, report)
            check = study.evaluate(fit=evidence).fit
            self.assertEqual((check.value, check.status), (value, status))
            self.assertEqual(len(evidence.offsets), 40)
            self.assertEqual(json.loads(evidence.raw_report), report)
            self.assertEqual(check.scope, 'inspected_bay_fit')

    def test_wrong_step_with_matching_digest(self):
        study, design, report = bay_fixture()
        wrong = replace(study, step=STEP.read_bytes())
        replay = {**report, 'step': dict(bytes=len(wrong.step), sha256=wrong.binding.step_sha256)}
        with self.assertRaises(ValueError):
            bay_fit_evidence(wrong, design, replay)

    def test_substituted_zero_offsets_and_coordinates(self):
        study, design, report = bay_fixture(2.)
        replay = deepcopy(report)
        for row in replay['mounting']['correspondences']:
            row.update(offset_mm=0., outcome='pass', module_xy_mm=row['tray_xy_mm'])
        replay['mounting']['counts'].update({'pass': 40, 'fail': 0})
        replay['outcome'] = 'pass'
        with self.assertRaises(ValueError):
            bay_fit_evidence(study, design, replay)

    def test_shifted_report_cannot_pass_a_looser_limit(self):
        study, design, report = bay_fixture(2.)
        self.assertEqual(report['outcome'], 'fail')
        loose = replace(study, case=replace(study.case, fit_limit_mm=2.))
        with self.assertRaisesRegex(ValueError, 'tolerance'):
            bay_fit_evidence(loose, design, report)

    def test_binds_declared_inputs_and_revisions(self):
        study, design, report = bay_fixture(2.)
        altered = replace(study.case, occurrences=tuple(
            replace(row, part_revision='changed') if row.id == 'module-01' else row
            for row in study.case.occurrences))
        for case in (replace(study.case, bay_spec_sha256='0' * 64), altered):
            with self.subTest(digest=case.bay_spec_sha256), self.assertRaises(ValueError):
                bay_fit_evidence(replace(study, case=case), design, report)
        for edit in ({'inputs': {}}, {'step': {}}, {'mounting': {'correspondences': []}}):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                bay_fit_evidence(study, design, {**report, **edit})

    def test_substitution_identity_is_frozen_even_when_revision_names_match(self):
        study, design, report = bay_fixture(2.)
        other = replace(study.case, bay_substitution_sha256='0' * 64)
        with self.assertRaisesRegex(ValueError, 'substitution'):
            bay_fit_evidence(replace(study, case=other), design, report)

    def test_rounded_boundary_preserves_native_failure(self):
        study, design, report = bay_fixture(.050000002)
        self.assertEqual(report['outcome'], 'fail')
        fit = study.evaluate(fit=bay_fit_evidence(study, design, report)).fit
        self.assertEqual((fit.status, fit.value), ('fail', .05))

    def test_copied_binding_and_label_cannot_supply_inspected_fit(self):
        study, design, report = bay_fixture()
        inspected = bay_fit_evidence(study, design, report)
        copied = FitEvidence(study.binding, inspected.offsets, inspected.source_id, raw_report=inspected.raw_report)
        self.assertEqual(study.evaluate(fit=copied).fit.status, 'blocked')


class TrayNativeTests(unittest.TestCase):
    def setUp(self):
        self.study = TrayStudy(CASE, 'r1', 'parent', STEP.read_bytes())

    def test_beam_deflection_is_chassis_relative(self):
        # F L^3/(3EI) = .4 mm, spring motion = .1 mm along -Z.
        beam = structural.Case(.1, .01, .004, 156.25e9, 10., structural.TIP, structural.ROOT, 'SI')
        for translation in (0., -.4, .4):
            run = solve_beam_stiffness_control(self.study, (beam,), chassis_displacement_mm=translation)
            check = self.study.evaluate(stiffness=run.evidence).stiffness
            self.assertAlmostEqual(check.value, .5)
            self.assertEqual(check.status, 'fail')
        rigid = replace(beam, youngs_modulus_pa=1e12)
        run = solve_beam_stiffness_control(self.study, (rigid,), chassis_displacement_mm=0.)
        control = self.study.evaluate(stiffness=run.evidence).stiffness
        self.assertEqual((control.scope, control.status), ('beam_idealization', 'unsupported'))

    def test_declared_readings_bound_relative_motion_without_physical_assurance(self):
        reading = Reading(.20, .06, 'stated-gauge', 'stated-calibration')
        fit = measured_fit_evidence(self.study, ((MOUNT, reading),))
        mechanics = measured_stiffness_evidence(self.study, (reading,), replace(reading, value_mm=.0))
        result = self.study.evaluate(fit=fit, stiffness=mechanics)
        self.assertEqual(result.fit.status, 'fail')
        self.assertEqual(result.stiffness.status, 'inconclusive')
        self.assertAlmostEqual(result.stiffness.interval[0], .08)
        self.assertAlmostEqual(result.stiffness.interval[1], .32)
        self.assertEqual((result.fit.scope, result.stiffness.scope), ('declared_reading', 'declared_reading'))
        self.assertEqual(json.loads(fit.raw_report)['readings'][0]['reading']['calibration_id'], 'stated-calibration')

    def test_bar_requires_matching_steady_exposure(self):
        bar = thermal.Case(.004, .01, .01, 100., 12., 300., **thermal.BOUNDARIES,
                           alpha_per_k=1e-5, reference_k=300., restraint=thermal.FREE,
                           cold_gap_m=.001, clearance_allowance_m=0., field_reference=thermal.FIELD_REF)
        source = CASE.thermal.tray.source
        transient = replace(CASE.thermal, exposure=replace(CASE.thermal.exposure, time_s=1.))
        for study, wrong in ((self.study, replace(bar, power_w=20.)), (self.study, replace(bar, sink_k=310.)),
                             (replace(self.study, case=replace(CASE, thermal=transient)), bar)):
            with self.subTest(case=wrong), self.assertRaisesRegex(ValueError, 'exposure'):
                solve_bar_control(study, source, wrong, origin_mm=0.)
        run = solve_bar_control(self.study, source, bar, origin_mm=1.)
        self.assertAlmostEqual(run.field.temperature_k[-1], 304.8)
        expansion = json.loads(run.raw_report)['stages']['expansion']['result']['samples'][-1]['expansion_m']
        self.assertAlmostEqual(expansion, 1e-5 * .004 * 2.4, places=12)
        refused = solve_bar_control(self.study, source, replace(bar, restraint='both_ends_fixed'), origin_mm=0.)
        self.assertIsNone(refused.field)
