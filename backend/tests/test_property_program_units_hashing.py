"""Property-based tests for design-program unit normalization and hashing.

Example-based tests check a handful of hand-picked inputs. These tests state a
rule (an invariant) and let Hypothesis generate hundreds of inputs that try to
break it. Pure Python: no CAD kernel needed.

Invariants:

* Unit normalization is a positive linear map (affine for degC): it keeps
  order, keeps sign, maps the canonical unit to itself, and agrees across
  units (v m == 1000 v mm exactly for integers).
* It is total over its documented domain: any input either normalizes to a
  finite canonical value or raises ProgramError with the documented code.
  Nothing else (OverflowError, inf, -0.0) leaks out.
* canonical_json is a canonical form: key order and -0.0 vs 0.0 do not change
  it, it round-trips through json.loads, and non-finite numbers or lone
  surrogates anywhere in the tree raise ProgramError.
"""
from __future__ import annotations

import json
import math
import os
from decimal import Decimal

import pytest
from hypothesis import HealthCheck, assume, given, settings
from hypothesis import strategies as st

from engineering.program.errors import ProgramError
from engineering.program.hashing import canonical_json, source_sha256
from engineering.program.units import CANONICAL_UNIT, UNITS, normalize

# database=None: the offline gate runs with a read-only working directory.
# derandomize=True: the gate must be reproducible; raise
# MIRUM_HYPOTHESIS_EXAMPLES locally to explore more inputs.
_EXAMPLES = int(os.environ.get("MIRUM_HYPOTHESIS_EXAMPLES", "200"))
PROPERTY = settings(max_examples=_EXAMPLES, deadline=None, database=None, derandomize=True,
                    suppress_health_check=[HealthCheck.too_slow])

LINEAR_UNITS = sorted(u for u in UNITS if u not in {"degC"})
CANONICAL_UNITS = sorted(set(CANONICAL_UNIT.values()))
finite = st.floats(allow_nan=False, allow_infinity=False, min_value=-1e250, max_value=1e250)


def _dimension(unit: str) -> str:
    return UNITS[unit][0]


def _value(v, unit):
    return normalize(v, unit, _dimension(unit)).value


def _code(fn) -> str:
    with pytest.raises(ProgramError) as info:
        fn()
    return info.value.code


# --------------------------------------------------------------------------
# Units
# --------------------------------------------------------------------------

@PROPERTY
@given(unit=st.sampled_from(CANONICAL_UNITS), v=finite)
def test_canonical_unit_is_identity(unit, v):
    assume(not (_dimension(unit) == "temperature" and v < 0))
    out = normalize(v, unit, _dimension(unit))
    assert out.unit == unit
    assert out.value == v
    assert math.copysign(1.0, out.value) == 1.0 or out.value != 0, 'zero must be +0.0'


@PROPERTY
@given(unit=st.sampled_from(LINEAR_UNITS), a=finite, b=finite)
def test_linear_units_preserve_order_and_sign(unit, a, b):
    if _dimension(unit) == "temperature":
        assume(a >= 0 and b >= 0)
    lo, hi = sorted((a, b))
    n_lo, n_hi = _value(lo, unit), _value(hi, unit)
    assert math.isfinite(n_lo) and math.isfinite(n_hi)
    assert n_lo <= n_hi
    for raw, n in ((lo, n_lo), (hi, n_hi)):
        if n != 0:
            assert (n > 0) == (raw > 0)
        else:
            assert math.copysign(1.0, n) == 1.0  # zero is always +0.0


@PROPERTY
@given(v=st.integers(min_value=-10**12, max_value=10**12))
def test_length_units_agree_exactly_on_integers(v):
    mm = _value(v, "mm")
    assert _value(v, "cm") == _value(10 * v, "mm")
    assert _value(v, "m") == _value(1000 * v, "mm") == pytest.approx(1000 * mm)
    assert _value(v, "um") == float(Decimal(v) / 1000)
    assert _value(v, "kN") == _value(1000 * v, "N")
    assert _value(v, "GPa") == _value(1000 * v, "MPa")
    assert _value(v, "min") == _value(60 * v, "s")


@PROPERTY
@given(c=st.floats(min_value=-273.15, max_value=1e9, allow_nan=False))
def test_celsius_is_kelvin_shifted(c):
    k = _value(c, "degC")
    assert k >= 0
    assert k == pytest.approx(c + 273.15, rel=1e-12, abs=1e-9)
    # A temperature difference ignores the offset.
    assert _value(c, "delta_degC") == _value(c, "delta_K") == c


@PROPERTY
@given(c=st.floats(max_value=-273.15, allow_nan=False, allow_infinity=False, exclude_max=True))
def test_below_absolute_zero_is_rejected(c):
    assume(float(Decimal(str(c)) + Decimal("273.15")) < 0)
    assert _code(lambda: normalize(c, "degC", "temperature")) == "IR007"


@PROPERTY
@given(unit=st.sampled_from(sorted(UNITS)), expected=st.sampled_from(sorted(CANONICAL_UNIT)))
def test_wrong_dimension_is_ir006(unit, expected):
    assume(_dimension(unit) != expected)
    assert _code(lambda: normalize(1.0, unit, expected)) == "IR006"


