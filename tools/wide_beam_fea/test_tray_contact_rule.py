"""F10 regressions: every tray limit check must state how exact contact is decided.

The beam rule (model.verdict) treats contact with the limit as inconclusive.
tray_screen._upper_limit passes at margin == 0, and TrayStudy._fit forces an
inspected bay fit to pass even when its displayed margin is negative. Neither
policy is recorded on the result.

These tests do not choose a policy or add a threshold. They require each
margin-bearing Check to carry ``contact_rule`` and require its status at exact
contact to agree with it:

* ``'inclusive'``: contact with the limit passes.
* ``'exclusive'``: contact is not a pass (the beam rule; inconclusive or outside).

All contact values below are exact binary fractions, so margin == 0 exactly.
"""

from dataclasses import replace
import unittest

from tools.wide_beam_fea.test_tray_study import CASE, MOUNT, STEP
from tools.wide_beam_fea.tray_screen import TrayCase, screen_tray
from tools.wide_beam_fea.tray_study import MountOffset, TrayStudy


RULES = ('inclusive', 'exclusive')

# Every check passes with room to spare; each test moves one check onto its limit.
CLEAR = TrayCase(
    hole_offset_mm=.125, hole_limit_mm=.25,
    connector_low_mm=.125, connector_high_mm=.125, chassis_displacement_mm=0., connector_limit_mm=.25,
    heat_in_w=1., heat_out_w=1., storage_rate_w=0., energy_limit_w=.125,
    tray_source_k=300., tray_mapped_k=300., neighbor_source_k=310., neighbor_mapped_k=310.,
    transfer_limit_k=.125, registration_error_mm=0., registration_limit_mm=.125,
    initial_gap_mm=1., tray_displacement_mm=.125, neighbor_displacement_mm=0.,
    coupling_limit_mm=.75, minimum_gap_mm=.5,
)

SCREEN_CONTACT = {
    'fit': dict(hole_offset_mm=.25),
    'stiffness': dict(connector_low_mm=.25, connector_high_mm=.25),
    'energy': dict(heat_out_w=.875),
    'transfer': dict(tray_mapped_k=300.125),
    'registration': dict(registration_error_mm=.125),
    'one_way': dict(tray_displacement_mm=.75, minimum_gap_mm=.25),
    'clearance': dict(tray_displacement_mm=.5),
}


class ContactRuleTests(unittest.TestCase):
    def assert_contact_disposition(self, check, label):
        self.assertEqual(check.margin, 0., f'{label}: control did not reach exact contact')
        rule = getattr(check, 'contact_rule', None)
        self.assertIn(rule, RULES, f'{label}: contact rule not recorded on the check')
        if rule == 'inclusive':
            self.assertEqual(check.status, 'pass', f'{label}: inclusive rule but contact did not pass')
        else:
            self.assertNotIn(check.status, ('pass', 'fail'),
                             f'{label}: exclusive rule but contact was decided as {check.status}')

    def test_clear_control_passes_every_check(self):
        screen = screen_tray(CLEAR)
        for name in SCREEN_CONTACT:
            with self.subTest(check=name):
                self.assertEqual(getattr(screen, name).status, 'pass')

    def test_each_screen_check_records_and_applies_its_contact_rule(self):
        for name, edit in SCREEN_CONTACT.items():
            with self.subTest(check=name):
                self.assert_contact_disposition(getattr(screen_tray(replace(CLEAR, **edit)), name), name)

    def test_measured_fit_evidence_at_exact_contact(self):
        from tools.wide_beam_fea.tray_native import Reading, measured_fit_evidence

        study = TrayStudy(CASE, 'r1', 'parent', STEP.read_bytes())
        # Bound = value + expanded uncertainty = .25 = CASE.fit_limit_mm.
        evidence = measured_fit_evidence(study, ((MOUNT, Reading(.125, .125, 'gauge', 'cal')),))
        fit = study.evaluate(fit=evidence).fit
        self.assertEqual((fit.scope, fit.value), ('declared_reading', .25))
        self.assert_contact_disposition(fit, 'measured_fit_evidence')

    def test_measured_stiffness_evidence_at_exact_contact(self):
        from tools.wide_beam_fea.tray_native import Reading, measured_stiffness_evidence

        study = TrayStudy(CASE, 'r1', 'parent', STEP.read_bytes())
        # Interval (.125 - .0625 - .0625, .125 + .0625 + .0625) = (0, .25); limit .25.
        evidence = measured_stiffness_evidence(study, (Reading(.125, .0625, 'gauge', 'cal'),),
                                               Reading(0., .0625, 'gauge', 'cal'))
        stiffness = study.evaluate(stiffness=evidence).stiffness
        self.assertEqual((stiffness.scope, stiffness.interval), ('declared_reading', (0., .25)))
        self.assert_contact_disposition(stiffness, 'measured_stiffness_evidence')

    def test_forged_inspected_bay_fit_cannot_claim_inspected_scope(self):
        from tools.wide_beam_fea.tray_native import InspectedBayFit

        case = replace(CASE, bay_spec_sha256='a' * 64)
        study = TrayStudy(case, 'r1', 'parent', STEP.read_bytes())
        # Bypassing __init__ yields a record no fresh STEP inspection reproduces.
        evidence = object.__new__(InspectedBayFit)
        for name, value in (('binding', study.binding), ('offsets', (MountOffset(MOUNT, 0.),)),
                            ('source_id', 'equipment-bay-report:control'), ('failure_reason', None),
                            ('raw_report', b'{}')):
            object.__setattr__(evidence, name, value)
        fit = study.evaluate(fit=evidence).fit
        self.assertNotEqual(fit.status, 'pass')
        self.assertNotEqual(fit.scope, 'inspected_bay_fit')

    def test_inspected_bay_fit_never_passes_with_an_unexplained_negative_margin(self):
        from copy import deepcopy
        from unittest.mock import patch

        from backend.vendor.mirum_kernel import inspection
        from tools.wide_beam_fea.test_tray_native import bay_fixture
        from tools.wide_beam_fea.tray_native import bay_fit_evidence

        study, design, report = bay_fixture()
        # An inspector pass whose eight-decimal displayed offset sits just above the
        # tolerance (kernel roundoff). The same report is returned on re-inspection.
        rounded = deepcopy(report)
        rounded['mounting']['correspondences'][0]['offset_mm'] = design.alignment_tolerance + 4e-9
        with patch.object(inspection, 'inspect_step', side_effect=lambda *_: deepcopy(rounded)):
            evidence = bay_fit_evidence(study, design, rounded)
            fit = study.evaluate(fit=evidence, design=design).fit
        self.assertEqual(fit.scope, 'inspected_bay_fit')
        self.assertIn(getattr(fit, 'contact_rule', None), RULES, 'bay fit contact rule not recorded')
        self.assertEqual((fit.status, fit.reason), ('pass', 'inspector_pass_displayed_margin_rounded'))
        # Outside the patched inspector, the fresh STEP read no longer reproduces the report.
        self.assertEqual(study.evaluate(fit=evidence, design=design).fit.status, 'invalid')


if __name__ == '__main__':
    unittest.main()
