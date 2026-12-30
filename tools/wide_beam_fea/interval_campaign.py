"""Freeze and audit an offline wide-beam interval campaign from retained evidence."""

import argparse
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
from itertools import product
import json
from math import dist, fsum, isfinite, prod, sqrt
from pathlib import Path
import re
import sys


ROOT = Path(__file__).resolve().parents[2]
PLAN = "mirum-wide-beam-interval-plan/2"
FREEZE = "mirum-wide-beam-interval-freeze/1"
INDEX = "mirum-wide-beam-interval-evidence/2"
ATTEMPT = "mirum-wide-beam-interval-attempt/1"
REPORT = "mirum-wide-beam-interval-report/2"
CASE = "mirum-cad-wide-beam-v1"
CASE_ID = "wide-cantilever-50n"
# Canonical wide-beam-v1.json with receipt_schema /2; never accept the /1 case here.
CASE_SHA = "cf3a0dcf5f15e32f9b1e155c68ba41f8e1f76b2f8680e90582e7b1e399ea1806"
NATIVE = "mirum-cad-wide-beam-score/2"
NATIVE_SOLVER = "mirum-wide-beam-fea-solver/2-signed-affine-mapping-nonuniform-readout"
SCOUTED = 6.56162
CONTROL_STEPS = {
    6: "b2966983dcdab9cffd174480765133b32fa0970fb03b7614e28ad5d8901fc333",
    SCOUTED: "992f3e3bd8d6f57db31f8d4fd7c3d96a719d46b709658f25ba2c3d3db6183351",
    8: "bd000c3a7bb6997373b1bb8205f24ee437fe693975cc27e85b6bfeb428c42faa",
}
KNOWN_DEPTHS = (6, 6.25, SCOUTED, 6.6, 7.25, 8)
LIMIT_MM = 0.5
# Independent lower bounds on the continuum observable by thickness (mm). Ritz energy minimizers under
# traction loading underestimate compliance (2U = 50 * mean tip displacement), so the continuum value lies
# above them. ritz_certificate.py independently checks the registered floor at degree (30,12,12).
REGISTERED_LOWER_BOUNDS_MM = {SCOUTED: 0.500226}
# Held-out sampling heuristic (not a truth claim): slender-beam cubic scaling anchored at the scouted
# transition. Each side of SCOUTED needs a held-out case whose predicted |delta - limit| is within
# NEAR_THRESHOLD_FACTOR * (allowance + half-width), where either interval can straddle the limit.
NEAR_THRESHOLD_FACTOR = 2
# Each transition band edge must have predicted |delta - limit| no larger than this (5 % of the limit).
MAX_BAND_RESPONSE_MM = 0.025
GEOMETRY_TOL = 1e-6
APPLIED_TOL = 1e-8
REACTION_TOL = 2e-5
PRIMARY_GRIDS = [[5, 1, 1], [10, 2, 2], [20, 4, 4], [40, 8, 8]]
REFERENCE_GRIDS = [[10, 3, 1], [20, 6, 2], [40, 12, 4]]
VERDICTS = ("pass", "fail", "inconclusive")
# Registered v1 native runtime gates; reference limits may not exceed them.
V1_LIMITS = dict(wall_seconds=900, cpu_seconds=900, peak_process_rss_kib=6291456)
# Largest estimate either side may report (candidate schema and 0.02 * span reconstruction bound).
MAX_ESTIMATE_MM = 2
CONVERGENCE_NOISE_MM = 1e-7
TENSILE_PATCH_TOL = 1e-5
USAGE = "wall_seconds cpu_seconds peak_process_rss_kib"
AUDIT_TOLERANCES = "displacement_mm force_normalized moment_normalized residual_difference"


def _check(condition, message):
    if not condition:
        raise ValueError(message)


def _fields(record, names, label):
    _check(isinstance(record, dict) and record.keys() == set(names.split()), f"{label}: wrong fields")


def _number(value, label, *, low=0, high=None, positive=False):
    _check(type(value) in (float, int) and -sys.float_info.max <= value <= sys.float_info.max,
           f"{label}: expected a finite number")
    _check(value >= low and (not positive or value > 0) and (high is None or value <= high),
           f"{label}: outside allowed range")
    return value


def _token(value, label):
    _check(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/+-]{0,127}", value),
           f"{label}: invalid identifier")
    return value


def _identity(value):
    _check(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value), "expected lowercase SHA-256")
    return value


def _timestamp(value):
    _check(isinstance(value, str) and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", value),
           "expected UTC timestamp YYYY-MM-DDTHH:MM:SSZ")
    return datetime.fromisoformat(value[:-1] + "+00:00")


def _sha(data):
    return sha256(data).hexdigest()


def _encode(record):
    return json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _json(data):
    def pairs(entries):
        result = dict(entries)
        _check(len(result) == len(entries), "duplicate JSON key")
        return result

    def finite(value):
        number = float(value)
        _check(isfinite(number), "JSON number must be finite")
        return number

    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=pairs, parse_float=finite, parse_constant=finite)
    except RecursionError:
        raise ValueError("JSON nesting too deep") from None


def _object(objects, identity, limit=64 << 20):
    path = objects / _identity(identity)
    _check(path.is_file(), f"missing artifact {identity}")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    _check(0 < len(data) <= limit and _sha(data) == identity, f"size or digest mismatch for artifact {identity}")
    return data


def _usage(record, *, limits=False):
    _fields(record, USAGE, "resource limits" if limits else "runtime measurements")
    for key, value in record.items():
        _number(value, key, positive=limits or key == "peak_process_rss_kib")
    _check(type(record["peak_process_rss_kib"]) is int, "peak RSS must be integer KiB")
    return record


def _reference_binding(binding):
    _fields(binding, "contract case_id case_sha256 solver_version sources_sha256 settings runtime",
            "native reference binding")
    _check((binding["contract"], binding["case_id"], binding["case_sha256"], binding["solver_version"])
           == (CASE, CASE_ID, CASE_SHA, NATIVE_SOLVER), "unexpected native reference identity")
    sources = binding["sources_sha256"]
    _check(isinstance(sources, dict) and {
        "tools/wide_beam_fea/reference.py", "tools/wide_beam_fea/replay.py",
        "backend/cad_evaluations/wide_beam.py", "backend/cad_evaluations/wide-beam-v1.json",
        "docs/cad-evaluations/wide-beam-cli-protocol.md",
    } <= sources.keys(), "incomplete native reference source fingerprints")
    # Complete 13-file signed-affine /2 manifest, independently pinned from
    # the registered native reference. A new reference needs a new lock.
    _check(_sha(_encode(sources)) == 'd47dfb209bbf90938ad96acd7b48c0cccc3332f6e5c4917fed1086b846943739',
           'unexpected reference source manifest')
    settings, runtime = binding["settings"], binding["runtime"]
    # Pin the entire canonical settings object (including load, constraints and grids)
    # shared by the archived borderline control and the five 658b2d0 native receipts.
    _check(_sha(_encode(settings)) == "eb9ae3568a067d569292457cf0860b66287c3a736532825b2d892c9237412ad6"
           and isinstance(runtime, dict) and runtime.get("platform") == "linux/amd64",
           "unexpected reference settings or runtime")
    return binding


