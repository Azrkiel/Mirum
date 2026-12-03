"""Summarize repeated attempts while preserving missing scores and costs."""
from collections import Counter, defaultdict
import math
from statistics import fmean

_OUTCOMES = {"scored", "invalid", "unavailable", "pending", "not_applicable",
             "timeout", "budget_limit", "submit_failed"}


def _optional_quantity(row, key):
    value = row.get(key)
    if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or value < 0):
        raise ValueError(f"Invalid {key}")
    return value


def summarize_attempts(attempts):
    """Group by pinned suite/case and system. Each repeat counts exactly once."""
    groups = defaultdict(list)
    seen = set()
    for row in attempts:
        if not isinstance(row, dict):
            raise ValueError("Each attempt must be a JSON object")
        system, case_id, repeat = (row.get(key) for key in ("system", "case_id", "repeat"))
        if (not isinstance(system, str) or not system.strip()
                or not isinstance(case_id, str) or not case_id.strip()
                or type(repeat) is not int or repeat < 1):
            raise ValueError("Each attempt needs a system, case_id and positive repeat")
        status = row.get("status")
        if not isinstance(status, str) or status not in _OUTCOMES:
            raise ValueError("Unknown attempt status")
        score, passed = row.get("score"), row.get("passed")
        if status == "scored":
            if (type(score) not in (int, float) or not 0 <= score <= 1
                    or type(passed) is not bool or passed != (score == 1)):
                raise ValueError("Scored attempts need a score from 0 to 1 and consistent pass")
        elif score is not None or passed is not None:
            raise ValueError("Unscored attempts cannot carry a score or pass verdict")
        digests = tuple(row.get(key) or "" for key in ("suite_sha256", "case_sha256", "grader_sha256"))
        if any(not isinstance(digest, str) for digest in digests):
            raise ValueError("Invalid benchmark identity")
        group = (*digests, system, case_id)
        identity = (*group, repeat)
        if identity in seen:
            raise ValueError("Duplicate repeat for the same system and case")
        seen.add(identity)
        for key in ("elapsed_s", "output_tokens", "cost_usd"):
            _optional_quantity(row, key)
        groups[group].append(row)

    output = []
    for (suite, case, grader, system, case_id), rows in sorted(groups.items()):
        scored = [row for row in rows if row["status"] == "scored"]
        scores = [row["score"] for row in scored]
        passes = sum(row["passed"] for row in scored)
        output.append({
            "suite_sha256": suite or None, "case_sha256": case or None,
            "grader_sha256": grader or None,
            "system": system, "case_id": case_id, "attempts": len(rows),
            "scored": len(scored), "passes": passes, "always_passed": passes == len(rows),
            "score_coverage": len(scored) / len(rows), "pass_rate_all_attempts": passes / len(rows),
            "status_counts": dict(sorted(Counter(row["status"] for row in rows).items())),
            "mean_score": fmean(scores) if scores else None,
            "range_score": [min(scores), max(scores)] if scores else None,
            **{key: _quantity_summary(rows, key) for key in ("elapsed_s", "output_tokens", "cost_usd")},
        })
    return output


def _quantity_summary(rows, key):
    values = [row[key] for row in rows if row.get(key) is not None]
    return {"reported_attempts": len(values), "known_total": sum(values) if values else None}
