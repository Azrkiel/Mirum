"""Low-Re method-validity rule (docs/implementation/cem-low-re-method-decision.md, P1)."""
import math

import pytest

from cem.evidence import number
from cem.glider.calibration import initial
from cem.glider.physics import launch_state
from cem.glider.requirements import GliderMissionRequirements as Mission
from cem.glider.uncertainty import uncertainty
from cem.glider.validity import (DEGRADED_CD_FACTOR_P90, DEGRADED_CD_LOG_SIGMA, REYNOLDS_DEGRADED_BELOW,
                                 REYNOLDS_FLOOR, check_envelope, station_validity)


def test_floor_and_degraded_band_values_follow_the_decision():
    assert REYNOLDS_FLOOR == 30000. and REYNOLDS_DEGRADED_BELOW == 70000.
    assert math.exp(1.2815515655446004 * DEGRADED_CD_LOG_SIGMA) == pytest.approx(DEGRADED_CD_FACTOR_P90)


@pytest.mark.parametrize('min_re, admitted, degraded', [
    (29999., False, False), (30000., True, True), (49999., True, True),
    (69999., True, True), (70000., True, False), (250000., True, False)])
def test_reynolds_boundaries(min_re, admitted, degraded):
    envelope, reason = station_validity([.95, .9], [min_re, 300000.])
    assert (reason is None) is admitted
    assert envelope['low_re_degraded'] is degraded
    assert envelope['reynolds_floor'] == 30000.
    if admitted:
        check_envelope(envelope, number)
        assert envelope['low_re_stations'] == int(degraded)
    else:
        assert 'section Re below method validity floor' in reason
        with pytest.raises(ValueError, match='outside required bounds'):
            check_envelope(envelope, number)


def test_confidence_nonfinite_and_missing_evidence_fail_closed():
    assert 'confidence' in station_validity([.79], [100000.])[1]
    assert station_validity([.8], [100000.])[1] is None
    assert 'nonfinite' in station_validity([float('nan')], [100000.])[1]
    assert 'nonfinite' in station_validity([.9], [float('inf')])[1]
    assert 'missing' in station_validity([], [])[1]
    both = station_validity([.5], [29999.])[1]
    assert 'floor' in both and 'confidence' in both


def test_parent_check_rejects_missing_or_inconsistent_degraded_flag():
    good, _ = station_validity([.9], [60000.])
    with pytest.raises(ValueError, match='degraded-band flag'):
        check_envelope(dict(good, low_re_degraded=False), number)
    del good['low_re_degraded']
    with pytest.raises(ValueError, match='degraded-band flag'):
        check_envelope(good, number)
    clear, _ = station_validity([.9], [70000.])
    with pytest.raises(ValueError, match='degraded-band flag'):
        check_envelope(dict(clear, low_re_degraded=True), number)


def _result(min_re):
    envelope, reason = station_validity([.95], [min_re])
    assert reason is None
    return dict(CL_trim=.6, CD_trim=.04, aspect_ratio=8., cd_profile=.025, CLmax_est=1.2,
                glide_speed_m_s=6., validity_envelope=envelope)


def test_degraded_band_widens_profile_drag_and_lowers_p10():
    req = Mission(launch={'method': 'drop'}, process='balsa')
    calibration = initial()
    launch = launch_state(req.launch, calibration)
    clear = uncertainty(req, _result(70000.), calibration, 'balsa', launch)
    degraded = uncertainty(req, _result(30000.), calibration, 'balsa', launch)
    assert clear['low_re_degraded_prior']['applied'] is False
    assert clear['low_re_degraded_prior']['log_sigma'] is None
    assert degraded['low_re_degraded_prior']['applied'] is True
    assert degraded['low_re_degraded_prior']['log_sigma'] == DEGRADED_CD_LOG_SIGMA
    assert degraded['low_re_degraded_prior']['p90_profile_drag_factor'] == DEGRADED_CD_FACTOR_P90
    assert degraded['bands']['distance_m']['p10'] < clear['bands']['distance_m']['p10']
