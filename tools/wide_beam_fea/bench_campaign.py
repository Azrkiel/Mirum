"""Offline H6 pretest, split and measurement audit. No approval or product API."""

import argparse
from collections import Counter
from contextlib import ExitStack, contextmanager
from hashlib import sha256
import json
from math import sqrt
from os import O_RDONLY, close, fsync, link
from os import open as os_open
from pathlib import Path
import re
from statistics import mean
import sys
from tempfile import NamedTemporaryFile

from tools.wide_beam_fea import bench_capture, bench_comparison
from tools.wide_beam_fea.bench_capture import bounds, fields, free_text, in_range, label, number, utc
from tools.wide_beam_fea.bench_plot import response_plot

LEGACY_PLAN = 'mirum-bench-pretest/2'
BOUND_PREDICTION_PLAN = 'mirum-bench-pretest/3'
PLAN = 'mirum-bench-pretest/4'
PREDICTION = 'mirum-bench-prediction/1'
CAPTURE = 'mirum-bench-capture/2'
EXPORT = 'mirum-bench-instrument-export/1'
CALIBRATION = 'mirum-bench-calibration/1'
LEGACY_MANIFEST = 'mirum-bench-capture-index/1'
MANIFEST = 'mirum-bench-capture-index/2'
REPORT = 'mirum-bench-discrepancy/2'
REVIEW = 'withheld_for_independent_review'
_MAX_JSON_DEPTH = 64


def _identity(value):
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{64}', value):
        raise ValueError('expected lowercase SHA-256')
    return value


def _matched(data, expected, name):
    if sha256(data).hexdigest() != _identity(expected):
        raise ValueError(f'{name} digest mismatch')
    if not data:
        raise ValueError(f'{name} is empty')


def _json(data):
    def pairs(items):
        values = dict(items)
        if len(values) != len(items):
            raise ValueError('duplicate JSON key')
        return values

    def finite_float(value):
        return number(float(value), 'JSON number')

    decoded = data.decode('utf-8')
    depth, in_string, escaped = 0, False, -1
    for token in re.finditer(r'["\\{}\[\]]', decoded):
        char = token[0]
        if in_string:
            if token.start() != escaped:
                if char == '\\':
                    escaped = token.end()
                elif char == '"':
                    in_string = False
        elif char == '"':
            in_string = True
        elif char in '[{':
            depth += 1
            if depth > _MAX_JSON_DEPTH:
                raise ValueError(f'JSON nesting exceeds {_MAX_JSON_DEPTH} containers')
        elif char in ']}':
            depth -= 1
    try:
        return json.loads(decoded, object_pairs_hook=pairs,
                          parse_int=lambda s: number(int(s), 'JSON integer'),
                          parse_float=finite_float, parse_constant=finite_float)
    except RecursionError as error:
        raise ValueError('JSON nesting exceeds decoder limit') from error


def _json_text(value):
    return json.dumps(value, indent=2, sort_keys=True, allow_nan=False)


def _strings(value, name):
    if not isinstance(value, list):
        raise ValueError(f'{name}: expected a list')
    unique = {label(item, name) for item in value}
    if len(unique) != len(value):
        raise ValueError(f'{name}: repeated entries')
    return unique


class _Artifacts:
    def __init__(self, objects):
        self.objects = objects
        self.checked = set()

    def read(self, identity):
        data = (self.objects / _identity(identity)).read_bytes()
        _matched(data, identity, 'artifact')
        return data

    def store(self, data):
        identity = sha256(data).hexdigest()
        destination = self.objects / identity
        with _staged(destination, data) as temporary:
            try:
                link(temporary, destination)
            except FileExistsError:
                self.read(identity)
            else:
                _sync_directory(self.objects)
        return identity

    def verify(self, identity):
        path = self.objects / _identity(identity)
        if identity in self.checked:
            return
        if not path.is_file():
            raise ValueError(f'missing artifact {identity}')
        with path.open('rb') as stream:
            digest = sha256()
            size = 0
            for chunk in iter(lambda: stream.read(1 << 20), b''):
                digest.update(chunk)
                size += len(chunk)
            if not size:
                raise ValueError(f'empty artifact {identity}')
            if digest.hexdigest() != identity:
                raise ValueError(f'artifact digest mismatch {identity}')
        self.checked.add(identity)

    def certificate(self, sensor):
        record = _json(self.read(sensor['certificate']))
        expected = {key: value for key, value in sensor.items() if key != 'certificate'}
        fields(record, 'schema document ' + ' '.join(expected), 'calibration record')
        bounds(record['raw_range'], 'calibration record raw range')
        if record['schema'] != CALIBRATION or any(
                type(record[key]) is bool or record[key] != value for key, value in expected.items()):
            raise ValueError('calibration record does not match sensor')
        self.verify(record['document'])


def _gradients(budget):
    return [budget[key] for key in ('prediction_gradient', 'observation_gradient', 'covariance')]


