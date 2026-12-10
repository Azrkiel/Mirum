"""Manifest-first public plate study. Trusted operator owns the evidence directory."""
import argparse
import asyncio
from hashlib import sha256
import json
from pathlib import Path

from .cases import MAX_STEP_BYTES, case_by_id, suite_digest
from .geometry import grader_digest

CASES = ('plate-01-design', 'plate-01-repair')
FAILURES = ('unsupported', 'timeout', 'refused', 'budget_limit', 'submit_failed')


def encoded(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(',', ':')).encode('ascii')


def freeze(root, cases, repeats, mode, system, model, timeout_s):
    if (not cases or len(set(cases)) != len(cases) or set(cases) - set(CASES)
            or type(repeats) is not int or not 1 <= repeats <= 30
            or type(timeout_s) is not int or not 1 <= timeout_s <= 300
            or mode not in ('calibration', 'product') or not system.strip() or not model.strip()):
        raise ValueError('invalid study specification')
    if mode == 'product' and system not in ('mirum-generate', 'editable-plate-form'):
        raise ValueError('unknown product route')
    slots = []
    for name in cases:
        brief = case_by_id(name).brief()
        for i in range(1, repeats + 1):
            slots.append({'id': f'{name}-r{i}', 'case': name, 'repeat': i, 'brief': brief,
                          'allowed_inputs': ['brief', 'starter.step'] if brief['track'] == 'repair' else ['brief']})
    data = encoded(dict(schema='mirum-product-study/1', split='public-development', mode=mode,
                        system=system, model=model, timeout_s=timeout_s, slots=slots,
                        suite_sha256=suite_digest(), grader_sha256=grader_digest()))
    root.mkdir(parents=True, exist_ok=False)
    (root / 'manifest.json').write_bytes(data)
    return sha256(data).hexdigest()


def load(root, pin):
    data = (root / 'manifest.json').read_bytes()
    if sha256(data).hexdigest() != pin:
        raise ValueError('manifest digest mismatch')
    m = json.loads(data)
    if (m['suite_sha256'], m['grader_sha256']) != (suite_digest(), grader_digest()):
        raise ValueError('study implementation drift')
    return m


def record(root, pin, slot, status, data=None):
    from tempfile import TemporaryDirectory
    m = load(root, pin)
    if slot not in {s['id'] for s in m['slots']} or status not in ('submitted', *FAILURES):
        raise ValueError('unknown slot or outcome')
    if status == 'submitted':
        if not isinstance(data, bytes) or not 0 < len(data) <= MAX_STEP_BYTES:
            raise ValueError('candidate byte limit')
    elif data is not None:
        raise ValueError('non-submission cannot carry STEP')
    dest = root / slot
    if dest.exists():
        raise FileExistsError(slot)
    with TemporaryDirectory(dir=root, prefix='.stage-') as temp:
        stage = Path(temp) / 'slot'
        stage.mkdir()
        receipt = dict(manifest_sha256=pin, id=slot, status=status, step_sha256=None)
        if data is not None:
            (stage / 'candidate.step').write_bytes(data)
            receipt['step_sha256'] = sha256(data).hexdigest()
        (stage / 'outcome.json').write_bytes(encoded(receipt))
        stage.rename(dest)


async def report(root, pin):
    from .service import score_bytes
    m = load(root, pin)
    extra = {p.name for p in root.iterdir()} - {'manifest.json', *(s['id'] for s in m['slots'])}
    if extra:
        raise ValueError('unexpected study entries: ' + ', '.join(sorted(extra)))
    rows = []
    submitted = scored = passed = 0
    for s in m['slots']:
        directory = root / s['id']
        row = {'id': s['id'], 'status': 'missing'}
        rows.append(row)
        if not directory.exists():
            continue
        receipt = json.loads((directory / 'outcome.json').read_bytes())
        status = receipt['status']
        if (receipt['manifest_sha256'] != pin or receipt['id'] != s['id']
                or status not in ('submitted', *FAILURES)):
            raise ValueError('outcome binding mismatch')
        row['status'] = status
        step = directory / 'candidate.step'
        if status != 'submitted':
            if step.exists() or receipt['step_sha256'] is not None:
                raise ValueError('unexpected candidate')
            continue
        with step.open('rb') as f:
            data = f.read(MAX_STEP_BYTES + 1)
        if not 0 < len(data) <= MAX_STEP_BYTES or receipt['step_sha256'] != sha256(data).hexdigest():
            raise ValueError('candidate digest or size mismatch')
        grade = await score_bytes(case_by_id(s['case']), data)
        expected = dict(case_id=s['case'], case_sha256=s['brief']['case_sha256'],
                        grader_sha256=m['grader_sha256'], suite_sha256=m['suite_sha256'],
                        step_sha256=receipt['step_sha256'])
        if any(grade.get(k) != v for k,v in expected.items()):
            raise ValueError('grader binding mismatch')
        from .experiment import summarize_attempts
        summarize_attempts([{**grade, 'system': m['system'], 'repeat': s['repeat']}])
        if grade['status'] not in ('scored', 'invalid', 'unavailable'):
            raise ValueError('unexpected grade status')
        row.update(status=grade['status'], grade=grade)
        submitted += 1
        scored += grade['status'] == 'scored'
        passed += grade['passed'] is True
    return dict(manifest_sha256=pin, mode=m['mode'], system=m['system'], model=m['model'],
                planned=len(rows), submitted=submitted, scored=scored, passed=passed,
                pass_rate_planned=passed/len(rows), pass_rate_scored=passed/scored if scored else None, rows=rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest='action', required=True)
    start = actions.add_parser('freeze')
    start.add_argument('root', type=Path)
    start.add_argument('--case', action='append', choices=CASES)
    start.add_argument('--repeats', type=int, default=1)
    start.add_argument('--mode', choices=('product','calibration'), required=True)
    start.add_argument('--model', required=True)
    start.add_argument('--system', required=True)
    start.add_argument('--timeout-s', type=int, default=120)
    for name in ('run','report','control'):
        cmd = actions.add_parser(name)
        cmd.add_argument('root', type=Path)
        cmd.add_argument('pin')
        if name == 'control':
            cmd.add_argument('slot')
            cmd.add_argument('variant', choices=('reference','starter'))
    args = parser.parse_args(argv)
    if args.action == 'freeze':
        print(freeze(args.root,args.case or list(CASES),args.repeats,args.mode,args.system,args.model,args.timeout_s))
        return
    m = load(args.root, args.pin)
    if args.action == 'report':
        print(json.dumps(asyncio.run(report(args.root,args.pin)), allow_nan=False))
    elif args.action == 'control':
        if m['mode'] != 'calibration':
            raise ValueError('calibration mode required')
        from .service import fixture_bytes
        slots = {s['id']:s for s in m['slots']}
        case = case_by_id(slots[args.slot]['case'])
        data = asyncio.run(fixture_bytes(case,args.variant))
        record(args.root,args.pin,args.slot,'submitted',data)
    else:
        if m['mode'] != 'product':
            raise ValueError('product mode required')
        for slot in m['slots']:
            if (args.root/slot['id']).exists():
                raise ValueError('run requires a fresh study; no automatic retries')
        for slot in m['slots']:
            if m['system'] == 'mirum-generate':
                from .study_generate import generate
                status, data = asyncio.run(generate(slot['brief'], 8000, m['timeout_s']))
            else:
                from .study_product import author
                status, data = author(slot['brief'], 'http://127.0.0.1:8000', m['timeout_s'])
            record(args.root,args.pin,slot['id'],status,data)


if __name__ == '__main__':
    main()