def _predicted_mm(depth):
    """Planning prediction only: delta proportional to depth**-3 through LIMIT_MM at SCOUTED."""
    return LIMIT_MM * (SCOUTED / depth) ** 3


def _plan(data, objects):
    plan = _json(data)
    _fields(plan, "schema frozen_at owner reviewer development_thicknesses_mm transition_band_mm "
                  "held_out_min_separation_mm candidate reference split_history_sha256 cases", "plan")
    _check(plan["schema"] == PLAN, "unsupported plan schema")
    _timestamp(plan["frozen_at"])
    _check(_token(plan["owner"], "owner").casefold() != _token(plan["reviewer"], "reviewer").casefold(),
           "independent reviewer must differ from owner")
    _object(objects, plan["split_history_sha256"])
    candidate, reference = plan["candidate"], plan["reference"]
    _fields(candidate, "version implementation_sha256 runtime_sha256 limits allowance_mm basis_sha256", "candidate")
    _fields(reference, "binding_sha256 limits half_width_mm basis_sha256 audit_tolerances", "reference")
    version = _token(candidate["version"], "candidate version")
    _check(version.casefold() not in {CASE, NATIVE, NATIVE_SOLVER, "v1"}, "candidate requires a new method version")
    for key in ("implementation_sha256", "runtime_sha256", "basis_sha256"):
        _object(objects, candidate[key])
    _object(objects, reference["basis_sha256"])
    _reference_binding(_json(_object(objects, reference["binding_sha256"])))
    _number(candidate["allowance_mm"], "candidate allowance", positive=True)
    _number(reference["half_width_mm"], "reference half-width", positive=True)
    # Reject widths lost to rounding anywhere up to the top of the admissible estimate range before any
    # dispatch, so interval construction cannot fail on an otherwise valid attempt.
    for center in (LIMIT_MM, MAX_ESTIMATE_MM):
        _interval(center, candidate["allowance_mm"])
        _interval(center, reference["half_width_mm"])
    for method in (candidate, reference):
        _usage(method["limits"], limits=True)
    _check(all(reference["limits"][key] <= limit for key, limit in V1_LIMITS.items()),
           "reference limits exceed the registered v1 runtime gates")
    tolerances = reference["audit_tolerances"]
    _fields(tolerances, AUDIT_TOLERANCES, "audit tolerances")
    for key, value in tolerances.items():
        _number(value, key, positive=True, high=None if key == "displacement_mm" else REACTION_TOL)

    band = plan["transition_band_mm"]
    _check(isinstance(band, list) and len(band) == 2, "expected two transition band bounds")
    lower, upper = (_number(value, "transition band depth", low=6, high=8) for value in band)
    _check(6 < lower < SCOUTED < upper < 8, "transition band must bracket the scouted control inside the domain")
    _check(all(abs(_predicted_mm(edge) - LIMIT_MM) <= MAX_BAND_RESPONSE_MM for edge in (lower, upper)),
           "transition band edges exceed the registered predicted response width")
    history = plan["development_thicknesses_mm"]
    _check(isinstance(history, list), "development history must be a list")
    for value in history:
        _number(value, "development thickness", low=6, high=8)
    ordered_history = sorted(history)
    _check(all(b - a > GEOMETRY_TOL for a, b in zip(ordered_history, ordered_history[1:])),
           "duplicate development thickness")
    # Owner-registered physical novelty distance; its justification belongs in the reference basis.
    separation = _number(plan["held_out_min_separation_mm"], "held-out minimum separation", positive=True, high=2)
    _check(separation > GEOMETRY_TOL, "held-out minimum separation must exceed the geometric tolerance")

    cases = plan["cases"]
    _check(isinstance(cases, list), "cases must be a list")
    ids, steps, depths, held, controls, others = set(), set(), [], [], set(), []
    for case in cases:
        _fields(case, "id role thickness_mm step_sha256", "case")
        name = _token(case["id"], "case ID").casefold()
        role = case["role"]
        _check(role in ("held_out", "regression", "development"), "unknown case role")
        depth = _number(case["thickness_mm"], "case thickness", low=6, high=8)
        step = _identity(case["step_sha256"])
        _check(name not in ids and step not in steps, f"{name}: duplicate case ID or STEP")
        _object(objects, step, limit=8 << 20)
        ids.add(name)
        steps.add(step)
        depths.append(depth)
        if depth in CONTROL_STEPS:
            _check(role == "regression" and step == CONTROL_STEPS[depth], f"{name}: wrong registered control")
            controls.add(depth)
        if role == "held_out":
            held.append((name, depth))
        else:
            others.append(depth)
        if role == "development":
            _check(depth in history, f"{name}: development thickness missing from history")
    for name, depth in held:
        _check(all(abs(depth - prior) >= separation for prior in (*KNOWN_DEPTHS, *history, *others)),
               f"{name}: held-out thickness is within the registered minimum separation of a published, "
               "development or non-held-out thickness")
    held = [depth for _, depth in held]
    depths.sort()
    _check(all(b - a > GEOMETRY_TOL for a, b in zip(depths, depths[1:])), "duplicate case thickness")
    _check(controls == CONTROL_STEPS.keys(), "both endpoints and the scouted STEP must be regression controls")
    _check(any(lower <= d < SCOUTED for d in held) and any(SCOUTED < d <= upper for d in held)
           and any(d < lower or d > upper for d in held), "held-out split must sample both band sides and interior")
    # The separation limits tuning leakage; it must not push every held-out case out of the zone where
    # intervals straddle the limit. Require a predicted near-threshold case on each side of SCOUTED.
    zone = NEAR_THRESHOLD_FACTOR * (candidate["allowance_mm"] + reference["half_width_mm"])
    near = [d for d in held if abs(_predicted_mm(d) - LIMIT_MM) <= zone]
    _check(any(d < SCOUTED for d in near) and any(d > SCOUTED for d in near),
           "held-out split must include a predicted near-threshold case on each side of the scouted control")
    return plan


