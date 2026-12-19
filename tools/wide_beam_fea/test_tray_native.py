"""Regression controls for inspected bay fit, idealized mechanics and declared readings."""

from copy import deepcopy
from dataclasses import replace
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import pickle
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from backend.vendor.mirum_kernel import parse_design, structural, thermal
from tools.wide_beam_fea import tray_native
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
    with TemporaryDirectory(prefix='tray-fit-') as directory:
        build_delivery(design, Path(directory) / 'delivery')
        step = (Path(directory) / 'delivery' / BAY_STEP).read_bytes()
    study = TrayStudy(case, 'candidate' if supplier else 'nominal', 'parent', step)
    return study, design, inspect_step(design, step)


class BayFitTests(unittest.TestCase):
    def test_inspects_nominal_and_shifted_step(self):
        for shift, value, status in ((None, 0., 'pass'), (2., 2., 'fail')):
            study, design, report = bay_fixture(shift)
            evidence = bay_fit_evidence(study, design, report)
            check = study.evaluate(fit=evidence, design=design).fit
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
        fit = study.evaluate(fit=bay_fit_evidence(study, design, report), design=design).fit
        self.assertEqual((fit.status, fit.value), ('fail', .05))

    def test_copied_binding_and_label_cannot_supply_inspected_fit(self):
        study, design, report = bay_fixture()
        inspected = bay_fit_evidence(study, design, report)
        copied = FitEvidence(study.binding, inspected.offsets, inspected.source_id, raw_report=inspected.raw_report)
        self.assertEqual(study.evaluate(fit=copied, design=design).fit.status, 'blocked')

    def test_inspected_fit_requires_the_original_design_for_reinspection(self):
        study, design, report = bay_fixture()
        evidence = bay_fit_evidence(study, design, report)
        missing = study.evaluate(fit=evidence).fit
        self.assertEqual((missing.status, missing.reason), ('blocked', 'bay_design_required'))
        self.assertNotEqual(missing.scope, 'inspected_bay_fit')
        _, shifted_design, _ = bay_fixture(2.)
        other = study.evaluate(fit=evidence, design=shifted_design).fit
        self.assertEqual((other.status, other.reason), ('invalid', 'bay_report_mismatch'))
        self.assertNotEqual(other.scope, 'inspected_bay_fit')

    def test_edited_or_forged_inspected_fit_is_rejected_on_reinspection(self):
        study, design, report = bay_fixture(2.)
        genuine = bay_fit_evidence(study, design, report)
        restored = pickle.loads(pickle.dumps(genuine))
        self.assertEqual(study.evaluate(fit=restored, design=design).fit.status, 'fail')
        zero = tuple(replace(row, offset_mm=0.) for row in genuine.offsets)
        zero_report = deepcopy(report)
        for row in zero_report['mounting']['correspondences']:
            row.update(offset_mm=0., outcome='pass')
        zero_raw = tray_native._canonical_bytes(zero_report)
        edits = (dict(offsets=zero, failure_reason=None),
                 dict(source_id='equipment-bay-report:' + '0' * 64),
                 dict(raw_report=zero_raw, offsets=zero, failure_reason=None,
                      source_id=f'equipment-bay-report:{sha256(zero_raw).hexdigest()}'))
        for edit in edits:
            with self.subTest(edit=sorted(edit)):
                forged = pickle.loads(pickle.dumps(genuine))
                for name, value in edit.items():
                    object.__setattr__(forged, name, value)
                check = study.evaluate(fit=forged, design=design).fit
                self.assertEqual((check.status, check.reason), ('invalid', 'bay_report_mismatch'))
                self.assertNotEqual(check.scope, 'inspected_bay_fit')

    def test_inspected_fit_type_cannot_claim_scope_on_a_non_bay_study(self):
        from tools.wide_beam_fea.tray_native import InspectedBayFit

        plain = TrayStudy(CASE, 'r1', 'parent', STEP.read_bytes())
        forged = object.__new__(InspectedBayFit)
        for name, value in (('binding', plain.binding), ('offsets', (tray_native.MountOffset(MOUNT, 0.),)),
                            ('source_id', 'equipment-bay-report:control'), ('failure_reason', None),
                            ('raw_report', b'{}')):
            object.__setattr__(forged, name, value)
        _, design, _ = bay_fixture()
        for supplied in (None, design):
            with self.subTest(design=supplied is not None):
                check = plain.evaluate(fit=forged, design=supplied).fit
                self.assertNotEqual(check.status, 'pass')
                self.assertNotEqual(check.scope, 'inspected_bay_fit')

    def test_shifted_bay_and_weak_fitting_bay_keep_distinct_diagnostics(self):
        beam = structural.Case(.1, .01, .004, 156.25e9, 10., structural.TIP, structural.ROOT, 'SI')
        controls = ((None, 156.25e9, ('pass', 'fail'), 'connector_deflection_exceeds_limit'),
                    (2., 1e12, ('fail', 'unsupported'), 'mount_alignment_failed'))
        for shift, modulus, expected, reason in controls:
            with self.subTest(shift=shift):
                study, design, report = bay_fixture(shift)
                joint = replace(study.case.joints[0], preload_n=0., friction_coefficient=0.)
                load = replace(study.case.payload, center_of_gravity_mm=(100., 0., 0.))
                study = replace(study, case=replace(study.case, joints=(joint,), payload=load))
                run = solve_beam_stiffness_control(study, (replace(beam, youngs_modulus_pa=modulus),),
                                                   chassis_displacement_mm=0.)
                result = study.evaluate(fit=bay_fit_evidence(study, design, report), stiffness=run.evidence,
                                        design=design)
                self.assertEqual((result.fit.status, result.stiffness.status), expected)
                self.assertEqual(result.fit.scope, 'inspected_bay_fit')
                self.assertEqual(result.stiffness.scope, 'beam_idealization')
                self.assertEqual((result.fit if shift else result.stiffness).reason, reason)
                self.assertEqual(result.binding, study.binding)