def _validate_budget(budget, k, plan, displacement_sensitivities=None, *, sample_key=None):
    fields(budget, 'sources prediction_gradient observation_gradient covariance', 'uncertainty budget')
    sources = budget['sources']
    if not isinstance(sources, list) or not sources:
        raise ValueError('uncertainty budget requires traceable input sources')
    channels = ('force', 'reference', 'rotation', *plan['fixture']['tips'])
    if sample_key == 'step':
        steps = [i for i, step in enumerate(plan['steps']) if step['phase'] in ('zero', 'load')]
        required = {(channel, step) for channel in channels for step in steps}
        quantity = 'slope'
    elif sample_key == 'sample':
        required = {(channel, 'load') for channel in channels} | {(channel, 'zero') for channel in channels[1:]}
        quantity = 'displacement'
    samples = {}
    for i, source in enumerate(sources):
        sample = sample_key and isinstance(source, dict) and bool(source.keys() & {'channel', sample_key})
        fields(source, 'id unit basis' + (f' channel {sample_key}' if sample else ''), 'uncertainty source')
        for key in ('id', 'unit'):
            label(source[key], f'uncertainty source {key}')
        free_text(source['basis'], 'uncertainty source basis')
        if sample:
            channel, position = source['channel'], source[sample_key]
            position_type = int if sample_key == 'step' else str
            if channel not in channels or type(position) is not position_type or (channel, position) not in required:
                raise ValueError(f'invalid {quantity} sample channel or {sample_key}')
            if (channel, position) in samples:
                raise ValueError(f'duplicate {quantity} sample channel and {sample_key}')
            samples[channel, position] = i
    _strings([source['id'] for source in sources], 'uncertainty source ID')
    prediction, observation, covariance = _gradients(budget)
    if not isinstance(covariance, list) or len(covariance) != len(sources):
        raise ValueError('covariance must match source ordering')
    sample_indices = set(samples.values())
    for vector in (prediction, observation, *covariance):
        if not isinstance(vector, list) or len(vector) != len(sources):
            raise ValueError('gradients and covariance rows must match source ordering')
        for i, value in enumerate(vector):
            if (vector is prediction or vector is observation) and i in sample_indices:
                if value is not None:
                    raise ValueError(f'sample requires a derived {quantity} sensitivity (null)')
            else:
                number(value, 'uncertainty coefficient')
    if sample_key and samples.keys() != required:
        raise ValueError(f'{quantity} budget requires all load and initial zero samples')
    floors = {}
    for i, (channel, floor) in _resolution_floors(budget, plan, sample_key).items():
        if sources[i]['unit'] != plan['sensors'][channel]['unit']:
            raise ValueError(f'{channel}: wrong uncertainty unit')
        if covariance[i][i] <= 0 or sqrt(covariance[i][i]) < floor:
            raise ValueError(f'{channel}: below calibrated resolution floor')
        floors[i] = floor * floor
        if displacement_sensitivities is not None and (prediction[i], observation[i]) != displacement_sensitivities[channel]:
            raise ValueError(f'{channel}: wrong displacement sensitivity')
    # Quantization noise in separate readings is independent and cannot be
    # cancelled by declared correlations. The comparison enforces it again
    # with the derived sensitivities.
    bench_comparison.require_independent_floors(covariance, floors)
    if not sample_key:
        bench_comparison.discrepancy_interval(0, 0, *_gradients(budget), coverage_factor=k,
                                              floor_variances=floors)


def _resolution_floors(budget, plan, sample_key):
    """Map each registered reading's source index to (channel, floor standard
    uncertainty), the independent quantization (|scale| × resolution)/√12."""
    sources = budget['sources']
    if sample_key:
        checks = [(source['channel'], i) for i, source in enumerate(sources) if 'channel' in source]
    else:
        indices = {source['id']: i for i, source in enumerate(sources)}
        channels = ('force', 'reference', 'rotation', *plan['fixture']['tips'])
        if any(ch not in indices for ch in channels):
            raise ValueError('missing uncertainty source for a measurement channel')
        checks = [(ch, indices[ch]) for ch in channels]
    floors = {}
    for channel, i in checks:
        sensor = plan['sensors'][channel]
        floors[i] = channel, number(abs(sensor['scale']) * sensor['resolution'] / sqrt(12),
                                    'calibrated resolution floor', positive=True)
    return floors


def _floor_variances(budget, plan, sample_key):
    return {i: floor * floor for i, (_, floor) in _resolution_floors(budget, plan, sample_key).items()}


_PREDICTION_PARAMETERS = 'candidate span_mm slope_mm_per_N mesh_allowance_mm force_range_N'


def _check_prediction(prediction, plan, artifacts):
    record = _json(artifacts.read(prediction['record']))
    fields(record, f'schema bench_case document {_PREDICTION_PARAMETERS}', 'prediction record')
    if record['schema'] != PREDICTION or record['bench_case'] != plan['bench_case']:
        raise ValueError('wrong prediction record schema or bench case')
    for key in ('span_mm', 'slope_mm_per_N', 'mesh_allowance_mm'):
        number(record[key], f'prediction record {key}')
    bounds(record['force_range_N'], 'prediction record force range')
    for key in _PREDICTION_PARAMETERS.split():
        if prediction[key] != record[key]:
            raise ValueError(f'prediction record differs in {key}')
    if record['document'] in (record['candidate'], prediction['record']):
        raise ValueError('archived prediction package must differ from the candidate and record')
    if record['document'] in plan['evidence'].values():
        raise ValueError('archived prediction package reuses a pretest evidence artifact')
    artifacts.verify(record['document'])


