"""Exercise tray adapters with the committed bay catalog and axial bar model."""

from dataclasses import replace
import json
from pathlib import Path
import unittest

from backend.vendor.mirum_kernel import parse_design, thermal
from tools.wide_beam_fea.test_tray_study import CASE, STEP
from tools.wide_beam_fea.tray_native import bay_fit_evidence, solve_bar_control
from tools.wide_beam_fea.tray_study import Mount, Occurrence, Region, TrayStudy
from tools.wide_beam_fea.tray_thermal import FieldWitness, ThermalEvidence


CATALOG = Path('backend/engineering/fixtures/equipment_bay')


class TrayNativeTests(unittest.TestCase):
    def bay_fixture(self, shifted):
        design = parse_design((CATALOG / 'design.json').read_bytes(), substitution=(
            (CATALOG / 'supplier.json').read_bytes() if shifted else None))
        mounts = tuple(Mount(Region(module.id, hole), Region(design.tray.id, f'{module.id}.{hole}'))
                       for module in design.modules for hole, _ in design.module_holes)
        part_revisions = tuple(Occurrence(row.id, '@'.join(row.definition), row.definition[1])
                               for row in design.occurrences)
        case = replace(CASE, occurrences=(CASE.occurrences[1], *part_revisions),
                       mounts=mounts, fit_limit_mm=design.alignment_tolerance,
                       payload=replace(CASE.payload, region=Region(design.modules[0].id, 'fixture-footprint')))
        study = TrayStudy(case, 'shifted' if shifted else 'original', None, STEP.read_bytes())
        # Protocol fixture. Offsets come from the committed design and substitution.
        tray = next(part for part in design.definitions if part.key == design.tray.definition)
        rows = []
        from math import dist

        for module in design.modules:
            part = next(part for part in design.definitions if part.key == module.definition)
            for hole, _ in design.module_holes:
                tray_hole = f'{module.id}.{hole}'
                offset = dist(module.to_assembly_xy(dict(part.holes)[hole]), dict(tray.holes)[tray_hole])
                rows.append(dict(occurrence_id=module.id, module_hole_id=hole, tray_hole_id=tray_hole,
                                 offset_mm=offset, tolerance_mm=design.alignment_tolerance,
                                 outcome='pass' if offset <= design.alignment_tolerance else 'fail',
                                 definition_id=module.definition[0], revision=module.definition[1]))
        report = dict(schema_version=1, assembly_id=design.id, tray_occurrence_id=design.tray.id,
                      inputs=design.inputs, step=dict(bytes=len(study.step), sha256=study.binding.step_sha256),
                      units='mm', frame='assembly XY, projected along +Z', envelope={'outcome': 'pass'},
                      mounting={'correspondences': rows}, diagnostics=[], outcome='fail' if shifted else 'pass')
        return study, design, report

    def test_bay_receipt_keeps_nominal_and_shifted_diagnostics_distinct(self):
        for shifted in (False, True):
            study, design, report = self.bay_fixture(shifted)
            evidence = bay_fit_evidence(study, design, report)
            result = study.evaluate(fit=evidence)
            self.assertEqual(result.fit.status, 'fail' if shifted else 'pass')
            self.assertEqual(result.fit.value, 2. if shifted else 0.)
            self.assertEqual(len(evidence.offsets), 40)
            self.assertEqual(json.loads(evidence.raw_report), report)

    def test_bay_receipt_refuses_wrong_bytes_inputs_revisions_and_coverage(self):
        study, design, report = self.bay_fixture(False)
        edits = (
            {'step': {**report['step'], 'sha256': '0' * 64}},
            {'inputs': {**report['inputs'], 'substitution_sha256': '0' * 64}},
            {'mounting': {'correspondences': report['mounting']['correspondences'][:-1]}},
        )
        for edit in edits:
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                bay_fit_evidence(study, design, {**report, **edit})
        altered = replace(study, case=replace(study.case, occurrences=tuple(
            replace(row, part_revision='changed') if row.id == 'module-01' else row
            for row in study.case.occurrences)))
        with self.assertRaises(ValueError):
            bay_fit_evidence(altered, design, report)

    def test_bar_control_drives_tray_transfer_on_a_non_knot_and_retains_free_expansion(self):
        study = TrayStudy(CASE, 'axial-control', None, STEP.read_bytes())
        # 4 mm run, 2 K/mm gradient by P/(k A), referenced to its cold end.
        bar = thermal.Case(.004, .01, .01, 100., 20., 300., **thermal.BOUNDARIES,
                           alpha_per_k=1e-5, reference_k=300., restraint=thermal.FREE,
                           cold_gap_m=.001, clearance_allowance_m=0., field_reference=thermal.FIELD_REF)
        neighbor = solve_bar_control(study, CASE.thermal.tray.source, bar, origin_mm=0.)
        tray = solve_bar_control(study, CASE.thermal.neighbor.source, replace(bar, sink_k=310.), origin_mm=0.)
        x_mm = 1.625
        evidence = ThermalEvidence(study.binding, .875, .25, 12., 0.,
                                   FieldWitness(neighbor.field, x_mm, 300. + 2 * x_mm),
                                   FieldWitness(tray.field, 3. - x_mm, 310. + 2 * (3. - x_mm)))
        result = study.evaluate(thermal=evidence).thermal
        self.assertEqual(result.transfer.status, 'pass')
        self.assertAlmostEqual(result.tray.temperature_k, 303.25)
        self.assertAlmostEqual(result.neighbor.temperature_k, 312.75)
        report = json.loads(neighbor.raw_report)
        self.assertEqual(report['verdict'], 'passed')
        expansion = report['stages']['expansion']['result']['samples'][-1]['expansion_m']
        self.assertAlmostEqual(expansion, 1e-5 * .004 * (8. / 2), places=12)
        blocked = solve_bar_control(study, CASE.thermal.tray.source,
                                    replace(bar, restraint='both_ends_fixed'), origin_mm=0.)
        self.assertEqual(json.loads(blocked.raw_report)['verdict'], 'unsupported_restraint')
        self.assertIsNone(blocked.field)
