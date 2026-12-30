"""Digital controls with exact, intentionally simple observables."""

from dataclasses import replace
from hashlib import sha256
from pathlib import Path
import unittest

from tools.wide_beam_fea import tray_thermal
from tools.wide_beam_fea.tray_study import (
    AssemblyCase, Connector, Datum, FitEvidence, Joint, Mount, MountOffset,
    Occurrence, Payload, Region, StiffnessEvidence, Stock, TrayStudy,
)
from tools.wide_beam_fea.tray_thermal import (
    Exposure, FieldWitness, GapSite, TemperatureField, ThermalCase, ThermalEvidence,
)


FIXTURES = Path('docs/cad-evaluations/wide-beam-evidence')
STEP = FIXTURES / '8mm.step'  # Opaque bytes for the binding controls.
TRAY = Occurrence('tray', 'tray-design-r1', 'tray-supplier-r1')
CHASSIS = Occurrence('chassis', 'chassis-design-r1', 'chassis-supplier-r1')
MODULE = Occurrence('module', 'module-design-r1', 'module-supplier-r1')
MOUNT = Mount(Region('module', 'h1'), Region('tray', 'module-h1'))
TRAY_SURFACE = Region('tray', 'lip')
NEIGHBOR_SURFACE = Region('chassis', 'facing-wall')
TRAY_SOURCE = Region('tray', 'axial-temperature')
NEIGHBOR_SOURCE = Region('chassis', 'axial-temperature')
CASE = AssemblyCase(
    occurrences=(TRAY, CHASSIS, MODULE), tray_occurrence='tray',
    datum=Datum('assembly-xyz', Region('chassis', 'datum-A')),
    mounts=(MOUNT,), fit_limit_mm=0.25,
    joints=(Joint(Region('tray', 'mount-A'), Region('chassis', 'mount-A'),
                  (0., 0., 0.), 'fastener-A', 'axial-spring', 5., 0.2, 0.01),),
    stock=Stock('stock-A', 'test-material', 4.),
    payload=Payload(Region('module', 'footprint'), 1., (1., 2., 3.), (0., 0., -10.)),
    connector=Connector(Region('tray', 'connector'), '+Z', 'area_mean', 0.25),
    thermal=ThermalCase(
        tray=GapSite(TRAY_SURFACE, NEIGHBOR_SOURCE, 1., 300.),
        neighbor=GapSite(NEIGHBOR_SURFACE, TRAY_SOURCE, 2., 310.), axis='+X',
        exposure=Exposure('steady-control', Region('tray', 'heater'),
                          Region('chassis', 'sink'), 300., 12., 'constant-properties', None),
        energy_limit_w=0.125, transfer_limit_k=0.125, registration_limit_mm=0.125,
        coupling_limit_mm=0.75, minimum_gap_mm=0.375,
    ),
)