class TrayNativeTests(unittest.TestCase):
    def setUp(self):
        self.study = TrayStudy(CASE, 'r1', 'parent', STEP.read_bytes())

    def test_beam_deflection_is_chassis_relative(self):
        # F L^3/(3EI) = .4 mm, spring motion = .1 mm along -Z.
        beam = structural.Case(.1, .01, .004, 156.25e9, 10., structural.TIP, structural.ROOT, 'SI')
        study = self.beam_study((100., 0., 0.))
        for translation in (0., -.4, .4):
            run = solve_beam_stiffness_control(study, (beam,), chassis_displacement_mm=translation)
            check = study.evaluate(stiffness=run.evidence).stiffness
            self.assertAlmostEqual(check.value, .5)
            self.assertEqual(check.status, 'fail')
            report = json.loads(run.raw_report)
            self.assertAlmostEqual(report['joint_effective_compliance_mm_per_n'], .01)
            self.assertAlmostEqual(report['joint_displacement_mm'], .1)
            self.assertAlmostEqual(report['cases'][0]['signed_relative_connector_mm'], -.5)
        rigid = replace(beam, youngs_modulus_pa=1e12)
        run = solve_beam_stiffness_control(study, (rigid,), chassis_displacement_mm=0.)
        control = study.evaluate(stiffness=run.evidence).stiffness
        self.assertEqual((control.scope, control.status), ('beam_idealization', 'unsupported'))

    def beam_study(self, load_position):
        joint = replace(CASE.joints[0], preload_n=0., friction_coefficient=0.)
        return replace(self.study, case=replace(CASE, joints=(joint,),
                       payload=replace(CASE.payload, center_of_gravity_mm=load_position)))

    def test_beam_refuses_unmodeled_joint_and_torsion_assumptions(self):
        beam = structural.Case(.1, .01, .004, 156.25e9, 10., structural.TIP, structural.ROOT, 'SI')
        study = self.beam_study((100., 0., 0.))
        for edits in ({'preload_n': 5.}, {'friction_coefficient': .2}, {'model_id': 'bolt-contact'}):
            joint = replace(study.case.joints[0], **edits)
            candidate = replace(study, case=replace(study.case, joints=(joint,)))
            with self.subTest(edits=edits), self.assertRaisesRegex(ValueError, 'unsupported joint assumptions'):
                solve_beam_stiffness_control(candidate, (beam,), chassis_displacement_mm=0.)
        with self.assertRaisesRegex(ValueError, 'lateral eccentricity'):
            solve_beam_stiffness_control(self.beam_study((100., 2., 0.)), (beam,), chassis_displacement_mm=0.)
        joint = study.case.joints[0]
        second = replace(joint, tray=Region('tray', 'mount-B'), chassis=Region('chassis', 'mount-B'))
        multiple = replace(study, case=replace(study.case, joints=(joint, second)))
        with self.assertRaisesRegex(ValueError, 'unsupported joint assumptions'):
            solve_beam_stiffness_control(multiple, (beam,), chassis_displacement_mm=0.)

    def test_beam_replaced_interval_cannot_claim_solver_scope(self):
        beam = structural.Case(.1, .01, .004, 156.25e9, 10., structural.TIP, structural.ROOT, 'SI')
        study = self.beam_study((100., 0., 0.))
        run = solve_beam_stiffness_control(study, (beam,), chassis_displacement_mm=.4)
        self.assertEqual(study.evaluate(stiffness=run.evidence).stiffness.scope, 'beam_idealization')
        for edits in (dict(connector_interval_mm=(-.3, -.2)), dict(chassis_displacement_mm=-.1),
                      dict(raw_report=run.raw_report + b' '), dict(source_id='other-source')):
            with self.subTest(edits=edits.keys()):
                changed = replace(run.evidence, **edits)
                check = study.evaluate(stiffness=changed).stiffness
                self.assertEqual((check.status, check.reason), ('invalid', 'beam_report_mismatch'))
                self.assertNotEqual(check.scope, 'beam_idealization')

    def test_beam_rehashed_intervals_cannot_claim_solver_scope(self):
        beam = structural.Case(.1, .01, .004, 156.25e9, 10., structural.TIP, structural.ROOT, 'SI')
        study = self.beam_study((50., 0., 0.))
        run = solve_beam_stiffness_control(study, (beam,), chassis_displacement_mm=0.,
                                          load_position_range_mm=(40., 80.))
        report = json.loads(run.raw_report)
        row = report['cases'][0]
        interval = (-.8, -.4)
        row['signed_relative_connector_interval_mm'] = interval
        row['signed_relative_connector_mm'] = -.6
        raw = tray_native._canonical_bytes(report)
        evidence = replace(run.evidence, connector_interval_mm=interval, raw_report=raw,
                           source_id=f'beam-stiffness-control:{sha256(raw).hexdigest()}')
        check = study.evaluate(stiffness=evidence).stiffness
        self.assertEqual((check.status, check.reason), ('invalid', 'beam_report_mismatch'))
        self.assertNotEqual(check.scope, 'beam_idealization')

    def test_beam_rehashed_solver_samples_cannot_claim_solver_scope(self):
        beam = structural.Case(.1, .01, .004, 156.25e9, 10., structural.TIP, structural.ROOT, 'SI')
        study = self.beam_study((100., 0., 0.))
        run = solve_beam_stiffness_control(study, (beam,), chassis_displacement_mm=0.)
        report = json.loads(run.raw_report)
        row = report['cases'][0]
        result = row['result']
        for sample in result['samples']:
            sample['tip_displacement_mm'] *= 1.01
        result.update(structural._summarize(result['inputs'], result['samples']))
        self.assertEqual(structural.result_state(structural.prepare(beam), result), 'passed')
        nominal = -(result['samples'][-1]['tip_displacement_mm'] + report['joint_displacement_mm'])
        interval = (nominal, nominal)
        row['signed_relative_connector_interval_mm'] = interval
        row['signed_relative_connector_mm'] = nominal
        raw = tray_native._canonical_bytes(report)
        evidence = replace(run.evidence, connector_interval_mm=interval, raw_report=raw,
                           source_id=f'beam-stiffness-control:{sha256(raw).hexdigest()}')
        check = study.evaluate(stiffness=evidence).stiffness
        self.assertEqual((check.status, check.reason), ('invalid', 'beam_report_mismatch'))
        self.assertNotEqual(check.scope, 'beam_idealization')

    def test_beam_omitted_load_range_keeps_tip_response(self):
        beam = structural.Case(.1, .01, .004, 156.25e9, 10., structural.TIP, structural.ROOT, 'SI')
        study = self.beam_study((50., 0., 0.))
        legacy = solve_beam_stiffness_control(study, (beam,), chassis_displacement_mm=0.)
        legacy_check = study.evaluate(stiffness=legacy.evidence).stiffness
        self.assertEqual((legacy_check.scope, legacy_check.status), ('beam_idealization', 'fail'))
        self.assertAlmostEqual(legacy_check.value, .50)
        legacy_report = json.loads(legacy.raw_report)
        self.assertAlmostEqual(legacy_report['cases'][0]['signed_relative_connector_mm'], -.50)
        self.assertEqual((legacy_report['load_position_basis'], legacy_report['load_position_range_mm']),
                         ('tip_bound', None))
        self.assertEqual(legacy_report['analytical_root_moment_magnitude_range_n_mm'], [1000., 1000.])
        explicit = solve_beam_stiffness_control(study, (beam,), chassis_displacement_mm=0.,
                                                load_position_range_mm=(50., 50.))
        explicit_check = study.evaluate(stiffness=explicit.evidence).stiffness
        self.assertEqual((explicit_check.scope, explicit_check.status), ('beam_idealization', 'unsupported'))
        self.assertAlmostEqual(explicit_check.value, .225)

    def test_beam_refuses_solver_arithmetic_overflow(self):
        beam = structural.Case(1e110, .01, .004, 156.25e9, 10., structural.TIP, structural.ROOT, 'SI')
        study = self.beam_study((100., 0., 0.))
        run = solve_beam_stiffness_control(study, (beam,), chassis_displacement_mm=0.)
        self.assertEqual(run.verdict, 'failed')
        self.assertIsNone(run.evidence)

    def test_beam_refuses_endpoint_pairing_for_a_negative_tip_response(self):
        # The paired endpoints bound the range only when the tip response is nonnegative.
        beam = structural.Case(.1, .01, .004, 156.25e9, 10., structural.TIP, structural.ROOT, 'SI')
        study = self.beam_study((50., 0., 0.))
        analyze = structural.analyze

        def reversed_tip(prepared):
            result = deepcopy(analyze(prepared))
            for sample in result['samples']:
                sample['tip_displacement_mm'] = -sample['tip_displacement_mm']
            return result

        with patch.object(structural, 'analyze', side_effect=reversed_tip):
            run = solve_beam_stiffness_control(study, (beam,), chassis_displacement_mm=0.,
                                              load_position_range_mm=(40., 80.))
        self.assertEqual((run.verdict, run.evidence), ('failed', None))
        row = json.loads(run.raw_report)['cases'][0]
        self.assertEqual(row['state'], 'unsupported_tip_sign')
        self.assertIsNone(row['signed_relative_connector_interval_mm'])

    def test_beam_compliance_and_longitudinal_load_ranges_straddle_limit(self):
        beam = structural.Case(.1, .01, .004, 156.25e9, 10., structural.TIP, structural.ROOT, 'SI')
        study = self.beam_study((50., 0., 0.))
        fit = measured_fit_evidence(study, ((MOUNT, Reading(0., 0., 'fixture', 'control')),))
        run = solve_beam_stiffness_control(study, (beam,), chassis_displacement_mm=0.,
                                          load_position_range_mm=(40., 80.), compliance_range_mm_per_n=(.005, .015))
        result = study.evaluate(fit=fit, stiffness=run.evidence)
        self.assertEqual((result.fit.status, result.stiffness.status), ('pass', 'inconclusive'))
        self.assertAlmostEqual(result.stiffness.interval[0], .1332)
        self.assertAlmostEqual(result.stiffness.interval[1], .4316)
        report = json.loads(run.raw_report)
        self.assertEqual(report['load_position_range_mm'], [40., 80.])
        self.assertEqual(report['compliance_range_mm_per_n'], [.005, .015])
        self.assertEqual(report['analytical_root_moment_magnitude_range_n_mm'], [400., 800.])
        sample = report['cases'][0]['result']['samples'][-1]
        self.assertAlmostEqual(sample['root_reaction_force_n'], -10.)
        self.assertAlmostEqual(sample['root_reaction_moment_n_mm'], -1000.)
        with self.assertRaisesRegex(ValueError, 'load position range'):
            solve_beam_stiffness_control(study, (beam,), chassis_displacement_mm=0.,
                                        load_position_range_mm=(60., 80.))

    def bar_gap_fixture(self, gap_mm=1., minimum_gap_mm=.99985):
        declaration = CASE.thermal
        hot_end = Region('tray', 'bar.hot_end')
        cold_end = Region('tray', 'bar.cold_end')
        declaration = replace(declaration,
                              tray=replace(declaration.tray, target=hot_end, source=declaration.neighbor.source,
                                           coordinate_mm=4.),
                              neighbor=replace(declaration.neighbor, source=declaration.tray.source,
                                               coordinate_mm=4. + gap_mm), minimum_gap_mm=minimum_gap_mm,
                              exposure=replace(declaration.exposure, heat_region=hot_end, sink_region=cold_end))
        study = replace(self.study, case=replace(CASE, thermal=declaration))
        bar = thermal.Case(.004, .01, .01, 100., 12., 300., **thermal.BOUNDARIES,
                           alpha_per_k=1e-5, reference_k=300., restraint=thermal.FREE,
                           cold_gap_m=gap_mm / 1000, clearance_allowance_m=0., field_reference=thermal.FIELD_REF)
        return study, bar

    def test_bar_gap_solves_heat_transfer_and_free_and_constrained_expansion(self):
        study, bar = self.bar_gap_fixture()
        free = tray_native.solve_bar_gap_control(study, bar, origin_mm=0., alpha_range_per_k=(1e-5, 2e-5))
        self.assertEqual((free.energy.status, free.transfer.status, free.registration.status), ('pass',) * 3)
        self.assertAlmostEqual(free.hot_temperature_k, 304.8)
        self.assertAlmostEqual(free.energy.value, 0., delta=1e-12)
        self.assertAlmostEqual(free.transfer.value, 0., delta=1e-12)
        report = json.loads(free.raw_report)
        self.assertEqual(report['boundaries']['heater'], report['boundaries']['tray_gap_face'])
        self.assertEqual(report['boundaries']['sink']['name'], 'bar.cold_end')
        self.assertEqual([row['alpha_per_k'] for row in report['additional_alpha_runs']], [2e-5])
        self.assertEqual(free.clearance.status, 'inconclusive')
        self.assertAlmostEqual(free.motions[0].hot_displacement_mm, .000096)
        self.assertAlmostEqual(free.motions[1].hot_displacement_mm, .000192)
        fixed = tray_native.solve_bar_gap_control(study, bar, origin_mm=0., alpha_range_per_k=(1e-5, 2e-5),
                                                  restraint='both_ends_fixed', youngs_modulus_pa=70e9)
        self.assertEqual(fixed.clearance.status, 'pass')
        self.assertAlmostEqual(fixed.motions[1].hot_displacement_mm, 0., places=12)
        self.assertAlmostEqual(fixed.motions[1].hot_reaction_n, -336.)
        self.assertAlmostEqual(fixed.motions[1].cold_reaction_n, 336.)
        self.assertEqual(fixed.clearance.scope, 'bar_gap_control')

    def test_solved_bar_profile_rejects_stale_field_and_out_of_domain_transfer(self):
        study, bar = self.bar_gap_fixture()
        run = tray_native.solve_bar_gap_control(study, bar, origin_mm=0., alpha_range_per_k=(1e-5, 2e-5))
        stages = json.loads(run.raw_report)['reference_free_bar']['stages']
        conduction = stages['conduction']
        source = conduction['result']['samples'][-1]
        target = stages['expansion']['result']['samples'][-1]
        self.assertEqual(target['coverage_fraction'], 1.)
        self.assertNotEqual(source['elements'], target['target_mesh']['elements'])
        self.assertAlmostEqual(run.energy.value, bar.power_w - source['sink_out_w'], places=14)
        self.assertAlmostEqual(run.transfer.value, max(row['max_transfer_error_k'] for row in
                               stages['expansion']['result']['samples']), places=14)
        self.assertAlmostEqual(target['integral_k_m'], .0096, places=12)
        for x, temperature in zip(target['target_mesh']['coordinates_m'], target['target_temperature_k'], strict=True):
            self.assertAlmostEqual(temperature, 300. + 1200. * x)
        field = deepcopy(source['field'])
        field['temperature_k'][1] += 1.
        transfer_args = (bar, conduction['dependency_sha256'], source['elements'], target['target_mesh']['elements'])
        with self.assertRaisesRegex(thermal.Diagnostic, 'field_stale'):
            thermal.transfer(*transfer_args, [field], target['registration'])
        registration = {**target['registration'], 'target_to_source_x_offset_m': .0001}
        with self.assertRaisesRegex(thermal.Diagnostic, 'field_out_of_domain'):
            thermal.transfer(*transfer_args, [source['field']], registration)

    def test_bar_gap_contact_and_misregistration_block_clearance(self):
        study, bar = self.bar_gap_fixture(gap_mm=.0001, minimum_gap_mm=0.)
        contact = tray_native.solve_bar_gap_control(study, bar, origin_mm=0., alpha_range_per_k=(1e-5, 2e-5))
        self.assertEqual((contact.one_way.status, contact.one_way.reason), ('outside_one_way', 'predicted_contact'))
        self.assertEqual(contact.clearance.status, 'blocked')
        self.assertLess(contact.clearance.interval[0], 0.)
        self.assertGreater(contact.clearance.interval[1], 0.)
        shifted = tray_native.solve_bar_gap_control(study, bar, origin_mm=.25, alpha_range_per_k=(1e-5, 2e-5))
        self.assertEqual(shifted.registration.status, 'fail')
        self.assertEqual(shifted.clearance.reason, 'registration')

    def test_bar_gap_modeled_closure_overrides_larger_declared_gap(self):
        study, bar = self.bar_gap_fixture(gap_mm=.1, minimum_gap_mm=0.)
        run = tray_native.solve_bar_gap_control(study, replace(bar, cold_gap_m=1e-7),
                                                 origin_mm=0., alpha_range_per_k=(1e-5, 2e-5))
        self.assertEqual(run.registration.status, 'pass')
        self.assertEqual(run.one_way.reason, 'predicted_contact')
        self.assertEqual(run.clearance.status, 'blocked')
        self.assertAlmostEqual(run.clearance.interval[0], -.000092)
        self.assertAlmostEqual(run.clearance.interval[1], .099904)

    def test_bar_gap_enforces_the_reference_clearance_allowance(self):
        study, bar = self.bar_gap_fixture(minimum_gap_mm=0.)
        run = tray_native.solve_bar_gap_control(study, replace(bar, clearance_allowance_m=.001),
                                                 origin_mm=0., alpha_range_per_k=(1e-5, 2e-5))
        self.assertEqual((run.one_way.status, run.clearance.status), ('pass', 'fail'))
        self.assertAlmostEqual(run.clearance.margin, -.000192)

    def test_bar_gap_refuses_swapped_heater_and_sink(self):
        study, bar = self.bar_gap_fixture()
        declared = study.case.thermal
        exposure = replace(declared.exposure, heat_region=declared.exposure.sink_region,
                           sink_region=declared.exposure.heat_region)
        swapped = replace(study, case=replace(study.case, thermal=replace(declared, exposure=exposure)))
        with self.assertRaisesRegex(ValueError, 'boundary placement'):
            tray_native.solve_bar_gap_control(swapped, bar, origin_mm=0., alpha_range_per_k=(1e-5, 2e-5))
        wrong_face = replace(declared, tray=replace(declared.tray, target=declared.exposure.sink_region))
        wrong_face_study = replace(study, case=replace(study.case, thermal=wrong_face))
        with self.assertRaisesRegex(ValueError, 'boundary placement'):
            tray_native.solve_bar_gap_control(wrong_face_study, bar, origin_mm=0., alpha_range_per_k=(1e-5, 2e-5))

    def test_bar_gap_honors_kernel_rejection_at_either_alpha_endpoint(self):
        study, bar = self.bar_gap_fixture()
        endpoints = (5e-6, 2e-5)
        reference_run = thermal.run
        solve = thermal.solve_expansion
        for rejected in endpoints:
            with self.subTest(rejected=rejected):
                def run(case):
                    if case.alpha_per_k == rejected:
                        def stale_field(current, inputs, conduction):
                            stale = deepcopy(conduction)
                            stale['result']['samples'][-1]['field']['temperature_k'][1] += 1.
                            return solve(current, inputs, stale)

                        with patch.object(thermal, 'solve_expansion', side_effect=stale_field):
                            return reference_run(case)
                    return reference_run(case)

                with patch.object(thermal, 'run', side_effect=run) as called:
                    result = tray_native.solve_bar_gap_control(study, bar, origin_mm=0.,
                                                               alpha_range_per_k=endpoints)
                self.assertEqual({call.args[0].alpha_per_k for call in called.call_args_list},
                                 {bar.alpha_per_k, *endpoints})
                self.assertEqual((result.transfer.status, result.transfer.reason), ('blocked', 'expansion'))
                self.assertEqual(result.clearance.reason, 'transfer')
                self.assertEqual(result.motions, ())
                runs = json.loads(result.raw_report)['additional_alpha_runs']
                diagnostics = {row['alpha_per_k']: row['report']['verdict'] for row in runs}
                self.assertEqual(diagnostics[rejected], 'field_stale')
        for unsupported_range in ((1e-9, 2e-5), (5e-6, 2e-3)):
            with self.subTest(unsupported_range=unsupported_range), self.assertRaisesRegex(
                    thermal.Diagnostic, 'case_out_of_bounds.*alpha_per_k'):
                tray_native.solve_bar_gap_control(study, bar, origin_mm=0., alpha_range_per_k=unsupported_range)

    def test_bar_gap_rejects_inconsistent_stages_before_using_the_integral(self):
        study, bar = self.bar_gap_fixture()
        for changed in ('field', 'integral'):
            with self.subTest(changed=changed):
                report = thermal.run(bar)
                if changed == 'field':
                    stage = report['stages']['conduction']
                    stage['result']['samples'][-1]['field']['temperature_k'][1] += 1.
                else:
                    stage = report['stages']['expansion']
                    stage['result']['samples'][-1]['integral_k_m'] = 0.
                stage['result_sha256'] = structural.digest(stage['result'])
                with patch.object(thermal, 'run', return_value=report):
                    with self.assertRaisesRegex(ValueError, 'inconsistent .* stage'):
                        tray_native.solve_bar_gap_control(study, bar, origin_mm=0., alpha_range_per_k=(1e-5, 1e-5))

    def test_bar_gap_refuses_arithmetic_failure_during_reconstruction(self):
        study, bar = self.bar_gap_fixture()
        report = thermal.run(bar)
        with patch.object(thermal, 'run', return_value=report), \
                patch.object(thermal, 'solve_conduction', side_effect=OverflowError('range')):
            with self.assertRaisesRegex(ValueError, 'inconsistent conduction stage'):
                tray_native.solve_bar_gap_control(study, bar, origin_mm=0., alpha_range_per_k=(1e-5, 1e-5),
                                                  restraint='both_ends_fixed', youngs_modulus_pa=70e9)

    def test_bar_gap_rejects_contradictory_kernel_verdict(self):
        study, bar = self.bar_gap_fixture()
        report = thermal.run(bar)
        self.assertEqual(report['verdict'], 'passed')
        report['verdict'] = 'field_stale'
        with patch.object(thermal, 'run', return_value=report):
            with self.assertRaisesRegex(ValueError, 'inconsistent kernel verdict'):
                tray_native.solve_bar_gap_control(study, bar, origin_mm=0., alpha_range_per_k=(1e-5, 1e-5),
                                                  restraint='both_ends_fixed', youngs_modulus_pa=70e9)

    def test_bar_gap_rejects_rehashed_conduction_scalars(self):
        study, bar = self.bar_gap_fixture()
        for field, delta in (('hot_k', 1.), ('sink_out_w', .0625)):
            with self.subTest(field=field):
                report = thermal.run(bar)
                stage = report['stages']['conduction']
                stage['result']['samples'][-1][field] += delta
                stage['result_sha256'] = structural.digest(stage['result'])
                with patch.object(thermal, 'run', return_value=report):
                    with self.assertRaisesRegex(ValueError, 'inconsistent conduction stage'):
                        tray_native.solve_bar_gap_control(study, bar, origin_mm=0., alpha_range_per_k=(1e-5, 1e-5),
                                                          restraint='both_ends_fixed', youngs_modulus_pa=70e9)

    def test_bar_gap_rejects_rehashed_clearance_inputs(self):
        study, bar = self.bar_gap_fixture()
        for key, value in (('allowance_m', .001), ('expansion_sha256', '0' * 64), ('cold_gap_m', 1.)):
            with self.subTest(key=key):
                report = thermal.run(bar)
                stage = report['stages']['clearance']
                stage['inputs'][key] = value
                stage['dependency_sha256'] = structural.digest(stage['inputs'])
                with patch.object(thermal, 'run', return_value=report):
                    with self.assertRaisesRegex(ValueError, 'inconsistent clearance stage'):
                        tray_native.solve_bar_gap_control(study, bar, origin_mm=0., alpha_range_per_k=(1e-5, 1e-5))

    def test_bar_gap_rejects_stage_sequence_the_kernel_cannot_produce(self):
        study, bar = self.bar_gap_fixture()
        blocked = dict(action='blocked', prior_state='absent')
        for dropped in (('expansion', 'clearance'), ('clearance',)):
            with self.subTest(dropped=dropped):
                report = thermal.run(bar)
                for name in dropped:
                    report['stages'][name] = dict(blocked)
                report['verdict'] = 'failed'
                with patch.object(thermal, 'run', return_value=report):
                    with self.assertRaisesRegex(ValueError, 'inconsistent kernel stage sequence'):
                        tray_native.solve_bar_gap_control(study, bar, origin_mm=0., alpha_range_per_k=(1e-5, 1e-5))
        report = thermal.run(bar)
        report['diagnostic'] = dict(code='field_stale', detail='injected', field=None)
        report['verdict'] = 'field_stale'
        with patch.object(thermal, 'run', return_value=report):
            with self.assertRaisesRegex(ValueError, 'inconsistent kernel stage sequence'):
                tray_native.solve_bar_gap_control(study, bar, origin_mm=0., alpha_range_per_k=(1e-5, 1e-5))

    def test_bar_gap_refuses_input_reconstruction_diagnostic(self):
        study, bar = self.bar_gap_fixture()
        report = thermal.run(bar)
        with patch.object(thermal, 'run', return_value=report), \
                patch.object(thermal, 'conduction_inputs', side_effect=thermal.Diagnostic('case_out_of_bounds', 'x')):
            with self.assertRaisesRegex(ValueError, 'bar gap control refused: inconsistent conduction stage'):
                tray_native.solve_bar_gap_control(study, bar, origin_mm=0., alpha_range_per_k=(1e-5, 1e-5))

    def test_bar_control_reconciles_stages_before_placing_the_field(self):
        source = CASE.thermal.tray.source
        bar = thermal.Case(.004, .01, .01, 100., 12., 300., **thermal.BOUNDARIES,
                           alpha_per_k=1e-5, reference_k=300., restraint=thermal.FREE,
                           cold_gap_m=.001, clearance_allowance_m=0., field_reference=thermal.FIELD_REF)
        report = thermal.run(bar)
        stage = report['stages']['conduction']
        stage['result']['samples'][-1]['hot_k'] += 1.
        stage['result_sha256'] = structural.digest(stage['result'])
        with patch.object(thermal, 'run', return_value=report):
            with self.assertRaisesRegex(ValueError, 'inconsistent conduction stage'):
                solve_bar_control(self.study, source, bar, origin_mm=0.)

    def test_bar_gap_requires_passing_free_bar_verdict_for_fixed_end_pass(self):
        study, bar = self.bar_gap_fixture(gap_mm=.00005, minimum_gap_mm=0.)
        self.assertEqual(thermal.run(bar)['verdict'], 'failed')
        run = tray_native.solve_bar_gap_control(study, bar, origin_mm=0., alpha_range_per_k=(1e-5, 1e-5),
                                               restraint='both_ends_fixed', youngs_modulus_pa=70e9)
        self.assertEqual((run.clearance.status, run.clearance.reason), ('blocked', 'kernel_verdict'))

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