def _seal(plan_bytes):
    # Normalize CRLF so an autocrlf checkout reproduces the same lock as an LF checkout.
    source = Path(__file__).read_bytes().replace(b"\r\n", b"\n")
    return _encode(dict(schema=FREEZE, plan_sha256=_sha(plan_bytes), campaign_source_sha256=_sha(source))) + b"\n"


def freeze(plan_bytes, objects):
    """Validate before returning an exact-byte lock suitable for external publication."""
    _plan(plan_bytes, objects)
    return _seal(plan_bytes)


# CalculiX C3D20 order. Each face lists four corners followed by their four edge midsides.
_FACES = ((0, 1, 2, 3, 8, 9, 10, 11), (4, 5, 6, 7, 12, 13, 14, 15),
          (0, 1, 5, 4, 8, 17, 12, 16), (1, 2, 6, 5, 9, 18, 13, 17),
          (2, 3, 7, 6, 10, 19, 14, 18), (3, 0, 4, 7, 11, 16, 15, 19))
_EDGES = ((0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4),
          (0, 4), (1, 5), (2, 6), (3, 7))


def _real(text):
    number = float(text.upper().replace("D", "E"))
    _check(isfinite(number), "nonfinite solver number")
    return number


def _node_id(text):
    _check(re.fullmatch(r"[0-9]+", text) and int(text) > 0, "invalid mesh or output ID")
    return int(text)


def _cards(data):
    cards = []
    for raw in data.decode("ascii").splitlines():
        line = raw.strip()
        if line and not line.startswith("**"):
            if line.startswith("*"):
                name, *options = (item.strip() for item in line[1:].split(","))
                config = {}
                for option in options:
                    key, separator, value = option.partition("=")
                    key = key.strip().upper()
                    _check(key and key not in config, "ambiguous CalculiX keyword option")
                    config[key] = value.strip() if separator else None
                cards.append((name.upper(), config, []))
            else:
                _check(cards, "CalculiX data before a keyword")
                cards[-1][2].append(line)
    return cards


def _csv(line):
    return [field.strip() for field in line.split(",")]


def _ids(rows):
    return [_node_id(field) for row in rows for field in _csv(row.rstrip(","))]


def _mesh(data):
    nodes, elements, solid = {}, {}, None
    for name, options, rows in _cards(data):
        upper = {key: value.upper() if value is not None else None for key, value in options.items()}
        if name == "HEADING":
            _check(not options, "invalid mesh heading")
        elif name == "NODE":
            _check(not options and not nodes and rows, "unexpected or repeated mesh node card")
            for row in rows:
                node, *coords = _csv(row)
                node = _node_id(node)
                _check(node not in nodes and len(coords) == 3, "duplicate or malformed mesh node")
                nodes[node] = tuple(map(_real, coords))
        elif name == "ELEMENT":
            _check(upper.get("TYPE") == "C3D20" and upper.keys() <= {"TYPE", "ELSET"},
                   "only C3D20 mesh elements are supported")
            fields = []
            for row in rows:
                continuation = row.endswith(",")
                fields.extend(_csv(row[:-1] if continuation else row))
                if not continuation:
                    _check(len(fields) == 21, "invalid C3D20 element or continuation")
                    element, *cell = map(_node_id, fields)
                    _check(element not in elements and len(set(cell)) == 20, "duplicate element or cell node")
                    elements[element] = cell
                    fields = []
            _check(not fields, "unterminated element continuation")
        elif name == "ELSET":
            _check(upper.keys() == {"ELSET"} and upper["ELSET"], "unsupported mesh element set")
            contents = _ids(rows)
            if upper["ELSET"] == "SOLID":
                _check(solid is None, "multiple SOLID element sets")
                solid = contents
        else:
            raise ValueError(f"unsupported reference mesh card {name}")
    _check(elements and solid is not None and sorted(solid) == sorted(elements), "incomplete SOLID mesh")
    _check({node for cell in elements.values() for node in cell} == nodes.keys(), "unbound mesh nodes")
    return nodes, elements.values()


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _cross(a, b):
    return (a[1]*b[2] - a[2]*b[1], a[2]*b[0] - a[0]*b[2], a[0]*b[1] - a[1]*b[0])


def _sum_vectors(vectors):
    return [fsum(values) for values in zip(*vectors)]


def _planes(values):
    indices, starts = {}, []
    for value in sorted(set(values)):
        if not starts or value - starts[-1] > GEOMETRY_TOL:
            starts.append(value)
        indices[value] = len(starts) - 1
    return indices, len(starts) - 1


def _exterior(nodes, cells):
    corners = {node for cell in cells for node in cell[:8]}
    axes = [_planes(nodes[node][axis] for node in corners) for axis in range(3)]
    grid = [count for _, count in axes]
    locations = {node: tuple(indices[coord] for (indices, _), coord in zip(axes, nodes[node]))
                 for node in corners}
    occupied, faces = set(), {}
    edges = {}
    for cell in cells:
        lattice = [locations[node] for node in cell[:8]]
        low = tuple(map(min, zip(*lattice)))
        high = tuple(map(max, zip(*lattice)))
        _check(low not in occupied and all(b == a + 1 for a, b in zip(low, high))
               and len(set(lattice)) == 8, "overlapping or nonrectilinear reference cells")
        occupied.add(low)
        origin = nodes[cell[0]]
        orientation = _cross(_sub(nodes[cell[1]], origin), _sub(nodes[cell[3]], origin))
        _check(fsum(a*b for a, b in zip(orientation, _sub(nodes[cell[4]], origin))) > 0,
               "inverted reference cell")
        for mid, (i, j) in zip(cell[8:], _EDGES):
            a, b = cell[i], cell[j]
            edge = tuple(sorted((a, b)))
            _check(sum(abs(x - y) for x, y in zip(lattice[i], lattice[j])) == 1
                   and edges.setdefault(edge, mid) == mid
                   and dist(nodes[mid], [(x + y)/2 for x, y in zip(nodes[a], nodes[b])]) <= GEOMETRY_TOL,
                   "nonconforming or nonaffine quadratic edge")
        for face_indices in _FACES:
            face = tuple(cell[i] for i in face_indices)
            key = tuple(sorted(locations[node] for node in face[:4]))
            faces.setdefault(key, []).append(face)
    _check(len(occupied) == prod(grid), "incomplete rectangular mesh")
    exterior = []
    for key, owners in faces.items():
        outer = any(all(point[axis] == end for point in key)
                    for axis, count in enumerate(grid) for end in (0, count))
        if outer:
            _check(len(owners) == 1, "repeated exterior face")
            exterior.append(owners[0])
        else:
            _check(len(owners) == 2 and set(owners[0]) == set(owners[1]), "nonconforming interior face")
    return exterior, grid