def _pretest(data, artifacts):
    plan = _json(data)
    fields(plan, 'schema protocol_id bench_case frozen_at owner_id operator_id reviewer_id '
                 'intended_use evidence developed_article_ids sensors runs fixture steps '
                 'comparison_step tolerance_mm coverage_factor coverage_statement exclusion_codes '
                 'campaign_rule', 'pretest')
    if plan['schema'] not in (LEGACY_PLAN, BOUND_PREDICTION_PLAN, PLAN) or plan['campaign_rule'] != 'all_held_out':
        raise ValueError('unsupported pretest schema or campaign rule')
    utc(plan['frozen_at'])
    for key in ('protocol_id', 'bench_case'):
        label(plan[key], key)
    for key in ('intended_use', 'coverage_statement'):
        free_text(plan[key], key)
    _strings([plan[key] for key in ('owner_id', 'operator_id', 'reviewer_id')], 'accountable role ID')
    number(plan['tolerance_mm'], 'discrepancy tolerance', positive=True)
    k = number(plan['coverage_factor'], 'coverage factor', minimum=1)
    developed = _strings(plan['developed_article_ids'], 'development article ID')
    _strings(plan['exclusion_codes'], 'exclusion code')
    fields(plan['evidence'], 'owner_plan fixture split_history method uncertainty operator_qualification',
           'pretest evidence')
    for identity in plan['evidence'].values():
        artifacts.verify(identity)
    bench_capture.validate_setup(plan, artifacts.certificate)

    runs = plan['runs']
    if not isinstance(runs, dict) or not runs:
        raise ValueError('expected planned runs')
    mounted = set()
    article_by_record = {}
    split = set()
    for run_id, run in runs.items():
        label(run_id, 'run ID')
        if not isinstance(run, dict) or run.get('role') not in ('calibration', 'held_out'):
            raise ValueError('expected a calibration or held_out run')
        held_out = run['role'] == 'held_out'
        keys = 'article_id remount_id role article_record span_range_mm'
        fields(run, keys + (' prediction' if held_out else ''), 'planned run')
        article = label(run['article_id'], 'physical article ID')
        if held_out and article in developed:
            raise ValueError(f'{run_id}: held-out article occurs in development history')
        if not held_out and article not in developed:
            raise ValueError(f'{run_id}: calibration article absent from development history')
        mounting = (article, label(run['remount_id'], 'remount ID'))
        if mounting in mounted:
            raise ValueError(f'{run_id}: repeated physical article/remount')
        mounted.add(mounting)
        split.add(run['role'])
        artifacts.verify(run['article_record'])
        if article_by_record.setdefault(run['article_record'], article) != article:
            raise ValueError('same article record assigned to distinct article IDs')
        low, _ = bounds(run['span_range_mm'], 'installed span')
        number(low, 'span lower bound', positive=True)
        if held_out:
            prediction = run['prediction']
            fields(prediction, f'record {_PREDICTION_PARAMETERS} displacement_budget slope_budget', 'prediction')
            for name in ('record', 'candidate'):
                artifacts.verify(prediction[name])
            if prediction['record'] == prediction['candidate']:
                raise ValueError('prediction record and candidate share an artifact')
            in_range(number(prediction['span_mm'], 'predicted span', positive=True),
                     run['span_range_mm'], 'predicted span')
            number(prediction['slope_mm_per_N'], 'predicted compliance')
            number(prediction['mesh_allowance_mm'], 'empirical numerical allowance', minimum=0)
            window = bounds(prediction['force_range_N'], 'prediction force domain')
            if plan['schema'] != LEGACY_PLAN:
                _check_prediction(prediction, plan, artifacts)
            for step in plan['steps']:
                if step['phase'] == 'load':
                    for bound in step['force_range_N']:
                        in_range(bound, window, 'loading window vs prediction domain')
            if plan['schema'] == PLAN:
                _validate_budget(prediction['displacement_budget'], k, plan, sample_key='sample')
            else:
                sensitivities = _displacement_sensitivities(prediction, plan['fixture'])
                _validate_budget(prediction['displacement_budget'], k, plan, sensitivities)
            _validate_budget(prediction['slope_budget'], k, plan,
                             sample_key=None if plan['schema'] == LEGACY_PLAN else 'step')
    if split != {'calibration', 'held_out'}:
        raise ValueError('require both calibration and held-out runs')
    return plan


def _export_frames(original, run_id, plan):
    export = _json(original)
    fields(export, 'schema run_id devices frames', 'instrument export')
    devices = {channel: sensor['device_id'] for channel, sensor in plan['sensors'].items()}
    if export['schema'] != EXPORT or export['run_id'] != run_id or export['devices'] != devices:
        raise ValueError('instrument export differs from planned run or devices')
    if not isinstance(export['frames'], list):
        raise ValueError('instrument export frames must be a list')
    return export['frames']


def _bound_capture(data, run_id, plan, plan_sha, result):
    capture = _json(data)
    fields(capture, 'schema run_id plan_sha256 operator_id original installed_span_mm '
                    'frames result events', 'capture')
    if (capture['schema'] != CAPTURE or capture['run_id'] != run_id
            or capture['plan_sha256'] != plan_sha or capture['operator_id'] != plan['operator_id']):
        raise ValueError('wrong capture schema, run, pretest binding or operator')
    result['original_sha256'] = _identity(capture['original'])
    if ('acquisition_export_sha256' in result
            and capture['original'] != result['acquisition_export_sha256']):
        raise ValueError('capture original differs from acquisition export digest')
    return capture


