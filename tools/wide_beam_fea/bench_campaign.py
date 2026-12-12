"""Offline H6 pretest, split and measurement audit. No approval or product API."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from tools.wide_beam_fea import bench_capture, bench_comparison
from tools.wide_beam_fea.bench_capture import bounds, fields, in_range, label, number, utc

PLAN = 'mirum-bench-pretest/1'
CAPTURE = 'mirum-bench-capture/1'
MANIFEST = 'mirum-bench-capture-index/1'
REPORT = 'mirum-bench-discrepancy/1'
REVIEW = 'withheld_for_independent_review'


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

    return json.loads(data.decode('utf-8'), object_pairs_hook=pairs,
                      parse_float=finite_float, parse_constant=finite_float)


def _strings(value, name):
    if not isinstance(value, list):
        raise ValueError(f'{name}: expected a list')
    unique = {label(item, name) for item in value}
    if len(unique) != len(value):
        raise ValueError(f'{name}: repeated entries')
    return unique


def _artifact_checker(objects):
    checked = set()

    def check(identity):
        path = objects / _identity(identity)
        if identity in checked:
            return
        if not path.is_file():
            raise ValueError(f'missing artifact {identity}')
        with path.open('rb') as stream:
            if not stream.read(1):
                raise ValueError(f'empty artifact {identity}')
            stream.seek(0)
            digest = sha256()
            for chunk in iter(lambda: stream.read(1 << 20), b''):
                digest.update(chunk)
            if digest.hexdigest() != identity:
                raise ValueError(f'artifact digest mismatch {identity}')
        checked.add(identity)

    return check


def _gradients(budget):
    return [budget[key] for key in ('prediction_gradient', 'observation_gradient', 'covariance')]


def _validate_budget(budget, k):
    fields(budget, 'sources prediction_gradient observation_gradient covariance', 'uncertainty budget')
    sources = budget['sources']
    if not isinstance(sources, list) or not sources:
        raise ValueError('uncertainty budget requires traceable input sources')
    for source in sources:
        fields(source, 'id unit basis', 'uncertainty source')
        for key, value in source.items():
            label(value, f'uncertainty source {key}')
    _strings([source['id'] for source in sources], 'uncertainty source ID')
    prediction, observation, covariance = _gradients(budget)
    vectors = [prediction, observation]
    if not isinstance(covariance, list) or len(covariance) != len(sources):
        raise ValueError('covariance must match source ordering')
    vectors.extend(covariance)
    for vector in vectors:
        if not isinstance(vector, list) or len(vector) != len(sources):
            raise ValueError('gradients and covariance rows must match source ordering')
        for value in vector:
            number(value, 'uncertainty coefficient')
    bench_comparison.discrepancy_interval(0, 0, *_gradients(budget), coverage_factor=k)


def _pretest(data, verify):
    plan = _json(data)
    fields(plan, 'schema protocol_id bench_case frozen_at owner_id operator_id reviewer_id '
                 'intended_use evidence developed_article_ids sensors runs fixture steps '
                 'comparison_step tolerance_mm coverage_factor coverage_statement exclusion_codes '
                 'campaign_rule', 'pretest')
    if plan['schema'] != PLAN or plan['campaign_rule'] != 'all_held_out':
        raise ValueError('unsupported pretest schema or campaign rule')
    utc(plan['frozen_at'])
    for key in ('protocol_id', 'bench_case', 'intended_use', 'coverage_statement'):
        label(plan[key], key)
    _strings([plan[key] for key in ('owner_id', 'operator_id', 'reviewer_id')], 'accountable role ID')
    number(plan['tolerance_mm'], 'discrepancy tolerance', positive=True)
    k = number(plan['coverage_factor'], 'coverage factor', positive=True)
    developed = _strings(plan['developed_article_ids'], 'development article ID')
    _strings(plan['exclusion_codes'], 'exclusion code')
    fields(plan['evidence'], 'owner_plan fixture split_history method uncertainty operator_qualification',
           'pretest evidence')
    for identity in plan['evidence'].values():
        verify(identity)
    bench_capture.validate_setup(plan, verify)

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
        verify(run['article_record'])
        if article_by_record.setdefault(run['article_record'], article) != article:
            raise ValueError('same article record assigned to distinct article IDs')
        low, _ = bounds(run['span_range_mm'], 'installed span')
        number(low, 'span lower bound', positive=True)
        if held_out:
            prediction = run['prediction']
            fields(prediction, 'record candidate slope_mm_per_N mesh_allowance_mm force_range_N '
                               'displacement_budget slope_budget', 'prediction')
            for name in ('record', 'candidate'):
                verify(prediction[name])
            number(prediction['slope_mm_per_N'], 'predicted compliance')
            number(prediction['mesh_allowance_mm'], 'empirical numerical allowance', minimum=0)
            window = bounds(prediction['force_range_N'], 'prediction force domain')
            for step in plan['steps']:
                if step['phase'] == 'load':
                    for bound in step['force_range_N']:
                        in_range(bound, window, 'loading window vs prediction domain')
            for budget in ('displacement_budget', 'slope_budget'):
                _validate_budget(prediction[budget], k)
    if split != {'calibration', 'held_out'}:
        raise ValueError('require both calibration and held-out runs')
    return plan


def _capture(data, run_id, run, plan, plan_sha, sealed, verify, result):
    capture = _json(data)
    fields(capture, 'schema run_id plan_sha256 operator_id original installed_span_mm '
                    'frames result events', 'capture')
    if (capture['schema'] != CAPTURE or capture['run_id'] != run_id
            or capture['plan_sha256'] != plan_sha or capture['operator_id'] != plan['operator_id']):
        raise ValueError('wrong capture schema, run, pretest binding or operator')
    verify(capture['original'])
    result['original_sha256'] = capture['original']
    if capture['result'] not in ('complete', 'stopped'):
        raise ValueError('unknown capture result')
    events = capture['events']
    if not isinstance(events, list):
        raise ValueError('expected event list')
    result['events'] = events
    for event in events:
        fields(event, 'code at detail', 'event')
        label(event['code'], 'event code')
        label(event['detail'], 'event detail')
        if not utc(plan['frozen_at']) < utc(event['at']) <= sealed:
            raise ValueError('event outside post-freeze, pre-seal interval')
    if capture['result'] == 'stopped':
        if not events:
            raise ValueError('stopped run requires at least one reason')
        result['status'] = 'stopped'
        result['registered_exclusion'] = all(e['code'] in plan['exclusion_codes'] for e in events)
        return
    if events:
        raise ValueError('logged event requires stopped capture')
    span = number(capture['installed_span_mm'], 'installed span')
    in_range(span, run['span_range_mm'], 'installed span')
    result['installed_span_mm'] = span
    readings = list(bench_capture.calibrated_frames(capture, plan, sealed))
    result.update(bench_capture.reduce_frames(readings, plan))
    if run['role'] == 'calibration':
        result['status'] = 'calibration_only'
    else:
        _compare(result, run['prediction'], plan)


def _compare(result, prediction, plan):
    trace = result['trace']
    frame = trace[plan['comparison_step']]
    force, observed = frame['force_N'], frame['observed_mm']
    slope = prediction['slope_mm_per_N']
    predicted = number(force * slope, 'predicted displacement')
    k = plan['coverage_factor']
    displacement = bench_comparison.compare(
        predicted, observed, *_gradients(prediction['displacement_budget']),
        coverage_factor=k, mesh_mm=prediction['mesh_allowance_mm'], tolerance_mm=plan['tolerance_mm'],
    )
    observed_slope = result['observed_slope_mm_per_N']
    error, standard, interval = bench_comparison.discrepancy_interval(
        slope, observed_slope, *_gradients(prediction['slope_budget']), coverage_factor=k,
    )
    for row in trace:
        if row['phase'] == 'load':
            row['predicted_mm'] = number(row['force_N'] * slope, 'predicted trace')
    result.update(status='compared', prediction_sha256=prediction['record'],
                  candidate_sha256=prediction['candidate'], comparison_force_N=force,
                  predicted_mm=predicted, observed_mm=observed, displacement=displacement,
                  slope=dict(predicted_mm_per_N=slope, observed_mm_per_N=observed_slope,
                             discrepancy_mm_per_N=error, standard_mm_per_N=standard,
                             interval_mm_per_N=interval))


def _manifest(data, plan, plan_sha):
    manifest = _json(data)
    fields(manifest, 'schema plan_sha256 sealed_at captures', 'capture index')
    if manifest['schema'] != MANIFEST or _identity(manifest['plan_sha256']) != plan_sha:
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
    for identity in captures.values():
        _identity(identity)
    if len(set(captures.values())) != len(captures):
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
    verify = _artifact_checker(objects)
    plan = _pretest(plan_bytes, verify)
    manifest, sealed = _manifest(manifest_bytes, plan, plan_sha)

    rows = {}
    originals = {}
    for run_id, run in plan['runs'].items():
        base = dict(role=run['role'], article_id=run['article_id'], remount_id=run['remount_id'])
        identity = manifest['captures'].get(run_id)
        if identity is None:
            rows[run_id] = dict(base, status='missing')
            continue
        verify(identity)
        base['capture_sha256'] = identity
        result = dict(base)
        try:
            _capture((objects / identity).read_bytes(), run_id, run, plan, plan_sha,
                     sealed, verify, result)
        except (ValueError, KeyError, TypeError, IndexError, AttributeError) as error:
            result = dict(base, status='invalid', reason=f'{type(error).__name__}: {error}')
        rows[run_id] = result
        if 'original_sha256' in result:
            originals.setdefault(result['original_sha256'], []).append(run_id)
    for shared in originals.values():
        if len(shared) > 1:
            for run_id in shared:
                row = rows[run_id]
                rows[run_id] = dict(role=row['role'], article_id=row['article_id'],
                                    remount_id=row['remount_id'], capture_sha256=row['capture_sha256'],
                                    original_sha256=row['original_sha256'], status='invalid',
                                    reason='original export shared by several runs')

    held = [row for row in rows.values() if row['role'] == 'held_out']
    compared = [row for row in held if row['status'] == 'compared']
    tally = Counter(row['displacement']['disposition'] for row in compared)
    summary = dict(planned=len(held), compared=len(compared), withheld=len(held) - len(compared),
                   within=tally['within'], outside=tally['outside'], inconclusive=tally['inconclusive'])
    return dict(
        schema=REPORT, plan_sha256=plan_sha, capture_index_sha256=manifest_sha,
        protocol_id=plan['protocol_id'], bench_case=plan['bench_case'],
        intended_use=plan['intended_use'], frozen_at=plan['frozen_at'],
        sealed_at=manifest['sealed_at'], campaign_rule=plan['campaign_rule'],
        coverage_factor=plan['coverage_factor'], coverage_statement=plan['coverage_statement'],
        tolerance_mm=plan['tolerance_mm'], comparison_step=plan['comparison_step'],
        evidence=dict(plan['evidence']), runs=rows, held_out=summary,
        campaign_screen=_screen(summary), decision=REVIEW,
        limitations=[
            'software screen of supplied records; not a physical validation or conformity claim',
            'numerical (mesh) allowance is reported beside, never pooled into, the interval',
            'uncertainty budgets, coverage factor and tolerance are caller-declared inputs',
            'acceptance requires independent review and engineering-owner decision',
        ],
    )


_NEEDED = None  # Template placeholder: every such value must be replaced before use.


def template(kind):
    """Unfilled structural skeletons. Every leaf is ``None`` so audit refuses them."""
    budget = dict(sources=[dict(id=_NEEDED, unit=_NEEDED, basis=_NEEDED)],
                  prediction_gradient=[_NEEDED], observation_gradient=[_NEEDED],
                  covariance=[[_NEEDED]])
    sensor = dict(device_id=_NEEDED, raw_unit=_NEEDED, unit=_NEEDED, raw_range=[_NEEDED, _NEEDED],
                  resolution=_NEEDED, scale=_NEEDED, offset=_NEEDED, certificate=_NEEDED,
                  calibrated_at=_NEEDED, valid_until=_NEEDED)
    if kind == 'pretest':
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
                                     prediction=dict(record=_NEEDED, candidate=_NEEDED,
                                                     slope_mm_per_N=_NEEDED, mesh_allowance_mm=_NEEDED,
                                                     force_range_N=[_NEEDED, _NEEDED],
                                                     displacement_budget=budget,
                                                     slope_budget=json.loads(json.dumps(budget)))),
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
    raise ValueError(f'unknown template {kind}')


def _write(text, output):
    if output is None:
        print(text)
    else:
        with Path(output).open('x', encoding='utf-8') as stream:  # never overwrite evidence
            stream.write(text + '\n')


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
    blank = commands.add_parser('template', help='emit an unfilled skeleton')
    blank.add_argument('kind', choices=('pretest', 'capture', 'index'))
    blank.add_argument('--output', type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == 'template':
            _write(json.dumps(template(args.kind), indent=2), args.output)
            return 0
        report = audit(args.plan.read_bytes(), args.plan_sha256, args.index.read_bytes(),
                       args.index_sha256, args.objects)
        _write(json.dumps(report, indent=2, sort_keys=True, allow_nan=False), args.output)
    except (OSError, ValueError) as error:
        print(f'refused: {error}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
