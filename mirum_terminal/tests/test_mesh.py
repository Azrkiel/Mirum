"""The triangles that Mirum shows, saves for a 3D printer and checks for room lie where the solid is."""
from __future__ import annotations

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis_profiles import examples

cq = pytest.importorskip('cadquery')
from mirum_terminal.mesh import triangles  # noqa: E402


@settings(max_examples=examples(8), deadline=None)
@given(st.floats(1, 400), st.floats(1, 800), st.floats(0.02, 0.5))
def test_a_mesh_is_no_further_from_a_round_part_than_asked_for(radius, high, off):
    points, faces = triangles(cq.Workplane().circle(radius).extrude(high).val(), off, 0.5)
    side = points[faces]
    side = side[np.ptp(side[:, :, 2], axis=1) > high / 2]  # without the two flat ends
    middle = np.concatenate([side.mean(1), (side + np.roll(side, 1, axis=1)).reshape(-1, 3) / 2])
    assert len(side) and np.abs(radius - np.hypot(middle[:, 0], middle[:, 1])).max() < 1.5 * off

