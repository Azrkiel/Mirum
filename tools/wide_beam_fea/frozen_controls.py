"""Capture fresh frozen-suite control results in Mirum's original Linux image."""

import asyncio
import hashlib
import json
from pathlib import Path
import tempfile

from cad_evaluations import stiffness
from cad_evaluations.cases import SUITE_ID, all_cases, suite_digest
from cad_evaluations.geometry import grade_step, make_example
from vendor.mirum_kernel.beam_fea import solve_cantilever


MECHANICAL_SHA = "eaacde2bd78072d6d347ec2b854b50c15fd897217156598b43919e9b5a2b2850"
STIFFNESS_SHA = "c8ae4a6cd1a9f8659ad3c663a7ba07f20470108dd43f3e7e27b3acd41fcc3870"


def mechanical_controls():
    assert suite_digest() == MECHANICAL_SHA
    reports = []
    with tempfile.TemporaryDirectory() as work:
        path = Path(work) / "control.step"
        for case in all_cases():
            variants = ("reference", "starter") if case.track == "repair" else ("reference",)
            for variant in variants:
                make_example(case, path, variant)
                result = grade_step(case, path)
                assert result["status"] == "scored" and result["passed"] == (variant == "reference")
                assert result["step_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
                if variant == "reference":
                    assert result["score"] == 1.0
                else:
                    assert result["score"] < 1.0
                reports.append({"case": case.id, "variant": variant, "score": result["score"],
                                "step_sha256": result["step_sha256"], "passed": result["passed"],
                                "failed_checks": [check["id"] for check in result["checks"] if not check["passed"]]})
    return {"contract": SUITE_ID, "contract_sha256": MECHANICAL_SHA, "controls": reports}


async def stiffness_controls():
    assert stiffness.brief()["case_sha256"] == STIFFNESS_SHA
    reports = {}
    for variant, status in (("reference", "pass"), ("weak", "fail"), ("borderline", "inconclusive")):
        step = await stiffness.fixture_bytes(variant)
        result = await stiffness.score_bytes(step)
        assert result["status"] == status and result["step_sha256"] == hashlib.sha256(step).hexdigest()
        reports[variant] = result
    return {"contract": stiffness.CONTRACT, "contract_sha256": STIFFNESS_SHA, "controls": reports}


def wide_rejections():
    rejected = {}
    for depth in (8, 6):
        try:
            solve_cantilever(length_mm=100, width_mm=20, height_mm=depth, youngs_modulus_mpa=70_000,
                             tip_force_n=50, elements=16)
        except ValueError as exc:
            assert str(exc) == "Unsupported non-slender beam"
            rejected[str(depth)] = str(exc)
        else:
            raise AssertionError(f"wide {depth} mm control entered frozen beam solver")
    return rejected


if __name__ == "__main__":
    print(json.dumps({"mechanical": mechanical_controls(), "stiffness": asyncio.run(stiffness_controls()),
                      "wide_1d_rejections": wide_rejections()},
                     indent=2, sort_keys=True, allow_nan=False))