@PROPERTY
@given(unit=st.text(max_size=8))
def test_unknown_unit_is_ir005(unit):
    assume(unit not in UNITS)
    assert _code(lambda: normalize(1.0, unit, "length")) == "IR005"


@PROPERTY
@given(value=st.one_of(st.booleans(), st.none(), st.text(max_size=4), st.lists(st.integers(), max_size=2)))
def test_non_numbers_are_ir010(value):
    assert _code(lambda: normalize(value, "mm", "length")) == "IR010"


@PROPERTY
@given(unit=st.sampled_from(LINEAR_UNITS),
       value=st.one_of(st.sampled_from([math.inf, -math.inf, math.nan]),
                       st.floats(min_value=1e300, allow_infinity=False),
                       st.integers(min_value=10**309, max_value=10**400)))
def test_overflow_is_ir007_never_a_python_error(unit, value):
    """A value too large for a float must be a ProgramError, not OverflowError.

    Huge integers reach normalize() from JSON specifications (json.loads keeps
    a 400-digit literal as an int), so this is reachable from the API.
    """
    if _dimension(unit) == "temperature" and isinstance(value, float) and value < 0:
        return
    try:
        out = normalize(value, unit, _dimension(unit))
    except ProgramError as exc:
        assert exc.code == "IR007"
    else:
        assert math.isfinite(out.value)


# --------------------------------------------------------------------------
# canonical_json / hashing
# --------------------------------------------------------------------------

json_scalars = st.one_of(
    st.none(), st.booleans(), st.integers(min_value=-2**63, max_value=2**63),
    st.floats(allow_nan=False, allow_infinity=False),
    st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=6),
)
json_values = st.recursive(
    json_scalars,
    lambda inner: st.one_of(
        st.lists(inner, max_size=4),
        st.dictionaries(st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=4),
                        inner, max_size=4),
    ),
    max_leaves=20,
)


def _zero_signs_to_positive(value):
    if isinstance(value, float):
        return 0.0 if value == 0 else value
    if isinstance(value, list):
        return [_zero_signs_to_positive(v) for v in value]
    if isinstance(value, dict):
        return {k: _zero_signs_to_positive(v) for k, v in value.items()}
    return value


def _reverse_key_order(value):
    if isinstance(value, list):
        return [_reverse_key_order(v) for v in value]
    if isinstance(value, dict):
        return {k: _reverse_key_order(value[k]) for k in reversed(list(value))}
    return value


def _negate_zeros(value):
    if isinstance(value, float) and value == 0:
        return -0.0
    if isinstance(value, list):
        return [_negate_zeros(v) for v in value]
    if isinstance(value, dict):
        return {k: _negate_zeros(v) for k, v in value.items()}
    return value


@PROPERTY
@given(value=json_values)
def test_canonical_json_round_trips(value):
    text = canonical_json(value)
    assert json.loads(text) == _zero_signs_to_positive(value)
    text.encode("ascii")  # ensure_ascii: the hashed bytes never depend on an encoder


@PROPERTY
@given(value=json_values)
def test_canonical_json_ignores_key_order_and_zero_sign(value):
    expected = canonical_json(value)
    assert canonical_json(_reverse_key_order(value)) == expected
    assert canonical_json(_negate_zeros(value)) == expected
    assert source_sha256(value if isinstance(value, (dict, list)) else [value]) == \
        source_sha256(_negate_zeros(value) if isinstance(value, (dict, list)) else [_negate_zeros(value)])


def _plant(tree, leaf, path):
    """Put `leaf` somewhere inside `tree`, following `path` choices."""
    if not path:
        return [tree, leaf]
    step, rest = path[0], path[1:]
    if isinstance(tree, list) and tree:
        i = step % len(tree)
        return tree[:i] + [_plant(tree[i], leaf, rest)] + tree[i + 1:]
    if isinstance(tree, dict) and tree:
        key = sorted(tree)[step % len(tree)]
        return {**tree, key: _plant(tree[key], leaf, rest)}
    return {"x": tree, "bad": leaf}


@PROPERTY
@given(tree=json_values, bad=st.sampled_from([math.inf, -math.inf, math.nan]),
       path=st.lists(st.integers(min_value=0, max_value=7), max_size=4))
def test_non_finite_anywhere_is_ir007(tree, bad, path):
    assert _code(lambda: canonical_json(_plant(tree, bad, path))) == "IR007"


@PROPERTY
@given(tree=json_values, surrogate=st.integers(min_value=0xD800, max_value=0xDFFF),
       as_key=st.booleans(), path=st.lists(st.integers(min_value=0, max_value=7), max_size=4))
def test_lone_surrogate_anywhere_is_ir010(tree, surrogate, as_key, path):
    text = "a" + chr(surrogate)
    leaf = {text: 1} if as_key else text
    assert _code(lambda: canonical_json(_plant(tree, leaf, path))) == "IR010"
