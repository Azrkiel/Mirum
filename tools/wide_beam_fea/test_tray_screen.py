"""Fictional inputs for the bounded §20.1 screen."""

from dataclasses import replace
import unittest

from tools.wide_beam_fea.tray_screen import TrayCase, screen_tray


BASELINE = TrayCase(
    hole_offset_mm=0.125,
    hole_limit_mm=0.25,
    connector_low_mm=1.125,
    connector_high_mm=1.25,
    chassis_displacement_mm=1.0,
    connector_limit_mm=0.25,
    heat_in_w=12.0,
    heat_out_w=8.0,
    storage_rate_w=4.0,
    energy_limit_w=0.125,
    tray_source_k=310.0,
    tray_mapped_k=310.125,
    neighbor_source_k=300.0,
    neighbor_mapped_k=299.875,
    transfer_limit_k=0.125,
    registration_error_mm=0.0625,
    registration_limit_mm=0.125,
    initial_gap_mm=1.0,
    tray_displacement_mm=0.75,
    neighbor_displacement_mm=0.25,
    coupling_limit_mm=0.75,
    minimum_gap_mm=0.375,
)


class TrayScreenTests(unittest.TestCase):
    def screen(self, **overrides):
        return screen_tray(replace(BASELINE, **overrides))

    def test_baseline_reports_separate_relative_observables(self):
        result = self.screen()
        for name in ('fit', 'stiffness', 'energy', 'transfer', 'registration',
                     'one_way', 'clearance'):
            self.assertEqual(getattr(result, name).status, 'pass', name)
        self.assertEqual(result.stiffness.value, 0.25)
        self.assertEqual(result.stiffness.margin, 0.0)
        self.assertEqual(result.one_way.value, 0.5)
        self.assertEqual(result.clearance.value, 0.5)
        self.assertEqual(result.clearance.margin, 0.125)

    def test_shifted_hole_precedes_stiffness_even_with_same_payload_response(self):
        result = self.screen(hole_offset_mm=0.375)
        self.assertEqual(result.fit.status, 'fail')
        self.assertEqual(result.stiffness.status, 'blocked')
        self.assertEqual(result.clearance.status, 'blocked')

    def test_fitting_weak_control_fails_stiffness(self):
        result = self.screen(connector_low_mm=0.5, connector_high_mm=0.625)
        self.assertEqual(result.fit.status, 'pass')
        self.assertEqual(result.stiffness.status, 'fail')
        self.assertEqual(result.stiffness.value, 0.5)
        self.assertEqual(result.clearance.status, 'pass')

    def test_stiffness_range_crossing_limit_is_inconclusive(self):
        result = self.screen(connector_low_mm=0.5, connector_high_mm=1.5)
        self.assertEqual(result.stiffness.status, 'inconclusive')
        self.assertEqual(result.stiffness.interval, (0.0, 0.5))

    def test_open_gap_can_fail_clearance_without_contact(self):
        result = self.screen(minimum_gap_mm=0.625)
        self.assertEqual(result.one_way.status, 'pass')
        self.assertEqual(result.clearance.status, 'fail')
        self.assertEqual(result.clearance.margin, -0.125)

    def test_contact_and_penetration_invalidate_one_way_at_zero_or_below(self):
        for movement in (1.25, 1.375):
            with self.subTest(movement=movement):
                result = self.screen(tray_displacement_mm=movement,
                                     minimum_gap_mm=0.0, coupling_limit_mm=None)
                self.assertEqual(result.one_way.status, 'outside_one_way')
                self.assertEqual(result.one_way.reason, 'predicted_contact')
                self.assertEqual(result.clearance.status, 'blocked')
                self.assertLessEqual(result.clearance.value, 0.0)

    def test_initial_contact_invalidates_even_if_final_gap_opens(self):
        result = self.screen(initial_gap_mm=0.0, tray_displacement_mm=0.0)
        self.assertEqual(result.one_way.reason, 'predicted_contact')
        self.assertEqual(result.clearance.value, 0.25)
        self.assertEqual(result.clearance.status, 'blocked')

    def test_open_gap_outside_coupling_bound_in_both_directions(self):
        for movement in (0.75, -0.25):
            with self.subTest(movement=movement):
                result = self.screen(tray_displacement_mm=movement,
                                     coupling_limit_mm=0.375)
                self.assertEqual(result.one_way.status, 'outside_one_way')
                self.assertEqual(result.one_way.reason, 'gap_change_exceeds_limit')
                self.assertEqual(result.clearance.status, 'blocked')
                self.assertGreater(result.clearance.value, 0.0)

    def test_energy_balance_includes_signed_storage_and_keeps_signed_residual(self):
        result = self.screen(storage_rate_w=4.25)
        self.assertEqual(result.energy.value, -0.25)
        self.assertEqual(result.energy.status, 'fail')
        self.assertEqual(result.transfer.status, 'pass')
        self.assertEqual(result.one_way.status, 'blocked')
        self.assertIsNone(result.clearance.value)
        self.assertEqual(self.screen(heat_out_w=16.0, storage_rate_w=-4.0).energy.value, 0.0)

    def test_transfer_errors_do_not_cancel_or_hide_registration_errors(self):
        result = self.screen(tray_mapped_k=310.25, neighbor_mapped_k=299.75,
                             registration_error_mm=0.25)
        self.assertEqual(result.energy.status, 'pass')
        self.assertEqual(result.transfer.status, 'fail')
        self.assertEqual(result.transfer.value, 0.25)
        self.assertEqual(result.registration.status, 'fail')
        self.assertEqual(result.clearance.status, 'blocked')
        self.assertEqual(self.screen(registration_error_mm=0.25).one_way.status, 'blocked')

    def test_missing_inputs_are_not_filled_in(self):
        result = self.screen(connector_limit_mm=None, storage_rate_w=None,
                             tray_mapped_k=None)
        self.assertEqual(result.fit.status, 'pass')
        for name, field in (('stiffness', 'connector_limit_mm'),
                            ('energy', 'storage_rate_w'), ('transfer', 'tray_mapped_k')):
            with self.subTest(name=name):
                check = getattr(result, name)
                self.assertEqual(check.status, 'missing')
                self.assertEqual(check.fields, (field,))
        self.assertEqual(result.clearance.status, 'blocked')
        result = self.screen(minimum_gap_mm=None)
        self.assertEqual(result.one_way.status, 'pass')
        self.assertEqual(result.clearance.status, 'missing')
        result = self.screen(coupling_limit_mm=None)
        self.assertEqual(result.one_way.status, 'missing')
        self.assertEqual(result.clearance.status, 'blocked')
        self.assertEqual(screen_tray(TrayCase()).fit.status, 'missing')

    def test_invalid_values_and_overflow_cannot_produce_a_pass(self):
        for field, value, check in (
            ('hole_limit_mm', -1.0, 'fit'),
            ('hole_offset_mm', True, 'fit'),
            ('registration_error_mm', -1.0, 'registration'),
            ('heat_in_w', float('nan'), 'energy'),
            ('tray_source_k', float('inf'), 'transfer'),
            ('connector_low_mm', 2.0, 'stiffness'),
            ('heat_in_w', 10 ** 1000, 'energy'),
        ):
            with self.subTest(field=field):
                self.assertEqual(getattr(self.screen(**{field: value}), check).status,
                                 'invalid')
        self.assertEqual(self.screen(heat_out_w=-1e308, heat_in_w=1e308).energy.status,
                         'invalid')
