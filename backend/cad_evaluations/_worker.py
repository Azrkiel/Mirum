"""Private native subprocess entry point for CAD evaluations."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cad_evaluations.cases import case_by_id
from cad_evaluations.geometry import grade_step, make_example


def main():
    action, case_id = sys.argv[1:]
    case = case_by_id(case_id)
    if action == "score":
        result = grade_step(case, Path("candidate.step"))
        Path("result.json").write_text(json.dumps(result, allow_nan=False), encoding="utf-8")
    else:
        make_example(case, Path("fixture.step"), action)


if __name__ == "__main__":
    main()
