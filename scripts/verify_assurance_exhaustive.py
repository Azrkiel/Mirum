"""Discrete verification of the assurance ladder by exhaustive enumeration (J0 gate row).

For every family with n required checks, every one of the 2**n pass/not-pass assignments is
evaluated by ``assess()`` and by an independent bitmask oracle written from the definition:

    G_k   = set of checks whose clamped rungs contain k          (k = 0..ceiling)
    level = max k such that for all j <= k: G_j is non-empty and G_j is a subset of P
    (``none`` if no such k), where P is the set of passed checks.

Proved over the whole finite domain (not sampled):
  E1  assess() == oracle for every assignment                     (correctness)
  E2  level(P) <= ceiling                                          (a level never exceeds its claim)
  E3  P1 subset of P2  =>  level(P1) <= level(P2)                  (monotonicity), checked on every
      covering pair (P2 minus one check), which implies it for all subset pairs by transitivity
  E4  all passed => level == ceiling; any single non-passed check => level < ceiling
  E5  the level is determined by passed/not-passed only: for every check and every non-passed form
      (failed, not_evaluated, unavailable, missing, duplicated, unknown string) the result equals
      the 'failed' result, with all other checks passed and with all other checks failed

Usage: PYTHONPATH=backend python scripts/verify_assurance_exhaustive.py [--out FILE]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))

from engineering import assurance as A  # noqa: E402

FORMS = ('failed', 'not_evaluated', 'unavailable', 'missing', 'duplicated', 'garbage')


def oracle_levels(family: str, req: tuple[str, ...]) -> tuple[list[int], tuple[str, ...], int]:
    top = A.LEVELS.index(A.family_ceiling(family))
    groups = [0] * (top + 1)
    for i, c in enumerate(req):
        for r in A.RUNG_TABLE[family][c]:
            groups[min(r, top)] |= 1 << i
    n = len(req)
    out = [0] * (1 << n)
    for m in range(1 << n):
        level = -1
        for k in range(top + 1):
            if groups[k] == 0 or groups[k] & ~m:
                break
            level = k
        out[m] = level
    return out, req, top


def rank(level: str) -> int:
    return A.LEVELS.index(level) if level in A.LEVELS else -1


def states_for(req, m, form_at=None, form=None):
    pairs = []
    for i, c in enumerate(req):
        if form_at == i:
            if form == 'missing':
                continue
            if form == 'duplicated':
                pairs += [(c, 'passed'), (c, 'passed')]
                continue
            pairs.append((c, 'nope' if form == 'garbage' else form))
        else:
            pairs.append((c, 'passed' if (m >> i) & 1 else 'failed'))
    return pairs


def required_variants(family: str) -> list[tuple[str, ...]]:
    """The table's full list, plus every required list a descriptor can actually produce."""
    variants = [A.required_checks(family)]
    if family == A.FREEFORM:
        return variants
    from engineering.capabilities import CAPABILITY, get_generator, _PROGRAM_GENERATORS
    if family == CAPABILITY.id:
        variants.append(tuple(CAPABILITY.required_checks))
        return variants
    g = get_generator(family) or next(x for x in _PROGRAM_GENERATORS if x.id == family)
    variants.append(tuple(g.base_checks))
    for c in g.conditional_checks:
        variants.append(tuple(g.base_checks) + (c.check_id,))
    return list(dict.fromkeys(variants))


def verify(family: str, req: tuple[str, ...]) -> dict:
    t0 = time.time()
    levels, req, top = oracle_levels(family, req)
    n = len(req)
    full = (1 << n) - 1
    mismatches, over, nonmono = [], 0, 0
    for m in range(1 << n):
        got = rank(A.assess(family, req, states_for(req, m)).level)
        if got != levels[m]:
            mismatches.append(m)
        if got > top:
            over += 1
    for m in range(1 << n):
        for i in range(n):
            if (m >> i) & 1 and levels[m & ~(1 << i)] > levels[m]:
                nonmono += 1
    e4 = levels[full] == top and all(levels[full & ~(1 << i)] < top for i in range(n))
    e5_bad = []
    for i in range(n):
        for base in (full, 0):
            ref = A.assess(family, req, states_for(req, base & ~(1 << i))).level
            for form in FORMS:
                got = A.assess(family, req, states_for(req, base, i, form)).level
                if got != ref:
                    e5_bad.append(dict(check=req[i], base='all_passed' if base else 'all_failed', form=form,
                                       expected=ref, got=got))
    return dict(family=family, required=list(req), checks=n, assignments=1 << n, ceiling=A.LEVELS[top],
                E1_mismatches=len(mismatches), E1_first=mismatches[:5], E2_over_ceiling=over,
                E3_monotonicity_violations=nonmono, E4=e4, E5_violations=e5_bad,
                passed=not mismatches and not over and not nonmono and e4 and not e5_bad,
                seconds=round(time.time() - t0, 2))