def _capture(data, run_id, run, plan, plan_sha, sealed, artifacts, result, periods):
    capture = _bound_capture(data, run_id, plan, plan_sha, result)
    original = artifacts.read(capture['original'])
    if capture['original'] in artifacts.checked:
        raise ValueError('original export already used as pretest evidence')
    frames = _export_frames(original, run_id, plan)
    if frames != capture['frames']:
        raise ValueError('instrument export differs from capture frames')
    # JSON booleans compare equal to 0 and 1 in Python. Validate numeric types
    # on both sides of the comparison before reducing the instrument frames.
    for frame in capture['frames']:
        if type(frame['step']) is not int:
            raise ValueError('invalid capture step')
        for value in frame['raw'].values():
            number(value, 'capture raw reading')
    capture['frames'] = frames
    if capture['result'] not in ('complete', 'stopped'):
        raise ValueError('unknown capture result')
    events = capture['events']
    if not isinstance(events, list):
        raise ValueError('expected event list')
    result['events'] = events
    readings = list(bench_capture.calibrated_frames(capture, plan, sealed))
    times = [utc(frame['at']) for frame in capture['frames']]
    event_times = _event_times(events, utc(plan['frozen_at']), sealed)
    times.extend(event_times)
    if times:
        periods[run_id] = (min(times), max(times))
    if capture['result'] == 'stopped':
        if not events:
            raise ValueError('stopped run requires at least one reason')
        if event_times[-1] < max(times):
            raise ValueError('frame after stop event')
        result['status'] = 'stopped'
        result['registered_exclusion'] = all(e['code'] in plan['exclusion_codes'] for e in events)
        return
    if events:
        raise ValueError('logged event requires stopped capture')
    span = number(capture['installed_span_mm'], 'installed span')
    in_range(span, run['span_range_mm'], 'installed span')
    result['installed_span_mm'] = span
    result.update(bench_capture.reduce_frames(readings, plan))
    if run['role'] == 'calibration':
        result['status'] = 'calibration_only'
    else:
        if span != run['prediction']['span_mm']:
            raise ValueError('installed span differs from frozen prediction span')
        _compare(result, run['prediction'], plan)


def _event_times(events, frozen, sealed=None):
    """Validate stop events: fields, code and detail text, strictly increasing
    UTC times after the plan freeze and, once known, not after the seal."""
    if not isinstance(events, list):
        raise ValueError('expected event list')
    times, last = [], frozen
    for event in events:
        fields(event, 'code at detail', 'event')
        label(event['code'], 'event code')
        free_text(event['detail'], 'event detail')
        at = utc(event['at'])
        if not last < at or (sealed is not None and at > sealed):
            raise ValueError('event outside ordered post-freeze, pre-seal interval')
        times.append(at)
        last = at
    return times


def _slope_gradients(budget, trace, slope, fixture):
    # trace[i] is plan step i. Map plan step indices to fitted-frame positions
    # explicitly instead of assuming the fitted steps come first.
    fitted = [i for i, row in enumerate(trace) if row['phase'] in ('zero', 'load')]
    if not fitted or trace[fitted[0]]['phase'] != 'zero' or fitted[0] != 0:
        raise ValueError('slope fit requires the initial zero as plan step 0')
    position = {step: n for n, step in enumerate(fitted)}
    loading = [trace[i] for i in fitted]
    forces = [row['force_N'] for row in loading]
    center_force = mean(forces)
    center_depth = mean(row['observed_mm'] for row in loading)
    centered = [force - center_force for force in forces]
    total = sum(force**2 for force in centered)
    displacement = [force / total for force in centered]
    # Changing the initial sample shifts every subsequent corrected reading.
    displacement[0] = -sum(displacement[1:])
    force = [(row['observed_mm'] - center_depth - 2 * slope * x) / total
             for row, x in zip(loading, centered)]
    weights = dict(fixture['tips'], reference=-1, rotation=-fixture['lever_mm'])
    prediction, observation, covariance = _gradients(budget)
    prediction, observation = prediction.copy(), observation.copy()
    for i, source in enumerate(budget['sources']):
        if 'channel' in source:
            channel, n = source['channel'], position[source['step']]
            prediction[i] = 0
            observation[i] = force[n] if channel == 'force' else displacement[n] * weights[channel]
    return prediction, observation, covariance


def _displacement_sensitivities(prediction, fixture):
    sensitivities = {ch: (0, weight) for ch, weight in fixture['tips'].items()}
    sensitivities.update(force=(prediction['slope_mm_per_N'], 0), reference=(0, -1),
                         rotation=(0, -fixture['lever_mm']))
    return sensitivities


def _displacement_gradients(prediction, fixture):
    budget = prediction['displacement_budget']
    predicted, observed, covariance = _gradients(budget)
    predicted, observed = predicted.copy(), observed.copy()
    sensitivities = _displacement_sensitivities(prediction, fixture)
    for i, source in enumerate(budget['sources']):
        if 'channel' in source:
            pred, obs = sensitivities[source['channel']]
            predicted[i], observed[i] = (0, -obs) if source['sample'] == 'zero' else (pred, obs)
    return predicted, observed, covariance


