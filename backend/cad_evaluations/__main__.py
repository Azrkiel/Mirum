"""Offline entry points for the public CAD evaluation suite."""
import argparse
import asyncio
import json
from pathlib import Path
import sys

from . import stiffness
from .cases import MAX_STEP_BYTES, SUITE_ID, all_cases, case_by_id, suite_digest
from .experiment import summarize_attempts
from .service import GraderUnavailable, fixture_bytes, score_bytes


def _case_arg(value):
    try:
        return case_by_id(value)
    except KeyError:
        raise argparse.ArgumentTypeError(f"Unknown case: {value}") from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(required=True, dest="action")
    sub.add_parser("cases", help="List all public case briefs with their content hashes")
    fixture = sub.add_parser("fixture", help="Write a public STEP example")
    fixture.add_argument("case", type=_case_arg)
    fixture.add_argument("variant", choices=("reference", "starter", "alternate", "board"))
    fixture.add_argument("output", type=Path)
    score = sub.add_parser("score", help="Grade a STEP file and print a JSON report")
    score.add_argument("case", type=_case_arg)
    score.add_argument("step", type=Path)
    score.add_argument("--system")
    score.add_argument("--repeat", type=int)
    score.add_argument("--elapsed-s", type=float)
    score.add_argument("--output-tokens", type=int)
    score.add_argument("--cost-usd", type=float)
    summary = sub.add_parser("summarize", help="Summarize JSONL attempts across repetitions")
    summary.add_argument("attempts", type=Path)
    beam = sub.add_parser("stiffness", help="Grade the public 50 N cantilever case")
    beam_actions = beam.add_subparsers(required=True, dest="stiffness_action")
    beam_actions.add_parser("brief", help="Print the stiffness contract")
    beam_fixture = beam_actions.add_parser("fixture", help="Write a public STEP control")
    beam_fixture.add_argument("variant", choices=stiffness.FIXTURES)
    beam_fixture.add_argument("output", type=Path)
    beam_score = beam_actions.add_parser("score", help="Grade a STEP file and print its stiffness report")
    beam_score.add_argument("step", type=Path)
    options = parser.parse_args()
    try:
        if options.action == "cases":
            report = {"suite": SUITE_ID, "suite_sha256": suite_digest(),
                      "cases": [case.brief() for case in all_cases()]}
        elif options.action == "fixture":
            data = asyncio.run(fixture_bytes(options.case, options.variant))
            with options.output.open("xb") as target:
                target.write(data)
            return 0
        elif options.action == "score":
            with options.step.open("rb") as source:
                report = asyncio.run(score_bytes(options.case, source.read(MAX_STEP_BYTES + 1)))
            has_metadata = any(getattr(options, key) is not None for key in (
                "system", "repeat", "elapsed_s", "output_tokens", "cost_usd",
            ))
            if has_metadata:
                for key in ("system", "repeat", "elapsed_s", "output_tokens", "cost_usd"):
                    report[key] = getattr(options, key)
                summarize_attempts([report])  # Same validation as the JSONL reader.
        elif options.action == "stiffness":
            if options.stiffness_action == "fixture":
                data = asyncio.run(stiffness.fixture_bytes(options.variant))
                with options.output.open("xb") as target:
                    target.write(data)
                return 0
            if options.stiffness_action == "brief":
                report = stiffness.brief()
            else:
                report = asyncio.run(stiffness.score_path(options.step))
        else:
            with options.attempts.open(encoding="utf-8") as source:
                report = summarize_attempts(json.loads(line) for line in source if line.strip())
        print(json.dumps(report, allow_nan=False, ensure_ascii=True))
        return 0
    except (GraderUnavailable, OSError, ValueError) as exc:
        parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    sys.exit(main())
