"""Build the frozen J1 intent corpus (deterministic; run once, then never edited).

    PYTHONPATH=backend python scripts/build_intent_corpus.py --seed 20261220 --out backend/tests/fixtures/intent_corpus

Each case directory holds:
  model.py           CadQuery source as the Machinist would deliver it (``result = ...``)
  prompt.txt         the request the record states
  requirements.json  the REA-shaped fields the record is built from (key_dimensions, material_class)
  record.json        the reviewed RequirementsRecord (build_record(..., reviewed=True)), frozen
  case.json          id, class and the deliberate error, in words; no expected measurement
Then MANIFEST.sha256 (sha256 and path of every case file, sorted) and CORPUS.sha256 (sha256 of
MANIFEST.sha256). The generator refuses to write into a non-empty directory.

Classes: wrong_length 15, missing_hole 15, open_shell 12, unit_slip_25_4 9, unit_slip_1000 9
(60 seeded errors) and control 20. Parts: plate with a hole pattern, block, flanged disc with a
bolt circle, L-bracket with two holes, tube.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend'))

COUNTS = dict(wrong_length=15, missing_hole=15, open_shell=12, unit_slip_25_4=9, unit_slip_1000=9, control=20)
HOLED = ('plate', 'flange', 'bracket', 'tube')
PARTS = ('plate', 'block', 'flange', 'bracket', 'tube')
DENSITY = {'aluminum': 2700.0, 'steel': 7850.0}
WORDS = {1: 'one', 2: 'two', 3: 'three', 4: 'four', 5: 'five', 6: 'six', 8: 'eight'}


def r1(x: float) -> float:
    return round(x, 1)


def sample_part(rng: random.Random, kind: str) -> dict:
    material = rng.choice(sorted(DENSITY))
    if kind == 'plate':
        L, W, T = r1(rng.uniform(60, 200)), r1(rng.uniform(30, 120)), r1(rng.uniform(3, 12))
        d = rng.choice([4.0, 5.0, 6.0, 6.5, 8.0, 10.0])
        n = rng.choice([2, 4, 6])
        return dict(kind=kind, L=L, W=W, T=T, d=d, n=n, material=material)
    if kind == 'block':
        return dict(kind=kind, L=r1(rng.uniform(20, 150)), W=r1(rng.uniform(15, 100)), H=r1(rng.uniform(10, 80)),
                    material=material)
    if kind == 'flange':
        D, T = r1(rng.uniform(60, 180)), r1(rng.uniform(5, 20))
        return dict(kind=kind, D=D, T=T, d=rng.choice([5.0, 6.0, 8.0, 9.0]), n=rng.choice([3, 4, 6, 8]),
                    bolt_circle=r1(D * rng.uniform(0.6, 0.75)), material=material)
    if kind == 'bracket':
        return dict(kind=kind, L=r1(rng.uniform(40, 120)), W=r1(rng.uniform(20, 60)), H=r1(rng.uniform(30, 90)),
                    t=r1(rng.uniform(3, 8)), d=rng.choice([4.0, 5.0, 6.0]), n=2, material=material)
    if kind == 'tube':
        OD = r1(rng.uniform(20, 80))
        return dict(kind=kind, OD=OD, ID=r1(OD * rng.uniform(0.5, 0.8)), L=r1(rng.uniform(30, 200)),
                    material=material)
    raise ValueError(kind)


def stated(p: dict) -> dict:
    """The dimensions the request states (key_dimensions as REA would extract them)."""
    k = p['kind']
    if k == 'plate':
        return dict(length_mm=p['L'], width_mm=p['W'], thickness_mm=p['T'])
    if k == 'block':
        return dict(length_mm=p['L'], width_mm=p['W'], height_mm=p['H'])
    if k == 'flange':
        return dict(outer_diameter_mm=p['D'], thickness_mm=p['T'])
    if k == 'bracket':
        return dict(length_mm=p['L'], width_mm=p['W'], height_mm=p['H'])
    return dict(outer_diameter_mm=p['OD'], length_mm=p['L'], inner_diameter_mm=p['ID'])


def bbox_mass_kg(p: dict) -> float:
    k = p['kind']
    box = {'plate': p.get('L', 0) * p.get('W', 0) * p.get('T', 0), 'block': p.get('L', 0) * p.get('W', 0) * p.get('H', 0),
           'bracket': p.get('L', 0) * p.get('W', 0) * p.get('H', 0)}.get(k)
    if k == 'flange':
        box = p['D'] ** 2 * p['T']
    if k == 'tube':
        box = p['OD'] ** 2 * p['L']
    return box * 1e-9 * DENSITY[p['material']]


def prompt_for(p: dict, mass_limit_g: float | None) -> str:
    k, mat = p['kind'], p['material']
    if k == 'plate':
        text = (f"A {p['L']:g} x {p['W']:g} x {p['T']:g} mm {mat} plate with {WORDS[p['n']]} {p['d']:g} mm "
                f"through holes near the corners")
    elif k == 'block':
        text = f"A solid {mat} block, {p['L']:g} x {p['W']:g} x {p['H']:g} mm"
    elif k == 'flange':
        text = (f"A {mat} flange disc, {p['D']:g} mm diameter and {p['T']:g} mm thick, with {WORDS[p['n']]} "
                f"{p['d']:g} mm bolt holes on a {p['bolt_circle']:g} mm bolt circle")
    elif k == 'bracket':
        text = (f"An {mat} L-bracket {p['L']:g} mm long, {p['W']:g} mm wide and {p['H']:g} mm tall, "
                f"{p['t']:g} mm material, with two {p['d']:g} mm mounting holes in the base")
    else:
        text = f"A {mat} tube, {p['OD']:g} mm outer diameter, {p['ID']:g} mm bore, {p['L']:g} mm long"
    if mass_limit_g is not None:
        text += f", under {mass_limit_g:g} g"
    return text


def source(p: dict, scale: float = 1.0, drop_hole: bool = False, open_shell: bool = False) -> str:
    """CadQuery source for part p, every length multiplied by ``scale``."""
    s = scale
    k = p['kind']
    lines = ['import cadquery as cq', '']
    if k == 'plate':
        n = p['n'] - (1 if drop_hole else 0)
        lines += [f"length, width, thickness = {p['L'] * s!r}, {p['W'] * s!r}, {p['T'] * s!r}",
                  f"hole_d = {p['d'] * s!r}",
                  "inset = min(length, width) * 0.15",
                  "pts = [(-length / 2 + inset, -width / 2 + inset), (length / 2 - inset, -width / 2 + inset),",
                  "       (length / 2 - inset, width / 2 - inset), (-length / 2 + inset, width / 2 - inset),",
                  "       (0.0, -width / 2 + inset), (0.0, width / 2 - inset)]",
                  f"order = {[0, 2, 1, 3, 4, 5][:p['n']]!r}",
                  f"pts = [pts[i] for i in order][:{n}]",
                  "body = cq.Workplane('XY').box(length, width, thickness)",
                  "result = body.faces('>Z').workplane().pushPoints(pts).hole(hole_d)" if n else "result = body"]
    elif k == 'block':
        lines += [f"result = cq.Workplane('XY').box({p['L'] * s!r}, {p['W'] * s!r}, {p['H'] * s!r})"]
    elif k == 'flange':
        n = p['n'] - (1 if drop_hole else 0)
        lines += [f"diameter, thickness = {p['D'] * s!r}, {p['T'] * s!r}",
                  f"bolt_circle, hole_d = {p['bolt_circle'] * s!r}, {p['d'] * s!r}",
                  "import math",
                  f"pts = [(bolt_circle / 2 * math.cos(2 * math.pi * i / {p['n']}), "
                  f"bolt_circle / 2 * math.sin(2 * math.pi * i / {p['n']})) for i in range({n})]",
                  "disc = cq.Workplane('XY').circle(diameter / 2).extrude(thickness)",
                  "result = disc.faces('>Z').workplane().pushPoints(pts).hole(hole_d)" if n else "result = disc"]
    elif k == 'bracket':
        n = p['n'] - (1 if drop_hole else 0)
        lines += [f"length, width, height, t = {p['L'] * s!r}, {p['W'] * s!r}, {p['H'] * s!r}, {p['t'] * s!r}",
                  f"hole_d = {p['d'] * s!r}",
                  "profile = (cq.Workplane('XZ').moveTo(0, 0).lineTo(length, 0).lineTo(length, t).lineTo(t, t)",
                  "           .lineTo(t, height).lineTo(0, height).close())",
                  "body = profile.extrude(-width)",
                  f"pts = [(length * 0.45, width / 2), (length * 0.8, width / 2)][:{n}]",
                  "result = body.faces('<Z').workplane(centerOption='ProjectedOrigin', origin=(0, 0, 0))"
                  ".pushPoints([(x, -y) for x, y in pts]).hole(hole_d)" if n else "result = body"]
    else:  # tube
        bore = 0 if drop_hole else p['ID'] * s
        lines += [f"outer, bore, length = {p['OD'] * s!r}, {bore!r}, {p['L'] * s!r}",
                  "tube = cq.Workplane('XY').circle(outer / 2)",
                  "result = (tube.circle(bore / 2) if bore else tube).extrude(length)"]
    if open_shell:
        lines += ["solid = result.val()",
                  "result = cq.Workplane('XY').add(cq.Shell.makeShell(solid.Faces()[1:]))"]
    return '\n'.join(lines) + '\n'


def wrong_length(rng: random.Random, p: dict) -> tuple[dict, str]:
    """Change one stated envelope dimension by a seeded amount well outside the tolerance and away
    from every other stated value."""
    fields = {'plate': ('L', 'W', 'T'), 'block': ('L', 'W', 'H'), 'flange': ('D', 'T'),
              'bracket': ('L', 'W', 'H'), 'tube': ('OD', 'L')}[p['kind']]
    values = [p[f] for f in fields]
    for _ in range(1000):
        field = rng.choice(fields)
        factor = rng.choice([-1, 1]) * rng.uniform(0.03, 0.25)
        new = r1(p[field] * (1 + factor))
        tol = max(0.01, 1e-3 * p[field])
        if abs(new - p[field]) > 10 * tol and all(abs(new - v) > 10 * max(0.01, 1e-3 * v) for v in values) \
                and new > 0 and not (p['kind'] == 'tube' and field == 'OD' and new <= p['ID'] + 2) \
                and not (p['kind'] == 'bracket' and field in ('L', 'H') and new <= p['t'] * 3) \
                and not (p['kind'] == 'flange' and field == 'D' and new <= p['bolt_circle'] + 2 * p['d']) \
                and not (p['kind'] == 'plate' and field in ('L', 'W') and new * 0.15 <= p['d']):
            q = dict(p, **{field: new})
            return q, f"{field} built as {new:g} mm instead of the stated {p[field]:g} mm"
    raise RuntimeError('no admissible wrong length')


def build(seed: int, out: Path) -> str:
    from schemas import DesignRequirements
    from verification.requirements_record import build_record
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f'{out} is not empty: a frozen corpus is never rewritten')
    rng = random.Random(seed)
    cases = []
    for cls, count in COUNTS.items():
        for i in range(count):
            kinds = HOLED if cls == 'missing_hole' else PARTS
            kind = kinds[i % len(kinds)]
            p = sample_part(rng, kind)
            mass_g = r1(bbox_mass_kg(p) * 1000 * 1.05) if rng.random() < 0.4 else None
            model_p, scale, drop, shell, error = p, 1.0, False, False, 'none (control)'
            if cls == 'wrong_length':
                model_p, error = wrong_length(rng, p)
            elif cls == 'missing_hole':
                drop, error = True, 'one stated hole is missing from the model'
            elif cls == 'open_shell':
                shell, error = True, 'one face removed: the model is an open shell, not a solid'
            elif cls == 'unit_slip_25_4':
                scale = rng.choice([25.4, 1 / 25.4])
                error = f'every length multiplied by {scale:.6g} (inch and millimetre mixed up)'
            elif cls == 'unit_slip_1000':
                scale = rng.choice([1000.0, 1e-3])
                error = f'every length multiplied by {scale:g} (metre and millimetre mixed up)'
            case_id = f'{cls}_{i + 1:02d}_{kind}'
            prompt = prompt_for(p, mass_g)
            requirements = DesignRequirements(primary_function=f'{kind} from the J1 corpus',
                                              key_dimensions=stated(p), material_class=p['material'])
            record = build_record(requirements, prompt, reviewed=True)
            files = {
                'model.py': source(model_p, scale, drop, shell),
                'prompt.txt': prompt + '\n',
                'requirements.json': json.dumps(dict(key_dimensions=stated(p), material_class=p['material']),
                                                sort_keys=True, indent=2) + '\n',
                'record.json': json.dumps(record.model_dump(mode='json'), sort_keys=True, indent=2) + '\n',
                'case.json': json.dumps(dict(id=case_id, cls=cls, part=kind, error=error), sort_keys=True,
                                        indent=2) + '\n',
            }
            directory = out / 'cases' / case_id
            directory.mkdir(parents=True)
            for name, text in files.items():
                (directory / name).write_text(text, encoding='utf-8')
            cases.append(case_id)
    lines = []
    for path in sorted((out / 'cases').rglob('*')):
        if path.is_file():
            lines.append(f'{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.relative_to(out).as_posix()}')
    manifest = ('\n'.join(lines) + '\n').encode()
    (out / 'MANIFEST.sha256').write_bytes(manifest)
    digest = hashlib.sha256(manifest).hexdigest()
    (out / 'CORPUS.sha256').write_text(digest + '\n', encoding='utf-8')
    (out / 'README.md').write_text(
        '# J1 intent corpus (frozen)\n\nGenerated once by `scripts/build_intent_corpus.py --seed '
        f'{seed}`. {len(cases)} cases: ' + ', '.join(f'{k} {v}' for k, v in COUNTS.items()) +
        '.\n\nNever edit a file here. `backend/tests/test_intent_corpus_frozen.py` pins `CORPUS.sha256` '
        '(the SHA-256 of `MANIFEST.sha256`) and every file hash. A changed corpus is a new corpus with a new '
        'name, reported to the owner.\n', encoding='utf-8')
    return digest


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--seed', type=int, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    print(build(args.seed, args.out))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