def _face_basis(s, t):
    corners = [(1 + a*s)*(1 + b*t)*(a*s + b*t - 1)/4
               for a, b in [(-1, -1), (1, -1), (1, 1), (-1, 1)]]
    return corners + [(1-s*s)*(1-t)/2, (1+s)*(1-t*t)/2,
                      (1-s*s)*(1+t)/2, (1-s)*(1-t*t)/2]


def _surface(nodes, exterior, x):
    facets = [face for face in exterior if all(abs(nodes[node][0] - x) <= GEOMETRY_TOL for node in face)]
    weights = defaultdict(list)
    areas, moments = [], []
    gauss = tuple(_face_basis(s, t) for s, t in product((-1/sqrt(3), 1/sqrt(3)), repeat=2))
    for face in facets:
        corners = [nodes[node] for node in face[:4]]
        area = dist(_cross(_sub(corners[1], corners[0]), _sub(corners[3], corners[0])), (0, 0, 0))
        areas.append(area)
        moments.append([area * fsum(coords)/4 for coords in zip(*corners)])
        for node, *sampled_basis in zip(face, *gauss):
            weights[node].append(area/4 * fsum(sampled_basis))
    area = fsum(areas)
    _check(area > 0 and weights.keys() == {node for node, p in nodes.items() if abs(p[0]-x) <= GEOMETRY_TOL},
           "incomplete geometric end face")
    return {node: fsum(values) for node, values in weights.items()}, area, [
        moment / area for moment in _sum_vectors(moments)], len(facets)


def _deck(data, mesh_name, root, tip, *, tensile=False):
    cards = _cards(data)
    expected = [
        ("INCLUDE", {"INPUT": mesh_name}), ("NSET", {"NSET": "CLAMP"}), ("NSET", {"NSET": "TIP"}),
        ("MATERIAL", {"NAME": "SYNTHETIC"}), ("ELASTIC", {}),
        ("SOLID SECTION", {"ELSET": "SOLID", "MATERIAL": "SYNTHETIC"}),
        ("BOUNDARY", {}), ("STEP", {"NLGEOM": "NO"}), ("STATIC", {"SOLVER": "SPOOLES"}),
        ("CLOAD", {}), ("NODE PRINT", {"NSET": "CLAMP"}), ("NODE PRINT", {"NSET": "TIP"}), ("END STEP", {}),
    ]
    _check([(name, opts) for name, opts, _ in cards] == expected, "unexpected reference deck cards or mesh include")
    rows = [entry[2] for entry in cards]
    for i in (0, 3, 5, 7, 8, 12):
        _check(not rows[i], "unexpected data in deck keyword")
    for i, nodes in ((1, root), (2, tip)):
        region = _ids(rows[i])
        _check(sorted(region) == sorted(nodes), "deck region differs from geometric exterior face")
    _check(len(rows[4]) == 1 and list(map(_real, _csv(rows[4][0]))) == [70000, 0.0 if tensile else 0.3]
           and len(rows[6]) == 1 and _csv(rows[6][0]) == ["CLAMP", "1", "3", "0"]
           and list(map(_csv, rows[10])) == [["U", "RF"]] and rows[11] == ["U"],
           "incorrect material, clamp displacement, or output request")
    loads = {}
    for row in rows[9]:
        values = _csv(row)
        _check(len(values) == 3, "invalid reference CLOAD row")
        node = _node_id(values[0])
        _check(node in tip and node not in loads and values[1] == ("1" if tensile else "3"), "unexpected reference CLOAD node or DOF")
        loads[node] = _real(values[2])
    return loads


def _nodal_output(data):
    blocks, current = {}, None
    for raw in data.decode("ascii").splitlines():
        line = raw.strip()
        if not line:
            continue
        heading = re.fullmatch(r"(displacements|forces)\s+\([^)]+\)\s+for set (CLAMP|TIP)\s+and time\s+(\S+)", line)
        if heading:
            field, side, time = heading.groups()
            key = field, side
            _check(_real(time) == 1 and key not in blocks, "unexpected reference increment or repeated output block")
            current = blocks[key] = {}
        else:
            columns = line.split()
            _check(current is not None and len(columns) == 4, "malformed CalculiX output row")
            node = _node_id(columns[0])
            _check(node not in current, "duplicate CalculiX output node")
            current[node] = tuple(map(_real, columns[1:]))
    keys = [("displacements", "CLAMP"), ("forces", "CLAMP"), ("displacements", "TIP")]
    _check(blocks.keys() == set(keys), "missing or unexpected CalculiX output blocks")
    return tuple(blocks[key] for key in keys)


def check_rf17(data):
    """Supplementary RF17 diagnostic. Never reinterpret legacy campaign results.

    Bound the decimal printing error only, not the underlying solution error.
    The registered force and moment checks remain independently mandatory.
    """
    from decimal import Decimal
    from math import nextafter, inf

    reactions = _nodal_output(data)[1]
    bounds = [Decimal(0)] * 3
    reading = False
    seen = set()
    for line in data.decode('ascii').splitlines():
        tokens = line.split()
        if not tokens:
            continue
        if tokens[0] in ('forces', 'displacements'):
            reading = tokens[0] == 'forces'
        elif reading:
            seen.add(int(tokens[0]))
            for axis, text in enumerate(tokens[1:]):
                _check(re.fullmatch(r'-?(?:[1-9]\.\d{16}E[+-]\d{3}|0\.0{16}E\+000)', text),
                       'RF17 reaction precision required')
                value = Decimal(text)
                _check(not value or -307 <= value.adjusted() <= 12, 'RF17 reaction range')
                bounds[axis] += Decimal(5).scaleb(value.as_tuple().exponent - 1)
    _check(seen and seen == reactions.keys(), 'RF17 missing clamp forces')
    upper = [nextafter(float(x), inf) for x in bounds]
    normalized = nextafter(dist(upper, (0, 0, 0)) / 50, inf)
    _check(normalized <= 1e-9, 'RF17 printing budget exceeded')
    return dict(nodes=len(seen), component_bounds_n=upper, normalized_bound=normalized)


def _equilibrium(nodes, loads, reactions, root_center, tip_center, span):
    applied = {node: (0, 0, load) for node, load in loads.items()}

    def moment(vectors, origin):
        return _sum_vectors(_cross(_sub(nodes[node], origin), force) for node, force in vectors.items())

    force = _sum_vectors(applied.values())
    tip_couple = moment(applied, tip_center)
    root_applied = moment(applied, root_center)
    reaction = _sum_vectors(reactions.values())
    root_reaction = moment(reactions, root_center)
    scale = 50 * span
    return dict(applied_force_n=force, applied_tip_couple_n_mm=tip_couple, applied_clamp_moment_n_mm=root_applied,
                clamp_force_n=reaction, clamp_moment_n_mm=root_reaction,
                relative_applied_force_error=dist(force, (0, 0, 50))/50,
                relative_applied_couple_error=dist(tip_couple, (0, 0, 0))/scale,
                relative_force_residual=dist(force, [-value for value in reaction])/50,
                relative_moment_residual=dist(root_applied, [-value for value in root_reaction])/scale)


