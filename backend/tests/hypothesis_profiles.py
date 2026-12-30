"""Shared Hypothesis settings for Mirum's property tests (loaded by backend/tests/conftest.py).

Pick a profile with HYPOTHESIS_PROFILE:

  ci (default)  Fixed seed and no example database, so every run tries the same inputs:
                a red PR is the change's fault, never bad luck, and the read-only gate
                image never needs to write a .hypothesis directory.
  nightly       Random inputs and NIGHTLY_SCALE times the examples. The scheduled
                property-nightly workflow uses it to search for failures nobody has hit.
  dev           Random inputs, 4x the examples, and the local example database, so an
                input that failed once is tried first next time.

Give each property its CI budget with examples(n) and leave seeds, deadlines, health
checks and the database to the profile:

    PROPERTY = settings(max_examples=examples(25))

Size n to the property's cost: about 25 when every example builds CAD, about 200 for
pure logic. MIRUM_HYPOTHESIS_EXAMPLES, when set, replaces every budget with that count.
"""
import os

from hypothesis import HealthCheck, settings

NIGHTLY_SCALE = 10
SCALE = {"ci": 1, "nightly": NIGHTLY_SCALE, "dev": 4}

_COMMON = dict(
    deadline=None,  # CAD timings vary too much on shared runners for a per-example deadline
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much],
    print_blob=True,  # a failure prints the @reproduce_failure line to replay it exactly
)
# Built on Hypothesis's own defaults and not on the active profile: some tests import this file under a second name,
# after "ci" is loaded, and "dev" would then take over its missing database.
_COMMON["parent"] = settings.get_profile("default")
settings.register_profile("ci", derandomize=True, database=None, **_COMMON)
settings.register_profile("nightly", derandomize=False, database=None, **_COMMON)
settings.register_profile("dev", derandomize=False, **_COMMON)


def profile_name() -> str:
    name = os.environ.get("HYPOTHESIS_PROFILE", "ci")
    if name not in SCALE:
        raise ValueError(f"HYPOTHESIS_PROFILE={name!r}; use one of {sorted(SCALE)}")
    return name


def load() -> str:
    name = profile_name()
    settings.load_profile(name)
    return name


def examples(n: int) -> int:
    """The number of examples for a property whose CI budget is n, under the active profile."""
    override = os.environ.get("MIRUM_HYPOTHESIS_EXAMPLES")
    if override:
        return max(1, int(override))
    return max(1, n * SCALE[profile_name()])