def _compare(result, prediction, plan):
    trace = result['trace']
    frame = trace[plan['comparison_step']]
    force, observed = frame['force_N'], frame['observed_mm']
    slope = prediction['slope_mm_per_N']
    k = plan['coverage_factor']
    observed_slope = result['observed_slope_mm_per_N']
    budget = prediction['slope_budget']
    legacy = plan['schema'] == LEGACY_PLAN
    gradients = _gradients(budget) if legacy else _slope_gradients(budget, trace, observed_slope, plan['fixture'])
    # Enforce the independent resolution floors with the sensitivities used.
    error, standard, interval = bench_comparison.discrepancy_interval(
        slope, observed_slope, *gradients, coverage_factor=k,
        floor_variances=_floor_variances(budget, plan, None if legacy else 'step'),
    )
    displacement = (_displacement_gradients(prediction, plan['fixture']) if plan['schema'] == PLAN
                    else _gradients(prediction['displacement_budget']))
    displacement_floors = _floor_variances(prediction['displacement_budget'], plan,
                                           'sample' if plan['schema'] == PLAN else None)
    steps = Counter()
    for row in trace:
        if row['phase'] == 'load':
            row['predicted_mm'] = number(row['force_N'] * slope, 'predicted trace')
            comparison = bench_comparison.compare(
                row['predicted_mm'], row['observed_mm'], *displacement,
                coverage_factor=k, mesh_mm=prediction['mesh_allowance_mm'], tolerance_mm=plan['tolerance_mm'],
                floor_variances=displacement_floors)
            row['displacement'] = comparison
            steps[comparison['disposition']] += 1
    result.update(status='compared', prediction_sha256=prediction['record'],
                  candidate_sha256=prediction['candidate'], comparison_force_N=force,
                  predicted_mm=frame['predicted_mm'], observed_mm=observed, displacement=frame['displacement'],
                  disposition=_screen(steps),
                  slope=dict(predicted_mm_per_N=slope, observed_mm_per_N=observed_slope,
                             discrepancy_mm_per_N=error, standard_mm_per_N=standard,
                             interval_mm_per_N=interval))


def _manifest(data, plan, plan_sha):
    manifest = _json(data)
    fields(manifest, 'schema plan_sha256 sealed_at captures', 'capture index')
    if manifest['schema'] not in (LEGACY_MANIFEST, MANIFEST) or _identity(manifest['plan_sha256']) != plan_sha:
        raise ValueError('wrong capture index schema or pretest binding')
    sealed = utc(manifest['sealed_at'])
    if not utc(plan['frozen_at']) < sealed:
        raise ValueError('capture index sealed before pretest freeze')
    captures = manifest['captures']
    if not isinstance(captures, dict):
        raise ValueError('expected capture mapping')
    unknown = set(captures) - set(plan['runs'])
    if unknown:
        raise ValueError(f'capture index names unplanned runs {sorted(unknown)}')
    identities = []
    for binding in captures.values():
        if manifest['schema'] == MANIFEST:
            fields(binding, 'capture_sha256 export_sha256', 'indexed capture')
            _identity(binding['export_sha256'])
            binding = binding['capture_sha256']
        identities.append(_identity(binding))
    if len(set(identities)) != len(captures):
        raise ValueError('one capture bound to several runs')
    return manifest, sealed


def _screen(held_out):
    if held_out['withheld']:
        return 'withheld'
    for disposition in ('outside', 'inconclusive'):
        if held_out[disposition]:
            return disposition
    return 'within'


