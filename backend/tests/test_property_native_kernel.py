"""Property tests for the pinned mirum-native kernel, driven through the same CLI calls as the adapters.

native.py runs ``mirum-native plate plan.json --step out.step`` and native_bay.py runs
``mirum-native bay design.json [--substitution supplier.json] --step out.step``. These tests make the same calls
over random inputs instead of the two plate widths and one bay fixture the conformance tests use, and check:

* plate: for every valid spec the report carries the analytic volume, the requested envelope and the four bores
  where the Python reference (vendor.mirum_editable_plate.Plate) puts them; the kernel accepts exactly the specs
  the Python reference accepts, with the same diagnostic; the STEP passes the OCCT re-read the adapter relies on;
  the same spec gives the same bytes;
* bay: for every spec EquipmentBaySpec accepts, the kernel builds, and its layout search, selected rotation and
  bill of materials agree with the Python vendor kernel by the rules NativeBayAdapter enforces, deterministically.

They need the pinned binary (MIRUM_NATIVE_BIN, or the gate image's /opt/mirum-native path) and skip without it,
except in the gate image (MIRUM_NATIVE_GATE_IMAGE=1 with MIRUM_NATIVE_REQUIRE_BINARY=1), where a missing binary
fails, exactly like the ``real`` fixture in test_program_adapter_native_plate.py.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, assume, given, settings, strategies as st

from engineering.program.adapters.native_pin import BINARY_PATH
from vendor.mirum_editable_plate import DIAMETER, LINEAR_TOL, MAX_LENGTH, Plate, PlateError

GATE = os.environ.get('MIRUM_NATIVE_GATE_IMAGE') == '1' and os.environ.get('MIRUM_NATIVE_REQUIRE_BINARY') == '1'
BIN = os.environ.get('MIRUM_NATIVE_BIN') or (BINARY_PATH if GATE else None)
EXAMPLES = int(os.environ.get('MIRUM_HYPOTHESIS_EXAMPLES', '25'))

pytestmark = pytest.mark.skipif(os.name != 'posix', reason='the native kernel is a posix binary')

PROPERTY = settings(max_examples=EXAMPLES, deadline=None, database=None, derandomize=True,
                    suppress_health_check=[HealthCheck.too_slow])


@pytest.fixture(scope='module')
def binary():
    if not BIN or not Path(BIN).is_file():
        if GATE:
            pytest.fail(f'the gate image must carry the native kernel at {BIN}')
        pytest.skip('set MIRUM_NATIVE_BIN to the pinned mirum-native binary')
    return BIN


def run_kernel(argv, files):
    """Run the kernel in a fresh directory holding `files`; return (exit code, parsed stdout, STEP bytes or None)."""
    with tempfile.TemporaryDirectory(prefix='mirum-native-prop-') as stage:
        stage = Path(stage)
        for name, data in files.items():
            (stage / name).write_bytes(data)
        step = stage / 'out.step'
        args = [str(stage / a) if a in files else a for a in argv] + ['--step', str(step)]
        done = subprocess.run(args, cwd=stage, capture_output=True, timeout=120)
        report = json.loads(done.stdout)
        return done.returncode, report, (step.read_bytes() if step.exists() else None)


def run_plate(binary, spec):
    plan = json.dumps(spec, sort_keys=True, allow_nan=False).encode()
    return run_kernel([binary, 'plate', 'plan.json'], {'plan.json': plan})


def plate_spec(width, height, thickness, intent):
    return {'width_mm': width, 'height_mm': height, 'thickness_mm': thickness, 'intent': intent,
            'datum_ref': 'plate.datum', 'units': 'mm'}


def python_verdict(spec):
    """None when the reference Plate accepts `spec`, else its (code, field)."""
    try:
        Plate(**spec)
    except PlateError as error:
        return error.diagnostic['code'], error.diagnostic['field']
    return None


# A plate is valid when both side margins and the end margin clear the bore radius by 2 * LINEAR_TOL:
# edge-driven needs width > 26, datum-driven width > 66, every plate height > 36 and thickness > 0.
def valid_plates():
    def width_for(intent):
        low = 26.01 if intent == 'edge-driven' else 66.01
        return st.floats(low, MAX_LENGTH)
    return st.sampled_from(['edge-driven', 'datum-driven']).flatmap(lambda intent: st.builds(
        plate_spec, width_for(intent), st.floats(36.01, MAX_LENGTH), st.floats(0.01, MAX_LENGTH), st.just(intent)))


# Specs that straddle each validity boundary, plus out-of-range lengths.
def near(boundary):
    return st.floats(boundary - 2.0, boundary + 2.0)


edge_values = st.one_of(near(26.0), near(66.0), near(36.0), st.floats(-1.0, 0.05), st.floats(4999.0, 5001.0),
                        st.floats(36.01, 400.0))
any_plates = st.builds(plate_spec, edge_values, edge_values, edge_values,
                       st.sampled_from(['edge-driven', 'datum-driven']))


def clear_of_boundaries(spec):
    """True unless a computed margin sits within 1e-9 mm of its limit, where rounding order may legitimately differ.

    The plain range checks (0 < length <= 5000) compare the input itself, so exact 0 and 5000 stay in."""
    w, h, t = spec['width_mm'], spec['height_mm'], spec['thickness_mm']
    x = w / 2 - 10 if spec['intent'] == 'edge-driven' else 30
    limit = DIAMETER / 2 + 2 * LINEAR_TOL
    margins = [x - limit, w / 2 - x - limit, h / 2 - 15 - limit, t - 2 * LINEAR_TOL]
    return all(abs(m) > 1e-9 for m in margins)


# ============================================================ plate

@PROPERTY
@given(spec=valid_plates())
def test_native_plate_matches_the_analytic_plate(binary, spec):
    code, report, step = run_plate(binary, spec)
    w, h, t = spec['width_mm'], spec['height_mm'], spec['thickness_mm']
    assert code == 0 and report['outcome'] == 'pass' and report['diagnostics'] == []
    assert report['specification'] == spec and step
    expected = (w * h - 4 * math.pi * (DIAMETER / 2) ** 2) * t
    assert report['volume_mm3'] == pytest.approx(expected, rel=1e-9)
    assert report['envelope_mm'] == pytest.approx([w, h, t], rel=1e-12)
    centers = Plate(**spec).centers
    by_id = {row['id']: row for row in report['bores']}
    assert set(by_id) == set(centers) and len(report['bores']) == 4
    for bore_id, center in centers.items():
        row = by_id[bore_id]
        assert row['center_mm'] == pytest.approx(list(center), abs=LINEAR_TOL)
        assert row['diameter_mm'] == pytest.approx(DIAMETER, abs=LINEAR_TOL)
        assert row['axis'] == pytest.approx([0, 0, 1], abs=1e-12)
        assert row['z_range_mm'] == pytest.approx([0, t], abs=LINEAR_TOL)


@PROPERTY
@given(spec=any_plates)
def test_native_plate_accepts_exactly_what_the_python_reference_accepts(binary, spec):
    assume(clear_of_boundaries(spec))
    verdict = python_verdict(spec)
    code, report, step = run_plate(binary, spec)
    if verdict is None:
        assert (code, report['outcome'], report['diagnostics']) == (0, 'pass', []) and step
    else:
        assert code == 1 and report['outcome'] == 'fail' and step is None
        assert verdict in {(d['code'], d['field']) for d in report['diagnostics']}


def occt_reinspection(binary, spec):
    pytest.importorskip('OCP')
    from vendor.mirum_editable_plate import inspect_step
    _, report, step = run_plate(binary, spec)
    return report, inspect_step(Plate(**spec), step)


# Up to 500 x 500 x 50 mm, where the inspection's absolute 1e-5 mm3 volume tolerance is still meaningful.
@PROPERTY
@given(spec=st.one_of(
    st.builds(plate_spec, st.floats(26.01, 500), st.floats(36.01, 500), st.floats(0.01, 50), st.just('edge-driven')),
    st.builds(plate_spec, st.floats(66.01, 500), st.floats(36.01, 500), st.floats(0.01, 50), st.just('datum-driven'))))
def test_native_plate_step_passes_the_occt_reinspection(binary, spec):
    report, occt = occt_reinspection(binary, spec)
    assert occt['diagnostics'] == [] and occt['outcome'] == 'pass'
    assert occt['volume_mm3'] == pytest.approx(report['volume_mm3'], rel=1e-9)


# Minimal case the property search found (it shrank no further): a valid plate near the 5000 mm limit.
LARGE_PLATE = plate_spec(4497.0, 2249.0, 4483.0, 'edge-driven')


def test_large_plate_volume_agrees_with_occt_to_one_part_in_a_billion(binary):
    report, occt = occt_reinspection(binary, LARGE_PLATE)
    assert occt['volume_mm3'] == pytest.approx(report['volume_mm3'], rel=1e-9)


@pytest.mark.xfail(strict=True, reason='inspect_step compares volumes with an absolute 1e-5 mm3 tolerance '
                   '(VOLUME_TOL), so it rejects a valid 4.5e10 mm3 plate whose OCCT volume agrees with the native '
                   'volume to 1e-9 relative; the native adapter would reject the build')
def test_large_valid_plate_passes_the_occt_reinspection(binary):
    _, occt = occt_reinspection(binary, LARGE_PLATE)
    assert occt['diagnostics'] == [] and occt['outcome'] == 'pass'


@PROPERTY
@given(spec=valid_plates())
def test_native_plate_is_deterministic(binary, spec):
    assert run_plate(binary, spec) == run_plate(binary, spec)


# ============================================================ bay

bay_specs = st.fixed_dictionaries({
    'length_mm': st.one_of(st.floats(1, 5000), st.floats(150, 700), st.sampled_from([1.0, 5000.0])),
    'width_mm': st.one_of(st.floats(1, 5000), st.floats(150, 700), st.sampled_from([1.0, 5000.0])),
    'module_count': st.sampled_from([8, 10, 12]),
    'preferred_angle_rad': st.sampled_from([0.0, math.pi / 2]),
    'supplier': st.sampled_from(['nominal', 'supplier-shifted']),
})


def run_bay(binary, spec):
    from engineering.equipment_bay import kernel_inputs
    design, supplier = kernel_inputs(spec)
    files, argv = {'design.json': design}, [binary, 'bay', 'design.json']
    if supplier is not None:
        files['supplier.json'] = supplier
        argv += ['--substitution', 'supplier.json']
    return run_kernel(argv, files), design, supplier


@settings(PROPERTY, max_examples=max(5, EXAMPLES // 2))
@given(spec=bay_specs)
def test_native_bay_agrees_with_the_python_kernel(binary, spec):
    pytest.importorskip('cadquery')
    from engineering.equipment_bay import selected_rotation
    from engineering.program.adapters.native_bay import _same
    from engineering.program.hashing import canonical_json
    from vendor.mirum_kernel import parse_design, search_layout
    from vendor.mirum_kernel.exchange import bom_record
    (code, report, step), design, supplier = run_bay(binary, spec)
    assert code == 0 and report['outcome'] == 'built' and report['diagnostics'] == [], report.get('diagnostics')
    # The adapter receives the Python search and BOM from the bay worker as JSON, so compare JSON values.
    search = json.loads(json.dumps(search_layout(design, substitution=supplier)))
    rotation = selected_rotation(search)
    assert _same(report['search'], search)
    assert report['rotation_deg'] == rotation
    bom = json.loads(json.dumps(bom_record(parse_design(design, substitution=supplier, rotation_deg=rotation))))
    assert canonical_json(report['bom']) == canonical_json(bom)
    assert step and report['step'] == {'bytes': len(step), 'sha256': hashlib.sha256(step).hexdigest()}


@settings(PROPERTY, max_examples=max(5, EXAMPLES // 3))
@given(spec=bay_specs)
def test_native_bay_is_deterministic(binary, spec):
    assert run_bay(binary, spec)[0] == run_bay(binary, spec)[0]