def checked_bounds(nodes, depth_mm, bounds=None):
    low, high = [list(map(reducer, zip(*nodes.values()))) for reducer in (min, max)]
    dims = _sub(high, low)
    _check(all(abs(v) <= GEOMETRY_TOL for v in low) and
           all(n-GEOMETRY_TOL <= v <= n+GEOMETRY_TOL for v,n in zip(dims,(100,20,depth_mm))),
           'reference mesh bounds disagree with planned prism')
    if bounds is not None:
        _check(len(bounds)==6 and all(abs(x-y)<=1e-10 for x,y in zip(low+high,bounds)),
               'mesh bounds disagree with receipt CAD bounds')
    return low, high


def reconstruct(deck, mesh, output, *, mesh_name, depth_mm, root_centroid_mm=None, bounds=None):
    """Independently recover the published observable and equilibrium from final raw bytes."""
    nodes, cells = _mesh(mesh)
    low, high = checked_bounds(nodes, depth_mm, bounds)
    span, width, depth = _sub(high, low)
    exterior, grid = _exterior(nodes, cells)
    root, root_area, root_center, root_facets = _surface(nodes, exterior, low[0])
    tip, area, tip_center, n_facets = _surface(nodes, exterior, high[0])
    expected_area = width * depth
    _check(all(abs(value - expected_area) <= APPLIED_TOL * expected_area for value in (root_area, area)),
           "end face area disagrees with mesh bounds")
    if root_centroid_mm is not None:
        _check(dist(root_centroid_mm, root_center) <= GEOMETRY_TOL, "declared root centroid disagrees with mesh")
    loads = _deck(deck, mesh_name, root, tip)
    _check(loads and all(abs(loads.get(node, 0) - 50*weight/area) <= APPLIED_TOL*50
                         for node, weight in tip.items()), "deck loads differ from uniform traction")
    clamp_u, reactions, tip_u = _nodal_output(output)
    _check(root.keys() == clamp_u.keys() == reactions.keys() and tip.keys() == tip_u.keys(),
           "nodal output does not cover the geometric ends")
    _check(all(value == (0, 0, 0) for value in clamp_u.values()), "nonzero clamp displacement")
    displacement = fsum(weight * tip_u[node][2] for node, weight in tip.items()) / area
    _number(displacement, "reference displacement", positive=True, high=0.02 * span)
    equilibrium = _equilibrium(nodes, loads, reactions, root_centroid_mm or root_center, tip_center, span)
    return dict(mean_tip_displacement_mm=displacement, equilibrium=equilibrium, grid_xyz=grid,
                root_centroid_mm=root_center, tip_centroid_mm=tip_center,
                root_area_mm2=root_area, root_facets=root_facets, tip_area_mm2=area, tip_facets=n_facets,
                root_nodes=len(root), tip_nodes=len(tip), node_count=len(nodes), bounds_mm=low + high)


def _side(interval):
    low, high = interval
    if high < LIMIT_MM:
        return "pass"
    if low > LIMIT_MM:
        return "fail"
    return "inconclusive"


def compare_intervals(candidate, reference):
    for interval in (candidate, reference):
        _check(len(interval) == 2 and all(type(v) in (int, float) and isfinite(v) for v in interval)
               and interval[0] <= interval[1], "invalid displacement interval")
    decision, truth = _side(candidate), _side(reference)
    if truth == "inconclusive":
        comparison = "reference_unresolved"
    elif decision == "inconclusive":
        comparison = "candidate_inconclusive"
    else:
        comparison = "agreement" if decision == truth else "definite_disagreement"
    if candidate[0] <= reference[0] <= reference[1] <= candidate[1]:
        coverage = "reference_within_candidate"
    elif candidate[1] < reference[0] or reference[1] < candidate[0]:
        coverage = "miss"
    elif reference[0] <= candidate[0] <= candidate[1] <= reference[1]:
        coverage = "candidate_within_reference"
    else:
        coverage = "partial_overlap"
    return dict(candidate_decision=decision, reference_decision=truth, interval_coverage=coverage,
                comparison=comparison)


def _vector(values, size, label):
    _check(isinstance(values, list) and len(values) == size, f"{label}: malformed vector")
    return [_number(value, label, low=-sys.float_info.max) for value in values]


def _interval(center, half_width):
    low, high = center - half_width, center + half_width
    _check(isfinite(low) and isfinite(high) and low < center < high, "interval is not representable at this estimate")
    return [low, high]