def audit(plan_bytes, plan_sha, manifest_bytes, manifest_sha, objects):
    """Audit a sealed campaign. Raises ValueError for plan or index faults.

    Faults in an individual capture are retained in the report as ``invalid``
    and withhold the campaign screen; they never remove a held-out run from
    the denominator. The report is a screen for independent review only.
    """
    _matched(plan_bytes, plan_sha, 'pretest')
    _matched(manifest_bytes, manifest_sha, 'capture index')
    objects = Path(objects)
    artifacts = _Artifacts(objects)
    plan = _pretest(plan_bytes, artifacts)
    manifest, sealed = _manifest(manifest_bytes, plan, plan_sha)

    rows = {}
    originals = {}
    periods = {}
    for run_id, run in plan['runs'].items():
        base = dict(role=run['role'], article_id=run['article_id'], remount_id=run['remount_id'])
        binding = manifest['captures'].get(run_id)
        if binding is None:
            rows[run_id] = dict(base, status='missing')
            continue
        if manifest['schema'] == MANIFEST:
            base['acquisition_export_sha256'] = binding['export_sha256']
            binding = binding['capture_sha256']
        identity = binding
        base['capture_sha256'] = identity
        result = dict(base)
        try:
            _capture(artifacts.read(identity), run_id, run, plan, plan_sha,
                     sealed, artifacts, result, periods)
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError) as error:
            result = dict(base, **{key: result[key] for key in ('original_sha256', 'events') if key in result},
                          status='invalid', reason=f'{type(error).__name__}: {error}')
        rows[run_id] = result
        original = result.get('original_sha256')
        if original is not None and original == result.get('acquisition_export_sha256', original):
            originals.setdefault(original, []).append(run_id)
    conflicts = {}
    previous = None
    for run_id in sorted(periods, key=periods.get):
        start, end = periods[run_id]
        if previous is not None and start <= periods[previous][1]:
            conflicts.update(dict.fromkeys((previous, run_id), 'overlapping fixture use'))
            if end <= periods[previous][1]:
                continue
        previous = run_id
    for shared in originals.values():
        if len(shared) > 1:
            conflicts.update(dict.fromkeys(shared, 'original export shared by several runs'))
    for run_id, reason in conflicts.items():
        row = rows[run_id]
        if row['status'] == 'invalid':
            continue
        rows[run_id] = {key: row[key] for key in ('role', 'article_id', 'remount_id', 'capture_sha256',
                                                  'original_sha256', 'acquisition_export_sha256', 'events') if key in row}
        rows[run_id].update(status='invalid', reason=reason)

    held = [row for row in rows.values() if row['role'] == 'held_out']
    compared = [row for row in held if row['status'] == 'compared']
    tally = Counter(row['disposition'] for row in compared)
    withholding = []
    if plan['schema'] == LEGACY_PLAN:
        withholding.append('Legacy plan lacks a bound structured prediction and derived slope sensitivities.')
    if plan['schema'] != PLAN:
        withholding.append('Legacy plan lacks explicit initial zero uncertainty for displacement.')
    if manifest['schema'] == LEGACY_MANIFEST:
        withholding.append('Legacy index lacks independently recorded acquisition export digests.')
    for run_id, row in sorted(rows.items()):
        if row['status'] not in ('compared', 'calibration_only'):
            role = row['role'].replace('_', '-')
            withholding.append(f"{run_id} ({role}) is {row['status']}.")
    summary = dict(planned=len(held), distinct_articles=len({row['article_id'] for row in held}),
                   compared=len(compared), withheld=len(held) - len(compared),
                   within=tally['within'], outside=tally['outside'], inconclusive=tally['inconclusive'])
    return dict(
        schema=REPORT, plan_sha256=plan_sha, capture_index_sha256=manifest_sha,
        protocol_id=plan['protocol_id'], bench_case=plan['bench_case'],
        intended_use=plan['intended_use'], frozen_at=plan['frozen_at'],
        sealed_at=manifest['sealed_at'], campaign_rule=plan['campaign_rule'],
        coverage_factor=plan['coverage_factor'], coverage_statement=plan['coverage_statement'],
        tolerance_mm=plan['tolerance_mm'], comparison_step=plan['comparison_step'],
        evidence=dict(plan['evidence']), runs=rows, held_out=summary,
        campaign_screen='withheld' if withholding else _screen(summary),
        campaign_withholding_reasons=withholding, decision=REVIEW,
        screen_scope=dict(displacement='each_load', slope='reported_not_screened',
                          mesh='widens_decision_bounds_only'),
        limitations=[
            'software screen of supplied records; not a physical validation or conformity claim',
            'slope discrepancy is reported, not screened against a tolerance',
            'mesh allowance widens the decision bounds but is not pooled into statistical uncertainty',
            'uncertainty budgets, coverage factor and tolerance are caller-declared inputs',
            'timestamps and digest anchors are supplied by the caller; pre-registration and acquisition time require independent evidence',
            'certificate attribution and export contents are checked for consistency; instrument origin and certificate authenticity require review',
            'evidence documents require content review, including any document cited for multiple roles',
            'acceptance requires independent review and engineering-owner decision',
        ],
    )


_NEEDED = None  # Placeholder for required template values.


def template(kind):
    """Unfilled structural skeletons for the current input schemas."""
    budget = dict(sources=[dict(id=_NEEDED, unit=_NEEDED, basis=_NEEDED)],
                  prediction_gradient=[_NEEDED], observation_gradient=[_NEEDED],
                  covariance=[[_NEEDED]])
    sensor = dict(device_id=_NEEDED, raw_unit=_NEEDED, unit=_NEEDED, raw_range=[_NEEDED, _NEEDED],
                  resolution=_NEEDED, scale=_NEEDED, offset=_NEEDED, certificate=_NEEDED,
                  calibrated_at=_NEEDED, valid_until=_NEEDED)
    if kind == 'pretest':
        sample = dict(budget['sources'][0], channel=_NEEDED)
        budget.update(prediction_gradient=[None], observation_gradient=[None])
        slope_budget = dict(budget, sources=[dict(sample, step=_NEEDED)])
        budget['sources'] = [dict(sample, sample=_NEEDED)]
        return dict(
            schema=PLAN, protocol_id=_NEEDED, bench_case=_NEEDED, frozen_at=_NEEDED,
            owner_id=_NEEDED, operator_id=_NEEDED, reviewer_id=_NEEDED, intended_use=_NEEDED,
            evidence=dict.fromkeys(('owner_plan', 'fixture', 'split_history', 'method',
                                    'uncertainty', 'operator_qualification')),
            developed_article_ids=[_NEEDED],
            sensors={name: dict(sensor) for name in ('force', 'tip', 'reference', 'rotation', 'ambient')},
            runs={
                'calibration-run': dict(article_id=_NEEDED, remount_id=_NEEDED, role='calibration',
                                        article_record=_NEEDED, span_range_mm=[_NEEDED, _NEEDED]),
                'held-out-run': dict(article_id=_NEEDED, remount_id=_NEEDED, role='held_out',
                                     article_record=_NEEDED, span_range_mm=[_NEEDED, _NEEDED],
                                     prediction=dict(record=_NEEDED, candidate=_NEEDED, span_mm=_NEEDED,
                                                     slope_mm_per_N=_NEEDED, mesh_allowance_mm=_NEEDED,
                                                     force_range_N=[_NEEDED, _NEEDED],
                                                     displacement_budget=budget,
                                                     slope_budget=slope_budget)),
            },
            fixture=dict(tips={'tip': _NEEDED}, lever_mm=_NEEDED,
                         ambient_range_degC=[_NEEDED, _NEEDED], max_reference_mm=_NEEDED,
                         max_rotation_rad=_NEEDED, max_residual_mm=_NEEDED, max_hysteresis_mm=_NEEDED),
            steps=[dict(phase=phase, force_range_N=[_NEEDED, _NEEDED])
                   for phase in ('zero', 'load', 'load', 'unload', 'final_zero')],
            comparison_step=_NEEDED, tolerance_mm=_NEEDED, coverage_factor=_NEEDED,
            coverage_statement=_NEEDED, exclusion_codes=[_NEEDED], campaign_rule='all_held_out',
        )
    if kind == 'capture':
        return dict(schema=CAPTURE, run_id=_NEEDED, plan_sha256=_NEEDED, operator_id=_NEEDED,
                    original=_NEEDED, installed_span_mm=_NEEDED,
                    frames=[dict(step=_NEEDED, at=_NEEDED, raw=dict.fromkeys(
                        ('force', 'tip', 'reference', 'rotation', 'ambient')))],
                    result=_NEEDED, events=[])
    if kind == 'index':
        return dict(schema=MANIFEST, plan_sha256=_NEEDED, sealed_at=_NEEDED, captures={})
    if kind == 'prediction':
        return dict(schema=PREDICTION, bench_case=_NEEDED, document=_NEEDED, candidate=_NEEDED, span_mm=_NEEDED,
                    slope_mm_per_N=_NEEDED, mesh_allowance_mm=_NEEDED, force_range_N=[_NEEDED, _NEEDED])
    raise ValueError(f'unknown template {kind}')