class TrayStudyTests(unittest.TestCase):
    def setUp(self):
        self.study = TrayStudy(CASE, 'r1', 'parent', STEP.read_bytes())
        binding = self.study.binding
        self.fit = FitEvidence(binding, (MountOffset(MOUNT, 0.125),), 'digital-control')
        self.stiffness = StiffnessEvidence(binding, (1.125, 1.25), 1., 'digital-control')
        # Independently defined linear fields T(x) = T(0) + 2x in the datum.
        tray_field = TemperatureField(binding, TRAY_SOURCE, (0., 4.), (310., 318.), 'linear-control')
        neighbor_field = TemperatureField(binding, NEIGHBOR_SOURCE, (0., 4.), (300., 308.), 'linear-control')
        self.thermal = ThermalEvidence(
            binding, 0.75, 0.25, 12., 0.,
            FieldWitness(neighbor_field, 1.5, 303.), FieldWitness(tray_field, 1.5, 313.),
        )

    def test_fit_failure_and_weak_fitting_control_are_independent(self):
        shifted = replace(self.fit, offsets=(MountOffset(MOUNT, 0.375),))
        fit_result = self.study.evaluate(fit=shifted, stiffness=self.stiffness)
        weak = replace(self.stiffness, connector_interval_mm=(0.5, 0.625))
        weak_result = self.study.evaluate(fit=self.fit, stiffness=weak)
        self.assertEqual((fit_result.fit.status, fit_result.stiffness.status), ('fail', 'pass'))
        self.assertEqual((weak_result.fit.status, weak_result.stiffness.status), ('pass', 'fail'))
        self.assertEqual(weak_result.stiffness.interval, (0.375, 0.5))
        self.assertIs(fit_result.fit_evidence, shifted)
        self.assertIs(weak_result.stiffness_evidence, weak)

    def test_case_edits_and_exact_revision_parent_and_step_invalidate_old_evidence(self):
        joint = replace(CASE.joints[0], position_mm=(1., 0., 0.))
        for case in (
            replace(CASE, joints=(joint,)),
            replace(CASE, payload=replace(CASE.payload, mass_kg=2.)),
            replace(CASE, stock=replace(CASE.stock, stock_id='stock-B')),
            replace(CASE, datum=replace(CASE.datum, frame_id='other-frame')),
            replace(CASE, occurrences=(TRAY, CHASSIS, replace(MODULE, supplier_revision='r2'))),
            replace(CASE, thermal=replace(CASE.thermal, coupling_limit_mm=0.5)),
        ):
            with self.subTest(case=case):
                changed = replace(self.study, case=case)
                self.assertEqual(changed.evaluate(stiffness=self.stiffness).stiffness.status, 'stale')
        for changed in (replace(self.study, revision_id='r2'), replace(self.study, parent_revision_id='p2'),
                        replace(self.study, step=(FIXTURES / '6mm.step').read_bytes())):
            result = changed.evaluate(fit=self.fit, stiffness=self.stiffness, thermal=self.thermal)
            self.assertEqual((result.fit.status, result.stiffness.status), ('stale', 'stale'))
            self.assertEqual(result.thermal.clearance.reason, 'stale_thermal_evidence')
        self.assertEqual(self.study.binding.step_sha256, sha256(STEP.read_bytes()).hexdigest())

    def test_declarations_reject_unknown_region_and_ambiguous_mounts(self):
        bad_load = replace(CASE.payload, region=Region('undeclared', 'footprint'))
        for case in (replace(CASE, payload=bad_load), replace(CASE, mounts=(MOUNT, MOUNT)),
                     replace(CASE, stock=replace(CASE.stock, thickness_mm=float('nan'))),
                     replace(CASE, connector=replace(CASE.connector, averaging='node_mean'))):
            with self.subTest(case=case), self.assertRaises(ValueError):
                replace(self.study, case=case)

    def test_fit_requires_full_unique_coverage(self):
        for offsets in ((), self.fit.offsets * 2,
                        (MountOffset(Mount(MOUNT.part, Region('tray', 'wrong-hole')), 0.),)):
            self.assertEqual(self.study.evaluate(fit=replace(self.fit, offsets=offsets)).fit.status, 'invalid')
        missing_hole = replace(self.fit, offsets=(MountOffset(MOUNT, None),))
        self.assertEqual(self.study.evaluate(fit=missing_hole).fit.status, 'fail')

    def test_scope_labels_come_only_from_an_allowlist_of_exact_types(self):
        class LabelledFit(FitEvidence):
            scope = 'inspected_bay_fit'

        class LabelledStiffness(StiffnessEvidence):
            scope = 'declared_reading'

        class RenamedFit(FitEvidence):
            pass

        fit = LabelledFit(self.study.binding, self.fit.offsets, 'caller')
        stiffness = LabelledStiffness(self.study.binding, (1.125, 1.25), 1., 'caller')
        result = self.study.evaluate(fit=fit, stiffness=stiffness)
        self.assertEqual((result.fit.status, result.fit.reason), ('invalid', 'unrecognized_fit_evidence_type'))
        self.assertEqual((result.stiffness.status, result.stiffness.reason),
                         ('invalid', 'unrecognized_stiffness_evidence_type'))
        self.assertNotIn(result.fit.scope, ('inspected_bay_fit', 'declared_reading', 'declared_control'))
        self.assertNotIn(result.stiffness.scope, ('beam_idealization', 'declared_reading', 'declared_control'))
        renamed = self.study.evaluate(fit=RenamedFit(self.study.binding, self.fit.offsets, 'caller')).fit
        self.assertEqual(renamed.status, 'invalid')
        plain = self.study.evaluate(fit=self.fit, stiffness=self.stiffness)
        self.assertEqual((plain.fit.scope, plain.stiffness.scope), ('declared_control', 'declared_control'))

    def test_relative_motion_transfers_profile_and_reports_clearance(self):
        result = self.study.evaluate(fit=self.fit, thermal=self.thermal).thermal
        self.assertEqual(result.tray.source_coordinate_mm, 1.5)
        self.assertEqual(result.neighbor.source_coordinate_mm, 1.5)
        self.assertEqual(result.tray.temperature_k, 303.)
        self.assertEqual(result.neighbor.temperature_k, 313.)
        self.assertEqual(result.tray.delta_temperature_k, 3.)
        self.assertEqual(result.neighbor.delta_temperature_k, 3.)
        self.assertEqual((result.registration.value, result.transfer.value), (0., 0.))
        self.assertEqual((result.clearance.status, result.clearance.value), ('blocked', 0.5))

        self.assertEqual(result.clearance.reason, 'unsupported_thermal_coupling')
        self.assertEqual(result.one_way.status, 'unsupported')
        self.assertEqual(result.registration.scope, 'declared_witness')

    def test_transfer_requires_current_field_registration_and_domain(self):
        tray = self.thermal.tray
        stale = replace(tray.field, binding=replace(self.study.binding, revision_id='old'))
        for changed, reason in (
            (replace(tray, field=stale), 'stale_temperature_field'),
            (replace(tray, field=replace(tray.field, x_mm=(1.75, 4.))), 'field_out_of_domain'),
        ):
            result = self.study.evaluate(fit=self.fit, thermal=replace(self.thermal, tray=changed)).thermal
            self.assertEqual(result.transfer.reason, reason)
            self.assertEqual(result.clearance.status, 'blocked')
        misregistered = replace(self.thermal, tray=replace(tray, source_coordinate_mm=1.25))
        result = self.study.evaluate(fit=self.fit, thermal=misregistered).thermal
        self.assertEqual(result.registration.status, 'fail')
        self.assertEqual(result.clearance.status, 'blocked')

    def test_transient_balance_uses_storage_over_declared_interval(self):
        # A 4 J/K control rises by 4 K in two seconds under 12 W in, 4 W out.
        window = tray_thermal.HeatWindow(1., 3., 'test-volume')
        transient = replace(CASE.thermal, exposure=replace(CASE.thermal.exposure, time_s=3.,
                                                           heat_input_window=window))
        study = replace(self.study, case=replace(CASE, thermal=transient))
        inventory = tray_thermal.HeatInventory(1., 3., 4. * (302. - 300.), 4. * (306. - 300.), 'test-volume')
        state = replace(self.thermal, binding=study.binding, heat_out_w=4., storage_rate_w=None,
                        inventory=inventory, heat_output_window=window)
        check = study.evaluate(thermal=state).thermal.energy
        self.assertEqual((check.status, check.value, check.scope), ('pass', 0., 'interval_heat_balance'))
        missing = study.evaluate(thermal=replace(state, inventory=None, storage_rate_w=8.)).thermal.energy
        self.assertEqual((missing.status, missing.reason), ('missing', 'heat_inventory_required'))
        wrong_time = replace(state, inventory=replace(inventory, end_s=2.))
        self.assertEqual(study.evaluate(thermal=wrong_time).thermal.energy.reason, 'invalid_heat_inventory')
        for edits in (dict(inventory=replace(inventory, start_s=2., end_energy_j=inventory.start_energy_j + 8.)),
                      dict(heat_output_window=replace(window, start_s=2.)),
                      dict(heat_output_window=replace(window, control_volume_id='other-volume')),
                      dict(inventory=replace(inventory, control_volume_id='other-volume'))):
            with self.subTest(edits=edits):
                check = study.evaluate(thermal=replace(state, **edits)).thermal.energy
                self.assertEqual((check.status, check.reason), ('invalid', 'heat_accounting_window_mismatch'))
        changed_start = replace(transient, exposure=replace(transient.exposure,
                                                           heat_input_window=replace(window, start_s=2.)))
        changed_study = replace(study, case=replace(study.case, thermal=changed_start))
        self.assertEqual(changed_study.evaluate(thermal=state).thermal.energy.status, 'stale')
        omitted = replace(state, inventory=replace(inventory, end_energy_j=inventory.start_energy_j))
        failed = study.evaluate(thermal=omitted).thermal.energy
        self.assertEqual((failed.status, failed.value), ('fail', 8.))
        overflow = replace(state, inventory=replace(inventory, start_energy_j=-10**308, end_energy_j=10**308))
        self.assertEqual(study.evaluate(thermal=overflow).thermal.energy.status, 'invalid')

    def test_transient_balance_requires_a_shared_accounting_window(self):
        transient = replace(CASE.thermal, exposure=replace(CASE.thermal.exposure, time_s=3.))
        study = replace(self.study, case=replace(CASE, thermal=transient))
        for start, energy in ((1., 16.), (2., 8.)):
            with self.subTest(start=start):
                inventory = tray_thermal.HeatInventory(start, 3., 0., energy)
                state = replace(self.thermal, binding=study.binding, heat_out_w=4., storage_rate_w=None,
                                inventory=inventory)
                check = study.evaluate(thermal=state).thermal.energy
                self.assertEqual((check.status, check.reason), ('missing', 'heat_accounting_window_required'))

    def test_transient_balance_preserves_a_one_joule_change_at_large_baseline(self):
        window = tray_thermal.HeatWindow(0, 1, 'test-volume')
        exposure = replace(CASE.thermal.exposure, time_s=1, heat_input_window=window)
        study = replace(self.study, case=replace(CASE, thermal=replace(CASE.thermal, exposure=exposure)))
        for start in (2**53, float(2**53)):
            with self.subTest(start_type=type(start)):
                inventory = tray_thermal.HeatInventory(0, 1, start, 2**53 + 1, 'test-volume')
                state = replace(self.thermal, binding=study.binding, storage_rate_w=None,
                                inventory=inventory, heat_output_window=window)
                check = study.evaluate(thermal=state).thermal.energy
                self.assertEqual((check.status, check.value, check.margin), ('fail', -1., -.875))

    def test_steady_case_keeps_its_original_binding(self):
        self.assertEqual(self.study.binding.case_sha256,
                         '9072c95f21f51ff31027e5ca011c9fa1721d82e1ceba4a3c04e6b312a2e0cd7a')

    def test_contact_takes_precedence_over_transfer_and_gap_requirements(self):
        for motion in (1.25, 1.5):
            changed = replace(self.thermal, tray_motion_mm=motion,
                              tray=replace(self.thermal.tray, field=replace(self.thermal.tray.field,
                                                                           x_mm=(3., 4.))))
            result = self.study.evaluate(fit=self.fit, thermal=changed).thermal
            self.assertEqual(result.transfer.reason, 'field_out_of_domain')
            self.assertEqual((result.one_way.status, result.one_way.reason), ('outside_one_way', 'predicted_contact'))
            self.assertEqual(result.clearance.status, 'blocked')
            self.assertLessEqual(result.clearance.value, 0.)