def _artifact_entry(receipt, key):
    info = receipt.get(key)
    _fields(info, "path sha256", key)
    path = info["path"]
    _check(isinstance(path, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", path),
           f"{key}: invalid native artifact filename")
    return info


def _checked_native(data, case, expected_binding, usage):
    """Check receipt identity and bindings (abort on mismatch); return quality gates as codes."""
    native = _json(data)
    _check(isinstance(native, dict) and native.get("schema") == NATIVE
           and native.get("status") in VERDICTS, "unqualified native reference receipt")
    claimed = native.pop("receipt_sha256", None)
    _check(_identity(claimed) == _sha(_encode(native)), "native receipt digest mismatch")
    binding = native.get("binding")
    _check(isinstance(binding, dict), "missing native receipt binding")
    current = {key: value for key, value in binding.items() if key != "step_sha256"}
    _check(binding.get("step_sha256") == case["step_sha256"]
           and _encode(current) == _encode(expected_binding), "native receipt STEP or method binding mismatch")

    actual_usage = native.get("runtime_measurements")
    _check(isinstance(actual_usage, dict) and set(USAGE.split()) <= actual_usage.keys(), "missing native runtime")
    selected_usage = _usage({key: actual_usage[key] for key in USAGE.split()})
    _check(selected_usage == usage, "native receipt runtime differs from attempt")
    failures = [f"native_v1_limit_{key}" for key, limit in V1_LIMITS.items() if selected_usage[key] > limit]
    for role, grids in (("primary", PRIMARY_GRIDS), ("reference", REFERENCE_GRIDS)):
        levels = native.get(role)
        _check(isinstance(levels, list) and len(levels) == len(grids), f"missing native {role} levels")
        for level, grid in zip(levels, grids):
            _check(isinstance(level, dict) and isinstance(level.get("mesh"), dict)
                   and _encode(level["mesh"].get("grid_xyz")) == _encode(grid)
                   and level.get("step_sha256") == case["step_sha256"], f"unbound native {role} mesh level")
    levels = native["reference"]
    # Receipt values are claims only; decisions use the displacements rebuilt from raw output.
    points = [_number(level.get("mean_tip_displacement_mm"), "native reference displacement", positive=True,
                      high=MAX_ESTIMATE_MM) for level in levels]
    measurement = native.get("measurement")
    _check(isinstance(measurement, dict) and measurement.get("reference_displacement_mm") == points[-1],
           "native final reference displacement mismatch")
    patch = native.get("tensile_patch")
    patch_step = {"path": "patch.step", "sha256": CONTROL_STEPS[8]}
    if case["thickness_mm"] == 8:
        patch_step["path"] = "candidate.step"
    _check(isinstance(patch, dict) and patch.get("step") == patch_step, "unbound native tensile patch")
    if _number(patch.get("relative_error"), "native tensile patch relative error") > TENSILE_PATCH_TOL:
        failures.append("native_tensile_patch_gate")
    return claimed, native, levels, failures


def _convergence(points, half_width):
    """Registered v1 convergence gate plus a per-case check that the half-width covers the
    observed refinement trend. Nested conforming displacement meshes give a compliance-type
    observable that rises toward the continuum value, so the estimated remaining rise above the
    finest level is last * r / (1 - r) with r = last / prior (equivalently last**2 / (prior - last))."""
    prior, last = (b - a for a, b in zip(points, points[1:]))
    center = points[-1]
    failures = []
    if not (min(prior, last) >= -CONVERGENCE_NOISE_MM
            and abs(last) <= 0.75 * abs(prior) + CONVERGENCE_NOISE_MM
            and abs(last) <= min(0.002, 0.005 * center)):
        failures.append("reference_convergence_gate")
    required = abs(last)
    if last > CONVERGENCE_NOISE_MM:
        required = max(required, last * last / (prior - last)) if prior > last else None
    if required is None or half_width < required:
        failures.append("reference_half_width_below_convergence_remainder")
    return failures, dict(rebuilt_displacements_mm=points, increments_mm=[prior, last],
                          required_half_width_mm=required, half_width_mm=half_width)


_BALANCE_VECTORS = ("applied_force_n", "applied_tip_couple_n_mm", "applied_clamp_moment_n_mm",
                    "clamp_force_n", "clamp_moment_n_mm")
_BALANCE_SCALARS = ("relative_applied_force_error", "relative_applied_couple_error",
                    "relative_force_residual", "relative_moment_residual")


def _witnesses(native, level):
    """Normalize the receipt witnesses one level is audited against. Missing or mistyped receipt
    structure is a schema mismatch and rejects the ledger; only raw extraction failures withhold."""
    try:
        geometry = native["geometry"]
        boundaries = geometry["boundaries"]
        faces = level["boundary_map"]
        balance = level["equilibrium"]
        _check(isinstance(balance, dict), "equilibrium is not an object")
        _check(type(level["node_count"]) is int and level["node_count"] > 0, "node count is not a positive integer")
        roles = {}
        for role in ("support", "load"):
            face = faces[role]
            _check(all(type(face[key]) is int and face[key] > 0 for key in ("node_count", "facet_count")),
                   "boundary counts are not positive integers")
            roles[role] = dict(node_count=face["node_count"], facet_count=face["facet_count"], **{
                source: (_number(witness["area_mm2"], "receipt end area", positive=True),
                         _vector(witness["centroid_mm"], 3, "receipt end centroid"))
                for source, witness in (("cad", boundaries[role]), ("mesh", face))})
        return dict(
            mean_tip_displacement_mm=level["mean_tip_displacement_mm"], node_count=level["node_count"],
            bounds_mm=_vector(geometry["bounds_mm"], 6, "receipt CAD bounds"),
            root_centroid_mm=_vector(boundaries["support"]["centroid_mm"], 3, "declared root centroid"),
            roles=roles,
            equilibrium={**{key: _vector(balance[key], 3, key) for key in _BALANCE_VECTORS},
                         **{key: _number(balance[key], key) for key in _BALANCE_SCALARS}})
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"native receipt level structure mismatch: {exc}") from None


def _audit_level(witness, rebuilt, tolerances, grid):
    differences = {"mean_tip_displacement_mm":
                   rebuilt["mean_tip_displacement_mm"] - witness["mean_tip_displacement_mm"]}
    failures = []
    if abs(differences["mean_tip_displacement_mm"]) > tolerances["displacement_mm"]:
        failures.append("reference_displacement_mismatch")
    bounds = witness["bounds_mm"]
    differences["bounds_mm"] = list(_sub(rebuilt["bounds_mm"], bounds))
    if max(map(abs, differences["bounds_mm"])) > GEOMETRY_TOL:
        failures.append("reference_cad_bounds_mismatch")
    if rebuilt["grid_xyz"] != grid or rebuilt["node_count"] != witness["node_count"]:
        failures.append("reference_mesh_count_mismatch")
    for role, side in (("support", "root"), ("load", "tip")):
        face = witness["roles"][role]
        for source in ("cad", "mesh"):
            area, center = face[source]
            area_key, center_key = f"{side}_area_mm2", f"{side}_centroid_mm"
            area_difference = rebuilt[area_key] - area
            center_difference = list(_sub(rebuilt[center_key], center))
            differences[f"{source}_{area_key}"] = area_difference
            differences[f"{source}_{center_key}"] = center_difference
            if abs(area_difference) > APPLIED_TOL * area or max(map(abs, center_difference)) > GEOMETRY_TOL:
                failures.append(f"reference_{source}_{side}_geometry_mismatch")
        if rebuilt[f"{side}_nodes"] != face["node_count"] or rebuilt[f"{side}_facets"] != face["facet_count"]:
            failures.append(f"reference_{side}_count_mismatch")

    rebuilt_balance = rebuilt["equilibrium"]
    native_balance = witness["equilibrium"]
    for key, measured in rebuilt_balance.items():
        recorded = native_balance[key]
        if isinstance(measured, list):
            scale, tolerance = ((50, "force_normalized") if key.endswith("_n") else
                                (50 * (bounds[3] - bounds[0]), "moment_normalized"))
            differences[key] = list(_sub(measured, recorded))
            if scale <= 0 or dist(measured, recorded) / scale > tolerances[tolerance]:
                failures.append(f"receipt_mismatch_{key}")
        else:
            differences[key] = measured - recorded
            registered = APPLIED_TOL if key.startswith("relative_applied") else REACTION_TOL
            limit = min(registered, tolerances["force_normalized" if "force" in key else "moment_normalized"])
            if max(measured, recorded) > limit:
                failures.append(f"reference_gate_{key}")
            if abs(differences[key]) > tolerances["residual_difference"]:
                failures.append(f"receipt_mismatch_{key}")
    return dict(passed=not failures, values=rebuilt, differences=differences), failures


