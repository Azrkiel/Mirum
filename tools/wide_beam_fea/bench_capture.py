"""Validate and reduce one bench remount from its original calibrated channels."""

from datetime import datetime
from fractions import Fraction
from math import isclose
import re
from statistics import linear_regression
from sys import float_info


def fields(value, keys, label):
    if not isinstance(value, dict) or set(value) != set(keys.split()):
        raise ValueError(f'{label}: expected fields {keys}')


# Build U+FFFE and U+FFFF with chr() so the source holds no literal noncharacters.
_NONCHARACTERS = chr(0xFFFE) + chr(0xFFFF) + r'\uD800-\uDFFF'
# Identifiers: no C0 control at all.
_FORBIDDEN_ID = re.compile(r'[\x00-\x1F' + _NONCHARACTERS + ']')
# Free text: XML 1.0 admits tab, line feed and carriage return.
_FORBIDDEN_TEXT = re.compile(r'[\x00-\x08\x0B\x0C\x0E-\x1F' + _NONCHARACTERS + ']')


def _checked(value, name, forbidden):
    if not isinstance(value, str) or not value.strip() or value.strip() != value:
        raise ValueError(f'{name}: expected nonblank text')
    if forbidden.search(value):
        # C0 controls, noncharacters and lone surrogates cannot be published
        # in XML and do not belong in identifiers or record text.
        raise ValueError(f'{name}: forbidden control or noncharacter code point')
    return value


def label(value, name):
    """Identifier or code: no C0 control characters, including tab and newline."""
    return _checked(value, name, _FORBIDDEN_ID)


def free_text(value, name):
    """Descriptive text: may span lines and contain tabs."""
    return _checked(value, name, _FORBIDDEN_TEXT)


def number(value, name, *, minimum=None, positive=False):
    if (type(value) not in (int, float) or not -float_info.max <= value <= float_info.max
            or (minimum is not None and value < minimum) or (positive and value <= 0)):
        raise ValueError(f'{name}: invalid number')
    return value


def utc(value):
    if not isinstance(value, str) or not re.fullmatch(
        r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z', value,
    ):
        raise ValueError('expected a UTC timestamp ending in Z')
    return datetime.fromisoformat(value[:-1] + '+00:00')


def bounds(value, name):
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError(f'{name}: expected a lower and upper bound')
    low, high = (number(v, name) for v in value)
    if low >= high:
        raise ValueError(f'{name}: expected an increasing range')
    return low, high


def in_range(value, interval, name):
    if not interval[0] <= value <= interval[1]:
        raise ValueError(f'{name}: {value} outside registered range {interval}')


def validate_setup(plan, verify_certificate):
    fixture = plan['fixture']
    fields(fixture, 'tips lever_mm ambient_range_degC max_reference_mm max_rotation_rad '
                    'max_residual_mm max_hysteresis_mm', 'fixture')
    for name in ('lever_mm', 'max_reference_mm', 'max_rotation_rad', 'max_residual_mm',
                 'max_hysteresis_mm'):
        number(fixture[name], name, minimum=0)
    bounds(fixture['ambient_range_degC'], 'ambient_range_degC')
    units = dict(force='N', reference='mm', rotation='rad', ambient='degC')
    tips = fixture['tips']
    if not isinstance(tips, dict) or not tips or tips.keys() & units.keys():
        raise ValueError('expected separate, named tip channels')
    if not isclose(sum(number(w, 'tip weight', positive=True) for w in tips.values()),
                   1, rel_tol=0, abs_tol=1e-12):
        raise ValueError('tip weights must sum to one')
    units.update(dict.fromkeys(tips, 'mm'))
    sensors = plan['sensors']
    if not isinstance(sensors, dict) or sensors.keys() != units.keys():
        raise ValueError('sensor channels must match fixture')
    devices = set()
    for channel, sensor in sensors.items():
        label(channel, 'channel')
        fields(sensor, 'device_id raw_unit unit raw_range resolution scale offset certificate '
                       'calibrated_at valid_until', f'{channel} sensor')
        label(sensor['device_id'], 'device ID')
        if sensor['device_id'] in devices:
            raise ValueError('device ID shared by sensor channels')
        devices.add(sensor['device_id'])
        label(sensor['raw_unit'], 'raw unit')
        if sensor['unit'] != units[channel]:
            raise ValueError(f'{channel}: expected calibrated {units[channel]}')
        bounds(sensor['raw_range'], f'{channel} raw range')
        number(sensor['resolution'], f'{channel} raw resolution', positive=True)
        if number(sensor['scale'], f'{channel} scale') == 0:
            raise ValueError(f'{channel}: zero calibration scale')
        number(sensor['offset'], f'{channel} offset')
        calibrated, expires = utc(sensor['calibrated_at']), utc(sensor['valid_until'])
        if not calibrated <= utc(plan['frozen_at']) < expires:
            raise ValueError(f'{channel}: calibration invalid at plan lock')
        verify_certificate(sensor)

    steps = plan['steps']
    if not isinstance(steps, list):
        raise ValueError('expected registered force steps')
    phase_windows = {key: [] for key in ('zero', 'load', 'unload', 'final_zero')}
    for step in steps:
        fields(step, 'phase force_range_N', 'step')
        phase = label(step['phase'], 'phase')
        if phase not in phase_windows:
            raise ValueError(f'unknown phase {phase}')
        phase_windows[phase].append(bounds(step['force_range_N'], 'force window'))
    zero, load, unload, final_zero = phase_windows.values()
    expected = [key for key, windows in phase_windows.items() for _ in windows]
    if ([step['phase'] for step in steps] != expected or len(zero) != 1 or len(final_zero) != 1
            or len(load) < 2 or not unload):
        raise ValueError('require zero, multiple increasing loads, unloading, and final zero')
    for window in zero + final_zero:
        in_range(0, window, 'zero window')
    _ordered(zero + load, 'loading windows')
    _ordered(final_zero + unload[::-1], 'unloading windows')
    if unload[0][1] >= load[-1][0]:
        raise ValueError('unloading must start below the peak loading window')
    index = plan['comparison_step']
    if type(index) is not int or not 1 <= index <= len(load):
        raise ValueError('comparison_step must identify a loading frame')