def mutation_row() -> dict:
    """The verifier must reject deliberately broken ladders; otherwise E1 to E5 prove nothing."""
    import copy
    original_table, original_claim, original_states = copy.deepcopy(A.RUNG_TABLE), dict(A.CLAIM_CEILING), A.STATES
    family = 'rectangular_plate'
    req = A.required_checks(family)
    mutants = {
        'ceiling_one_higher': lambda: A.CLAIM_CEILING.update(screening_only='L2'),
        'not_evaluated_counts_as_passed': None,
        'check_moved_to_a_higher_rung': lambda: A.RUNG_TABLE[family].update(geometry=(1,)),
        'l4_check_moved_to_l3': lambda: A.RUNG_TABLE[family].update(benchmark_stress=(3,)),
    }
    caught = {}
    for name, apply in mutants.items():
        try:
            if name == 'not_evaluated_counts_as_passed':
                real = A.assess

                def lenient(fam, r, states, ceiling=None, _real=real):
                    pairs = [(c, 'passed' if s == 'not_evaluated' else s) for c, s in A._pairs(states)]
                    return _real(fam, r, pairs, ceiling)
                A.assess = lenient
                row = verify(family, req)
                A.assess = real
            else:
                apply()
                fam = 'glider_cem' if name == 'ceiling_one_higher' else family
                frozen = _against_frozen_oracle(fam, original_table, original_claim)
                row = dict(passed=frozen['passed'] and verify(fam, A.required_checks(fam))['passed'])
            caught[name] = not row['passed']
        finally:
            A.RUNG_TABLE.clear(); A.RUNG_TABLE.update(copy.deepcopy(original_table))
            A.CLAIM_CEILING.clear(); A.CLAIM_CEILING.update(original_claim)
            A.STATES = original_states
    return dict(check='mutations_detected', mutants=caught, passed=all(caught.values()))


def _against_frozen_oracle(family, table, claims) -> dict:
    """Compare the (mutated) module with an oracle built from the unmutated table and claims."""
    req = tuple(table[family])
    top = A.LEVELS.index(claims[A.FAMILY_CLAIM[family]])
    groups = [0] * (top + 1)
    for i, c in enumerate(req):
        for r in table[family][c]:
            groups[min(r, top)] |= 1 << i
    bad = 0
    for m in range(1 << len(req)):
        level = -1
        for k in range(top + 1):
            if groups[k] == 0 or groups[k] & ~m:
                break
            level = k
        if rank(A.assess(family, req, states_for(req, m)).level) != level:
            bad += 1
    return dict(passed=bad == 0)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    rows = [verify(f, req) for f in A.FAMILIES for req in required_variants(f)]
    mutations = mutation_row()
    result = dict(check='assurance_exhaustive', ladder_version=A.LADDER_VERSION,
                  total_assignments=sum(r['assignments'] for r in rows),
                  all_pass=all(r['passed'] for r in rows) and mutations['passed'], families=rows,
                  mutations=mutations)
    data = json.dumps(result, sort_keys=True, indent=2) + '\n'
    if args.out:
        args.out.write_text(data, encoding='utf-8')
    for r in rows:
        print(f"{r['family']}: {r['assignments']} assignments, {'PASS' if r['passed'] else 'FAIL'} ({r['seconds']} s)")
    print('mutations detected:', mutations['mutants'])
    print('all_pass', result['all_pass'])
    return 0 if result['all_pass'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