def _reference_result(receipt_sha, case, method, binding, usage, objects):
    data = _object(objects, receipt_sha)
    digest, native, levels, failures = _checked_native(data, case, binding, usage)
    audits, rebuilt = [], []
    for index, (level, grid) in enumerate(zip(levels, REFERENCE_GRIDS)):
        artifacts = {key: _artifact_entry(level, key) for key in ("artifact", "mesh_artifact", "nodal_output")}
        raw = [_object(objects, entry["sha256"]) for entry in artifacts.values()]
        witness = _witnesses(native, level)
        try:
            values = reconstruct(*raw, mesh_name=artifacts["mesh_artifact"]["path"],
                                 depth_mm=case["thickness_mm"], root_centroid_mm=witness["root_centroid_mm"])
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            level_audit, level_failures = dict(passed=False, error=str(exc)), ["reference_extraction_failed"]
        else:
            level_audit, level_failures = _audit_level(witness, values, method["audit_tolerances"], grid)
            rebuilt.append(values["mean_tip_displacement_mm"])
        level_audit.update(level=index, grid_xyz=grid, artifacts=artifacts)
        audits.append(level_audit)
        failures.extend(f"{code}:level{index}" for code in level_failures)
    interval, convergence = None, None
    if len(rebuilt) == len(levels):
        convergence_failures, convergence = _convergence(rebuilt, method["half_width_mm"])
        failures.extend(convergence_failures)
        # Center on the independently rebuilt finest displacement, not the receipt's claim.
        try:
            interval = _interval(rebuilt[-1], method["half_width_mm"])
        except ValueError:
            failures.append("reference_interval_unrepresentable")
    else:
        failures.append("reference_convergence_unverified")
    # Reject only a claimed continuum enclosure. This is not a bound on a discrete FE solution.
    bound = REGISTERED_LOWER_BOUNDS_MM.get(case["thickness_mm"])
    if interval is not None and bound is not None and interval[1] < bound:
        failures.append("reference_below_registered_lower_bound")
    audit = dict(passed=not failures, levels=audits, convergence=convergence, registered_lower_bound_mm=bound,
                 native_receipt_sha256=receipt_sha, native_receipt_document_sha256=digest)
    return interval, audit, failures


def _attempt(identity, plan, case, side, freeze_sha, binding, objects):
    record = _json(_object(objects, identity))
    result_field = "estimate_mm" if side == "candidate" else "native_receipt_sha256"
    _fields(record, "schema freeze_sha256 case_id step_sha256 side method_sha256 started_at finished_at "
                    "status resource_usage gate_failures artifacts_sha256 " + result_field, "attempt")
    method = plan[side]
    _check(record["schema"] == ATTEMPT and record["freeze_sha256"] == freeze_sha
           and record["side"] == side and record["case_id"] == case["id"]
           and record["step_sha256"] == case["step_sha256"]
           and record["method_sha256"] == _sha(_encode(method)), "attempt binding mismatch")
    _check(_timestamp(plan["frozen_at"]) < _timestamp(record["started_at"]) <= _timestamp(record["finished_at"]),
           "attempt must start after freeze and finish after starting")
    status, usage, failures = (record[key] for key in ("status", "resource_usage", "gate_failures"))
    _check(status in ("completed", "failed") and isinstance(failures, list), "invalid attempt status or gates")
    failures = [_token(code, "attempt gate failure") for code in failures]
    _check(len(set(failures)) == len(failures), "duplicate attempt gate failure")
    artifacts = record["artifacts_sha256"]
    _check(isinstance(artifacts, list) and artifacts, "attempt must retain evidence artifacts")
    for artifact in artifacts:
        _object(objects, artifact)
    _check(len(set(artifacts)) == len(artifacts), "duplicate attempt artifact")
    interval, audit, out_of_range = None, None, None
    if usage is not None:
        _usage(usage)
        failures.extend(f"resource_limit_{key}" for key, value in usage.items()
                        if value > method["limits"][key] and f"resource_limit_{key}" not in failures)
    if status == "completed":
        _check(not record["gate_failures"] and usage is not None, "completed attempt needs ungated output and runtime")
        if side == "candidate":
            # Any finite estimate is scored: grossly wrong outputs are the misses and disagreements the
            # campaign must count. Freeze guarantees representability on (0, MAX_ESTIMATE_MM]; beyond it
            # rounding can only absorb the allowance where the decision is far from the limit.
            center = _number(record[result_field], "candidate estimate", low=-sys.float_info.max)
            allowance = method["allowance_mm"]
            out_of_range = not 0 < center <= MAX_ESTIMATE_MM
            interval = [center - allowance, center + allowance] if out_of_range else _interval(center, allowance)
        else:
            interval, audit, audit_failures = _reference_result(
                record[result_field], case, method, binding, usage, objects)
            failures.extend(audit_failures)
    else:
        _check(record["gate_failures"] and record[result_field] is None, "failed attempt needs gates and null output")
    extra = dict(estimate_outside_admissible_range=out_of_range) if side == "candidate" else {}
    return dict(record, attempt_sha256=identity, proposed_interval_mm=interval,
                interval_mm=None if failures else interval, audit=audit, gate_failures=failures, **extra)


def _ratio(count, denominator):
    return dict(count=count, denominator=denominator)