def _ordered(windows, name):
    if any(left[1] >= right[0] for left, right in zip(windows, windows[1:])):
        raise ValueError(f'{name} must be increasing and disjoint')


def calibrated_frames(capture, plan, sealed):
    frames = capture['frames']
    if not isinstance(frames, list) or len(frames) > len(plan['steps']):
        raise ValueError('unexpected frame count')
    if capture['result'] == 'complete' and len(frames) != len(plan['steps']):
        raise ValueError('incomplete frame sequence')

    past = utc(plan['frozen_at'])
    for index, frame in enumerate(frames):
        fields(frame, 'step at raw', 'frame')
        if type(frame['step']) is not int or frame['step'] != index:
            raise ValueError('wrong or repeated frame step')
        at = utc(frame['at'])
        if not past < at <= sealed:
            raise ValueError('frame timestamp outside ordered post-freeze, pre-seal sequence')
        past = at
        if not isinstance(frame['raw'], dict) or frame['raw'].keys() != plan['sensors'].keys():
            raise ValueError('frame channel mismatch')
        reading = {}
        for channel, sensor in plan['sensors'].items():
            if not utc(sensor['calibrated_at']) <= at < utc(sensor['valid_until']):
                raise ValueError(f'{channel}: calibration invalid at capture')
            raw = number(frame['raw'][channel], f'{channel} raw reading')
            in_range(raw, sensor['raw_range'], f'{channel} raw reading')
            if Fraction(str(raw)) % Fraction(str(sensor['resolution'])):
                raise ValueError(f'{channel}: raw reading off resolution grid')
            reading[channel] = number(raw * sensor['scale'] + sensor['offset'], channel)
        yield reading


def reduce_frames(readings, plan):
    fixture = plan['fixture']
    zero = readings[0]
    trace = []
    for reading, step in zip(readings, plan['steps']):
        force = reading['force']
        in_range(force, step['force_range_N'], 'measured force')
        in_range(reading['ambient'], fixture['ambient_range_degC'], 'ambient')
        reference = reading['reference'] - zero['reference']
        rotation = reading['rotation'] - zero['rotation']
        in_range(abs(reference), [0, fixture['max_reference_mm']], 'reference motion')
        in_range(abs(rotation), [0, fixture['max_rotation_rad']], 'root rotation')
        tip = sum(weight * (reading[ch] - zero[ch]) for ch, weight in fixture['tips'].items())
        observed = number(tip - reference - fixture['lever_mm'] * rotation, 'corrected displacement')
        trace.append(dict(phase=step['phase'], force_N=force, observed_mm=observed,
                          reference_mm=reference, rotation_rad=rotation, ambient_degC=reading['ambient']))
    residual = trace[-1]['observed_mm']
    in_range(abs(residual), [0, fixture['max_residual_mm']], 'return-to-zero residual')
    loading = [row for row in trace if row['phase'] in ('zero', 'load')]
    forces = [row['force_N'] for row in loading]
    depths = [row['observed_mm'] for row in loading]
    hysteresis = []
    for row in trace:
        if row['phase'] != 'unload':
            continue
        force = row['force_N']
        in_range(force, (forces[0], forces[-1]), 'unloading interpolation force')
        upper = next(i for i in range(1, len(forces)) if force <= forces[i])
        fraction = (force - forces[upper - 1]) / (forces[upper] - forces[upper - 1])
        same_force = depths[upper - 1] + fraction * (depths[upper] - depths[upper - 1])
        hysteresis.append(number(row['observed_mm'] - same_force, 'hysteresis'))
    maximum = max(map(abs, hysteresis))
    in_range(maximum, [0, fixture['max_hysteresis_mm']], 'matched-force hysteresis')
    slope = number(linear_regression(forces, depths).slope, 'compliance slope')
    return dict(trace=trace, residual_mm=residual, max_hysteresis_mm=maximum,
                observed_slope_mm_per_N=slope)