# Staged files left by a killed process are safe to delete when no audit is
# running. A recovery anchor must be kept until its report is published.
TEMPORARY_PREFIX = '.bench-tmp-'
RECOVERY_PREFIX = '.bench-recovery-'


@contextmanager
def _staged(output, data):
    stream = NamedTemporaryFile(dir=output.parent, prefix=TEMPORARY_PREFIX, delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(data)
            stream.flush()
            fsync(stream.fileno())
        yield temporary
    finally:
        try:
            temporary.unlink()
        except OSError as exc:
            print(f'warning: staged file cleanup failed: {exc}', file=sys.stderr)


def _sync_directory(directory):
    """Best-effort directory entry durability; unsupported on some platforms."""
    try:
        descriptor = os_open(directory, O_RDONLY)
    except OSError:
        return
    try:
        fsync(descriptor)
    except OSError:
        pass
    finally:
        close(descriptor)


def _write(text, output):
    if output is None:
        print(text)
    else:
        with _staged(output, (text + '\n').encode('utf-8')) as temporary:
            link(temporary, output)
            _sync_directory(output.parent)


def _publish_report(report, output, plot_output):
    if plot_output is None:
        _write(_json_text(report), output)
        return
    if output is not None and output.resolve() == plot_output.resolve():
        raise ValueError('plot needs a distinct output file')
    plot = (response_plot(report) + '\n').encode('utf-8')
    from xml.etree import ElementTree
    try:
        ElementTree.fromstring(plot)
    except ElementTree.ParseError as exc:
        raise ValueError('invalid XML in response plot') from exc
    text = _json_text(dict(report, plot_sha256=sha256(plot).hexdigest()))
    with ExitStack() as stages:
        plot_file = stages.enter_context(_staged(plot_output, plot))
        if output is not None:
            report_file = stages.enter_context(_staged(output, (text + '\n').encode('utf-8')))
        # Retain a path-bound hard link until the report commits. Only resume
        # our own exact orphan, never adopt an unrelated pre-existing plot.
        anchor = None
        created_anchor = committed = False
        if output is not None:
            if output.exists() or output.is_symlink():
                raise FileExistsError(str(output))
            key = _json_text([str(output.absolute()), str(plot_output.absolute()), text])
            anchor = plot_output.with_name(RECOVERY_PREFIX + sha256(key.encode()).hexdigest())
            try:
                link(plot_file, anchor)
                created_anchor = True
                _sync_directory(anchor.parent)
            except FileExistsError:
                if anchor.is_symlink() or not anchor.is_file() or anchor.read_bytes() != plot:
                    raise
        try:
            try:
                link(anchor or plot_file, plot_output)
            except FileExistsError:
                if not anchor or plot_output.is_symlink() or not anchor.samefile(plot_output):
                    raise
            _sync_directory(plot_output.parent)
            # The report binds the exact SVG bytes and completes publication.
            if output is None:
                print(text, flush=True)
            else:
                link(report_file, output)
                _sync_directory(output.parent)
            committed = True
        except (OSError, KeyboardInterrupt):
            if (not output or not output.exists()) and not plot_output.is_symlink() and plot_output.exists() and plot_output.samefile(plot_file):
                plot_output.unlink()
            raise
        finally:
            # Keep a recovery link inherited from an interrupted run unless the
            # report committed; a failed resume must stay resumable.
            if anchor is not None and (committed or created_anchor):
                try:
                    anchor.unlink(missing_ok=True)
                except OSError as exc:
                    print(f'warning: plot recovery link cleanup failed: {exc}', file=sys.stderr)


def _import_capture(args, plan, artifacts):
    if args.run_id not in plan['runs']:
        raise ValueError('unplanned run')
    if args.operator_id != plan['operator_id']:
        raise ValueError('operator differs from pretest')
    original = args.export.read_bytes()
    _matched(original, args.export_sha256, 'instrument export')
    if args.export_sha256 in artifacts.checked:
        raise ValueError('original export already used as pretest evidence')
    frames = _export_frames(original, args.run_id, plan)
    span = number(args.span_mm, 'installed span', positive=True)
    events = [] if args.events is None else _json(args.events.read_bytes())
    if args.events is not None and (not isinstance(events, list) or not events):
        raise ValueError('stopped capture requires a nonempty event list')
    # The seal time is not known yet; audit also checks events against it.
    _event_times(events, utc(plan['frozen_at']))
    capture = dict(schema=CAPTURE, run_id=args.run_id, plan_sha256=args.plan_sha256,
                   operator_id=args.operator_id, original=args.export_sha256,
                   installed_span_mm=span, frames=frames,
                   result='stopped' if events else 'complete', events=events)
    artifacts.store(original)
    print(artifacts.store(_json_text(capture).encode('utf-8')))


def _run_bindings(bindings):
    result = {}
    for binding in bindings:
        # The digest never contains '=', so a run ID may.
        run_id, sep, identity = binding.rpartition('=')
        if not sep or not run_id or run_id in result:
            raise ValueError('expected at most one RUN_ID=SHA256 binding per option and run')
        result[run_id] = _identity(identity)
    return result


def _seal_index(args, plan, artifacts):
    captures = _run_bindings(args.capture)
    exports = _run_bindings(args.export_sha256)
    versioned = plan['schema'] != LEGACY_PLAN or bool(exports)
    if versioned and captures.keys() != exports.keys():
        raise ValueError('each indexed capture requires one independently recorded acquisition export digest')
    bindings = ({run: dict(capture_sha256=identity, export_sha256=exports[run])
                 for run, identity in captures.items()} if versioned else captures)
    text = _json_text(dict(schema=MANIFEST if versioned else LEGACY_MANIFEST, plan_sha256=args.plan_sha256,
                           sealed_at=args.sealed_at, captures=bindings))
    data = (text + '\n').encode('utf-8')
    _manifest(data, plan, args.plan_sha256)
    for run_id, identity in captures.items():
        result = dict(acquisition_export_sha256=exports[run_id]) if versioned else {}
        _bound_capture(artifacts.read(identity), run_id, plan, args.plan_sha256, result)
        if versioned:
            artifacts.verify(exports[run_id])
    _write(text, args.output)
    print(sha256(data).hexdigest())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    run = commands.add_parser('audit', help='audit a sealed campaign')
    run.add_argument('plan', type=Path)
    run.add_argument('plan_sha256')
    run.add_argument('index', type=Path)
    run.add_argument('index_sha256')
    run.add_argument('objects', type=Path, help='directory of artifacts named by SHA-256')
    run.add_argument('--output', type=Path, help='new report file (refuses to overwrite)')
    run.add_argument('--plot', type=Path, help='new SVG force–displacement plot')
    check = commands.add_parser('preflight', help='validate and print the pretest digest')
    ingest = commands.add_parser('import-capture', help='preserve an instrument export and print its capture digest')
    seal = commands.add_parser('seal-index', help='write a capture index and print its digest')
    for command in (check, ingest, seal):
        command.add_argument('plan', type=Path)
        if command is not check:
            command.add_argument('plan_sha256')
        command.add_argument('objects', type=Path)
    ingest.add_argument('run_id')
    ingest.add_argument('export', type=Path)
    ingest.add_argument('export_sha256')
    ingest.add_argument('--operator-id', required=True)
    ingest.add_argument('--span-mm', required=True, type=float)
    ingest.add_argument('--events', type=Path, help='JSON list of stop events')
    seal.add_argument('sealed_at')
    seal.add_argument('--capture', action='append', default=[], metavar='RUN_ID=SHA256')
    seal.add_argument('--export-sha256', action='append', default=[], metavar='RUN_ID=SHA256',
                      help='digest from the independent acquisition record, one per indexed capture')
    seal.add_argument('--output', type=Path, required=True)
    blank = commands.add_parser('template', help='emit an unfilled skeleton')
    blank.add_argument('kind', choices=('pretest', 'capture', 'index', 'prediction'))
    blank.add_argument('--output', type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == 'template':
            _write(json.dumps(template(args.kind), indent=2), args.output)
            return 0
        plan_bytes = args.plan.read_bytes()
        if args.command == 'audit':
            report = audit(plan_bytes, args.plan_sha256, args.index.read_bytes(),
                           args.index_sha256, args.objects)
            _publish_report(report, args.output, args.plot)
        else:
            if args.command != 'preflight':
                _matched(plan_bytes, args.plan_sha256, 'pretest')
            artifacts = _Artifacts(args.objects)
            plan = _pretest(plan_bytes, artifacts)
            if args.command == 'preflight':
                if plan['schema'] != PLAN:
                    print(f"warning: {plan['schema']} is a legacy pretest schema; its audit "
                          f'cannot yield a campaign screen (current schema is {PLAN})', file=sys.stderr)
                print(sha256(plan_bytes).hexdigest())
            elif args.command == 'import-capture':
                _import_capture(args, plan, artifacts)
            else:
                _seal_index(args, plan, artifacts)
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, ArithmeticError) as error:
        print(f'refused: {type(error).__name__}: {error}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