def _summary(rows):
    planned = len(rows)
    paired = [row for row in rows if row["comparison"] != "unevaluated"]
    resolved = [row for row in paired if row["comparison"] != "reference_unresolved"]
    decisive = [row for row in resolved if row["comparison"] != "candidate_inconclusive"]
    costs, metrics = {}, {}

    def totals(usages, prefix=""):
        return {f"{prefix}total_wall_seconds": fsum(m["wall_seconds"] for m in usages) if usages else None,
                f"{prefix}total_cpu_seconds": fsum(m["cpu_seconds"] for m in usages) if usages else None,
                f"{prefix}max_peak_process_rss_kib": max((m["peak_process_rss_kib"] for m in usages), default=None)}

    for side in ("candidate", "reference"):
        # Every listed attempt counts toward cost and gating; only the selected one supplies an interval.
        attempts = [attempt for row in rows for attempt in row[f"{side}_attempts"]]
        selected = [row[side] for row in rows if row[side] is not None]
        eligible = [attempt for attempt in selected if attempt["interval_mm"] is not None]
        measured = [attempt["resource_usage"] for attempt in attempts if attempt["resource_usage"] is not None]
        metrics[f"{side}_evaluated"] = _ratio(len(eligible), planned)
        metrics[f"{side}_gated"] = _ratio(sum(bool(a["gate_failures"]) for a in attempts), len(attempts))
        metrics[f"{side}_inconclusive"] = _ratio(sum(_side(a["interval_mm"]) == "inconclusive" for a in eligible),
                                               len(eligible))
        if side == "candidate":
            metrics["candidate_outside_admissible_range"] = _ratio(
                sum(a["estimate_outside_admissible_range"] for a in eligible), len(eligible))
        costs[side] = dict(cases_attempted=_ratio(sum(bool(row[f"{side}_attempts"]) for row in rows), planned),
                           attempts=len(attempts), measured=_ratio(len(measured), len(attempts)), **totals(measured))
    # Paired totals use only cases where both sides have attempts and every attempt was measured.
    both = [row for row in rows if all(row[f"{side}_attempts"] and all(
        a["resource_usage"] is not None for a in row[f"{side}_attempts"]) for side in ("candidate", "reference"))]
    costs["paired"] = dict(cases=_ratio(len(both), planned))
    for side in ("candidate", "reference"):
        costs["paired"].update(totals([a["resource_usage"] for row in both for a in row[f"{side}_attempts"]],
                                      f"{side}_"))

    def count(rows_, field, value):
        return sum(row[field] == value for row in rows_)

    def direction(candidate, reference):
        return sum(r["candidate_decision"] == candidate and r["reference_decision"] == reference for r in decisive)

    return dict(planned=planned, paired=_ratio(len(paired), planned),
                unevaluated=_ratio(planned - len(paired), planned),
                reference_unresolved=_ratio(len(paired) - len(resolved), len(paired)),
                both_decisive=_ratio(len(decisive), len(paired)),
                definite_disagreements=_ratio(count(decisive, "comparison", "definite_disagreement"), len(decisive)),
                unsafe_disagreements=_ratio(direction("pass", "fail"), len(decisive)),
                conservative_disagreements=_ratio(direction("fail", "pass"), len(decisive)),
                interval_misses=_ratio(count(paired, "interval_coverage", "miss"), len(paired)),
                interval_partial_overlaps=_ratio(count(paired, "interval_coverage", "partial_overlap"), len(paired)),
                interval_reference_within_candidate=_ratio(
                    count(paired, "interval_coverage", "reference_within_candidate"), len(paired)),
                interval_candidate_within_reference=_ratio(
                    count(paired, "interval_coverage", "candidate_within_reference"), len(paired)),
                cost=costs, **metrics)


def report(plan_bytes, freeze_bytes, trusted_freeze_sha256, evidence_bytes, objects):
    """Audit frozen campaign evidence. Individual gates withhold comparisons; broken bindings abort."""
    freeze_sha = _identity(trusted_freeze_sha256)
    _check(_sha(freeze_bytes) == freeze_sha and freeze_bytes == _seal(plan_bytes), "freeze digest or plan binding mismatch")
    plan = _plan(plan_bytes, objects)
    index = _json(evidence_bytes)
    _fields(index, "schema freeze_sha256 cases", "evidence index")
    _check(index["schema"] == INDEX and index["freeze_sha256"] == freeze_sha, "evidence index freeze binding mismatch")
    entries = index["cases"]
    _check(isinstance(entries, dict) and entries.keys() <= {case["id"] for case in plan["cases"]},
           "evidence index contains an unplanned case")
    binding = _reference_binding(_json(_object(objects, plan["reference"]["binding_sha256"])))
    rows, seen = {}, set()
    for case in plan["cases"]:
        name = case["id"]
        entries_for_case = entries.get(name, {})
        _check(isinstance(entries_for_case, dict) and entries_for_case.keys() <= {"candidate", "reference"},
               f"{name}: unknown evidence side")
        row = dict(case, comparison="unevaluated", interval_coverage=None)
        for side in ("candidate", "reference"):
            # Append-only ledger: every attempt in start order. The preregistered selection rule
            # (bound by the frozen tool source) uses the first completed attempt.
            identities = entries_for_case.get(side, [])
            _check(isinstance(identities, list) and (identities or side not in entries_for_case),
                   f"{name}: {side} attempts must be a nonempty list")
            for identity in identities:
                _check(_identity(identity) not in seen, f"{name}: duplicate attempt in evidence index")
                seen.add(identity)
            attempts = [_attempt(identity, plan, case, side, freeze_sha, binding, objects) for identity in identities]
            starts = [_timestamp(a["started_at"]) for a in attempts]
            _check(all(a < b for a, b in zip(starts, starts[1:])),
                   f"{name}: {side} attempts must be listed in strictly chronological start order")
            chosen = next((i for i, a in enumerate(attempts) if a["status"] == "completed"), None)
            attempt = None if chosen is None else attempts[chosen]
            row[side], row[f"{side}_attempts"], row[f"{side}_selected_index"] = attempt, attempts, chosen
            interval = attempt["interval_mm"] if attempt else None
            row[f"{side}_decision"] = _side(interval) if interval else None
        if all(row[side] and row[side]["interval_mm"] is not None for side in ("candidate", "reference")):
            row.update(compare_intervals(row["candidate"]["interval_mm"], row["reference"]["interval_mm"]))
        rows[name] = row
    summaries = {role: _summary([row for row in rows.values() if row["role"] == role])
                 for role in ("development", "regression", "held_out")}
    return dict(schema=REPORT, review_status="withheld_for_independent_review",
                plan_sha256=_sha(plan_bytes), freeze_sha256=freeze_sha, evidence_sha256=_sha(evidence_bytes),
                results=rows, **summaries)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("freeze", "report"):
        action = commands.add_parser(name)
        action.add_argument("plan", type=Path)
        action.add_argument("--objects", type=Path, required=True)
        if name == "freeze":
            action.add_argument("--output", type=Path, required=True)
        else:
            action.add_argument("--freeze", type=Path, required=True)
            action.add_argument("--freeze-sha256", required=True)
            action.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        plan_bytes = args.plan.read_bytes()
        if args.command == "freeze":
            output = freeze(plan_bytes, args.objects)
            with args.output.open("xb") as target:
                target.write(output)
            print(_sha(output))
        else:
            result = report(plan_bytes, args.freeze.read_bytes(), args.freeze_sha256,
                            args.evidence.read_bytes(), args.objects)
            print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
        print(f"interval campaign: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
