from fractions import Fraction

from tools.wide_beam_fea.interval_campaign import REGISTERED_LOWER_BOUNDS_MM, SCOUTED
from tools.wide_beam_fea.ritz_certificate import certify


def test_scouted_traction_bound_is_independent_and_exceeds_limit():
    result = certify()
    assert result['depth_mm'] == '6.56162'
    exact = Fraction(result['exact_mm'])
    assert result['lower_nm'] == exact * 10**6 // 1
    assert float(result['depth_mm']) == SCOUTED
    assert exact >= Fraction(str(REGISTERED_LOWER_BOUNDS_MM[SCOUTED])) > Fraction(1, 2)
    assert result['scope'] == 'continuum_regression_only'
    assert result['rounding'] == 'floor'
