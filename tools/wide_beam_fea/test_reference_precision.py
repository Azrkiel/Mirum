from math import isclose

import pytest

from tools.wide_beam_fea import interval_campaign as campaign


def fields(force):
    return (" displacements (vx,vy,vz) for set CLAMP and time  0.1000000E+01\n"
            " 1 0 0 0\n 2 0 0 0\n"
            " forces (fx,fy,fz) for set CLAMP and time  0.1000000E+01\n"
            f"{force}\n"
            " displacements (vx,vy,vz) for set TIP and time  0.1000000E+01\n"
            " 3 0 0 0.5\n").encode('ascii')


def test_low_precision_not_certified_even_when_residual_is_zero():
    data = fields('1 0 0 -1.000000E+03\n2 0 0 9.500000E+02')
    assert sum(x[2] for x in campaign._nodal_output(data)[1].values()) == -50
    with pytest.raises(ValueError, match='RF17'):
        campaign.check_rf17(data)


def test_binary64_force_fields_and_rounding_bound():
    data = fields('1 0.0000000000000000E+000 0.0000000000000000E+000 -1.0000000000000000E+003\n'
                  '2 0.0000000000000000E+000 0.0000000000000000E+000 9.5000000000000000E+002')
    precision = campaign.check_rf17(data)
    assert precision['nodes'] == 2
    assert isclose(precision['component_bounds_n'][2], 5.5e-14, rel_tol=1e-14)
    assert precision['normalized_bound'] < 1e-12
    for altered in (data.replace(b'1.0000000000000000', b'1.000000', 1),
                    data.replace(b'9.5000000000000000E+002', b'9.5000000000000000E+020'),
                    data.replace(b'0.0000000000000000E+000', b'0.0000000000000000E-999')):
        with pytest.raises(ValueError, match='RF17'):
            campaign.check_rf17(altered)
