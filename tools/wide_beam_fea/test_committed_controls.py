"""Replay the five archived controls with the standard library (handbook Appendix B).

Run from the repository root with python -m unittest tools.wide_beam_fea.test_committed_controls.
Fresh solver and raw artifact checks run separately through cad_evaluations.wide_beam.
"""
from hashlib import sha256
import json
from pathlib import Path
import unittest


EVALUATIONS = Path(__file__).resolve().parents[2] / "docs" / "cad-evaluations"
ARCHIVE = EVALUATIONS / "wide-beam-cli-evidence"
CONTROLS = (
    ("weak", EVALUATIONS / "wide-beam-evidence/6mm.step", 6, "fail"),
    ("lower-interior", ARCHIVE / "lower-interior.step", 6.25, "fail"),
    ("borderline", ARCHIVE / "borderline.step", 6.56162, "inconclusive"),
    ("alternate", ARCHIVE / "alternate.step", 7.25, "pass"),
    ("reference", EVALUATIONS / "wide-beam-evidence/8mm.step", 8, "pass"),
)


class CommittedControlTests(unittest.TestCase):
    def test_archived_geometry_receipts_and_decisions(self):
        manifest = json.loads((ARCHIVE / "verification.json").read_text())
        for name, step, depth, expected in CONTROLS:
            with self.subTest(control=name):
                receipt = json.loads((ARCHIVE / f"{name}.json").read_text())
                sample = manifest["samples"][name]
                digest = receipt.pop("receipt_sha256")
                canonical = json.dumps(receipt, sort_keys=True, separators=(",", ":"), allow_nan=False)
                self.assertEqual(sha256(canonical.encode()).hexdigest(), digest)
                self.assertEqual(sample["receipt_sha256"], digest)
                step_hash = sha256(step.read_bytes()).hexdigest()
                self.assertEqual(sample["step_sha256"], step_hash)
                self.assertEqual(receipt["binding"]["step_sha256"], step_hash)

                series = []
                for solver, count in (("primary", 4), ("reference", 3)):
                    runs = receipt[solver]
                    self.assertEqual(len(runs), count)
                    for run in runs:
                        self.assertEqual(run["step_sha256"], step_hash)
                    series.append([run["mean_tip_displacement_mm"] for run in runs])
                primary, reference = series
                estimate = primary[-1]
                allowance = max(0.001, 2 * abs(estimate - primary[-2]),
                                2 * abs(reference[-1] - reference[-2]), abs(estimate - reference[-1]))
                low, high = estimate - allowance, estimate + allowance
                measured = receipt["measurement"]
                self.assertEqual([low, high], measured["displacement_interval_mm"])
                self.assertEqual(estimate, measured["displacement_mm"])
                self.assertEqual(allowance, measured["numerical_uncertainty_mm"])
                self.assertEqual(0.5 - estimate, measured["signed_margin_mm"])
                self.assertAlmostEqual(4 * 50 * 100**3 / (70000 * 20 * depth**3),
                                       measured["euler_bernoulli_mm"], delta=1e-10)
                verdict = "inconclusive"
                if high < 0.5:
                    verdict = "pass"
                elif low > 0.5:
                    verdict = "fail"
                self.assertEqual(verdict, expected)
                self.assertEqual(receipt["status"], expected)
                self.assertEqual(measured["status"], expected)
