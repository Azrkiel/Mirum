"""Synthetic evidence only. No CAD import, scoring, or solver run."""

import json
from hashlib import sha256
from itertools import product

import pytest

from tools.wide_beam_fea import interval_campaign as campaign


def encode(record):
    return json.dumps(record, sort_keys=True, separators=(",", ":")).encode()


def put(objects, data):
    if isinstance(data, dict):
        data = encode(data)
    identity = sha256(data).hexdigest()
    (objects / identity).write_bytes(data)
    return identity


def fixture_plan(objects):
    archive = campaign.ROOT / "docs/cad-evaluations/wide-beam-cli-evidence"
    steps = {
        name: (archive / file).read_bytes()
        for name, file in {"low": "../wide-beam-evidence/6mm.step",
                           "scouted": "borderline.step",
                           "high": "../wide-beam-evidence/8mm.step"}.items()
    }
    receipt = json.loads((archive / "borderline.json").read_bytes())
    binding = receipt["binding"]
    del binding["step_sha256"]
    binding["solver_version"] = campaign.NATIVE_SOLVER
    contract = json.loads((campaign.ROOT / 'backend/cad_evaluations/wide-beam-v1.json').read_bytes())
    assert contract['receipt_schema'] == campaign.NATIVE
    binding['case_sha256'] = sha256(encode(contract)).hexdigest()
    qualification = "tools/wide_beam_fea/qualified-affine-checks.md"
    # The historical case supplies settings, not current solver fingerprints.
    binding['sources_sha256'] = {
        name: sha256((campaign.ROOT / name).read_bytes()).hexdigest()
        for name in {*binding['sources_sha256'], qualification}
    }
    limits = dict(wall_seconds=100, cpu_seconds=100, peak_process_rss_kib=1000)
    return dict(
        schema=campaign.PLAN, frozen_at="2026-01-01T00:00:00Z",
        owner="owner", reviewer="reviewer",
        development_thicknesses_mm=[6.3],
        transition_band_mm=[6.5, 6.65],
        # Synthetic fixture value only; a real plan justifies its own separation in the reference basis.
        held_out_min_separation_mm=0.005,
        candidate=dict(version="synthetic-candidate/2", implementation_sha256=put(objects, b"candidate code"),
                       runtime_sha256=put(objects, b"candidate runtime"), limits=limits.copy(),
                       allowance_mm=0.003, basis_sha256=put(objects, b"allowance justification")),
        reference=dict(binding_sha256=put(objects, binding),
                       limits=limits.copy(), half_width_mm=0.001,
                       basis_sha256=put(objects, b"reference half-width justification"),
                       audit_tolerances=dict(displacement_mm=1e-7, force_normalized=1e-6,
                                             moment_normalized=1e-6, residual_difference=1e-7)),
        split_history_sha256=put(objects, b"recorded split history"),
        cases=[dict(id=name, role=role, thickness_mm=depth,
                    step_sha256=put(objects, steps.get(name, name.encode())))
               for name, role, depth in [("low", "regression", 6), ("scouted", "regression", 6.56162),
                                         ("high", "regression", 8), ("dev", "development", 6.3),
                                         ("near_low", "held_out", 6.54), ("near_high", "held_out", 6.58),
                                         ("interior", "held_out", 7.1)]],
    )


def test_signed_affine_freeze_requires_current_case(objects):
    plan = fixture_plan(objects)
    campaign.freeze(encode(plan), objects)
    binding = json.loads((objects / plan['reference']['binding_sha256']).read_bytes())
    old = campaign.ROOT / 'docs/cad-evaluations/wide-beam-cli-evidence/borderline.json'
    binding['case_sha256'] = json.loads(old.read_bytes())['binding']['case_sha256']
    plan['reference']['binding_sha256'] = put(objects, binding)
    with pytest.raises(ValueError, match='unexpected native reference identity'):
        campaign.freeze(encode(plan), objects)


@pytest.fixture
def objects(tmp_path):
    path = tmp_path / "objects"
    path.mkdir()
    return path


@pytest.mark.parametrize("mutate", [
    lambda p: p["cases"].pop(0),
    lambda p: p["cases"][1].update(role="held_out"),
    lambda p: p["cases"][-1].update(thickness_mm=6.2500005),
    lambda p: p["cases"][-1].update(thickness_mm=6.3000005),
    lambda p: p["cases"][-1].update(step_sha256=p["cases"][-2]["step_sha256"]),
    lambda p: p["cases"].pop(-2),
    lambda p: p["cases"][-1].update(thickness_mm=6.62),
    lambda p: p["candidate"].update(allowance_mm=True),
    lambda p: p["candidate"].update(allowance_mm=1e-30),
    lambda p: p["candidate"].update(version="mirum-cad-wide-beam-v1"),
    lambda p: p["reference"].update(half_width_mm=0),
    lambda p: p["reference"].update(half_width_mm=1e-30),
    lambda p: p["reference"]["audit_tolerances"].update(force_normalized=0.1),
    lambda p: p["candidate"]["limits"].update(wall_seconds=float("inf")),
    lambda p: p.update(reviewer=p["owner"]),
    lambda p: p["cases"][0].update(step_sha256=p["candidate"]["basis_sha256"]),
    lambda p: p.update(split_history_sha256="f" * 64),
])
def test_freeze_rejects_invalid_preregistration(objects, mutate):
    plan = fixture_plan(objects)
    mutate(plan)
    with pytest.raises(ValueError):
        campaign.freeze(encode(plan), objects)


@pytest.mark.parametrize('change', ['changed', 'missing', 'extra'])
def test_freeze_rejects_resealed_reference_sources(objects, change):
    plan = fixture_plan(objects)
    binding = json.loads((objects / plan['reference']['binding_sha256']).read_bytes())
    sources = binding['sources_sha256']
    if change == 'changed':
        sources['tools/wide_beam_fea/reference.py'] = 'a' * 64
    elif change == 'missing':
        del sources['tools/wide_beam_fea/primary.py']
    else:
        sources['unreviewed.py'] = 'b' * 64
    plan['reference']['binding_sha256'] = put(objects, binding)
    with pytest.raises(ValueError, match='reference source'):
        campaign.freeze(encode(plan), objects)


def test_freeze_rejects_altered_reference_model(objects):
    plan = fixture_plan(objects)
    binding = json.loads((objects / plan["reference"]["binding_sha256"]).read_bytes())
    binding["settings"]["load"]["resultant_n"][-1] = 40
    plan["reference"]["binding_sha256"] = put(objects, binding)
    with pytest.raises(ValueError, match="reference settings"):
        campaign.freeze(encode(plan), objects)


def test_freeze_cli_is_exclusive_and_pins_exact_plan_bytes(objects, capsys):
    path = objects.parent / "plan.json"
    path.write_bytes(encode(fixture_plan(objects)))
    lock = objects.parent / "freeze.json"
    args = ["freeze", str(path), "--objects", str(objects), "--output", str(lock)]
    assert campaign.main(args) == 0
    digest = capsys.readouterr().out.strip()
    assert sha256(lock.read_bytes()).hexdigest() == digest
    assert campaign.main(args) != 0
    assert sha256(lock.read_bytes()).hexdigest() == digest
    manifest = encode(dict(schema=campaign.INDEX, freeze_sha256=digest, cases={}))
    assert campaign.report(path.read_bytes(), lock.read_bytes(), digest, manifest, objects)
    evidence = objects.parent / "evidence.json"
    evidence.write_bytes(manifest)
    capsys.readouterr()
    assert campaign.main(["report", str(path), "--objects", str(objects), "--freeze", str(lock),
                          "--freeze-sha256", digest, "--evidence", str(evidence)]) == 0
    assert json.loads(capsys.readouterr().out)["held_out"]["unevaluated"] == {"count": 3, "denominator": 3}
    with pytest.raises(ValueError, match="freeze"):
        campaign.report(path.read_bytes() + b"\n", lock.read_bytes(), digest, manifest, objects)
    with pytest.raises(ValueError, match="freeze"):
        campaign.report(path.read_bytes(), lock.read_bytes(), "f" * 64, manifest, objects)
    duplicated = b'{"schema":"hidden",' + path.read_bytes()[1:]
    with pytest.raises(ValueError, match="duplicate"):
        campaign.freeze(duplicated, objects)


CORNERS = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0),
           (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]
EDGES = [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6),
         (6, 7), (7, 4), (0, 4), (1, 5), (2, 6), (3, 7)]


def raw_reference(depth=6.6, center=0.49, y_breaks=(0, 7, 20), x_breaks=(0, 100),
                  z_breaks=None, quadratic=True, mesh_name="reference-2-mesh.inp"):
    """Two unequal facets by default, with shared nodes and an exact polynomial mean."""
    nodes, cells, tip_weights = {}, [], {}
    z_breaks = z_breaks or (0, depth)
    for (x0, x1), (y0, y1), (z0, z1) in product(
        zip(x_breaks, x_breaks[1:]), zip(y_breaks, y_breaks[1:]), zip(z_breaks, z_breaks[1:])
    ):
        corners = [(x1 if i else x0, y1 if j else y0, z1 if k else z0) for i, j, k in CORNERS]
        mids = [tuple((a + b) / 2 for a, b in zip(corners[i], corners[j])) for i, j in EDGES]
        points = corners + mids
        cell = [nodes.setdefault(point, len(nodes) + 1) for point in points]
        cells.append(cell)
        for i, (x, _, _) in enumerate(points):
            if x == x1 == 100:
                node = cell[i]
                tip_weights[node] = tip_weights.get(node, 0) + (y1 - y0) * (z1 - z0) * (
                    -1 / 12 if i < 8 else 1 / 3)
    mesh = ["*Heading", "synthetic mesh", "*Node"]
    mesh += [f"{node}, {x}, {y}, {z}" for (x, y, z), node in nodes.items()]
    mesh += ["*Element, TYPE=C3D20, ELSET=Volume1"]
    for i, cell in enumerate(cells, 1):
        mesh += [",".join(map(str, [i, *cell[:15]])) + ",", ",".join(map(str, cell[15:]))]
    mesh += ["*ELSET,ELSET=SOLID", ",".join(map(str, range(1, len(cells) + 1)))]
    root = [n for (x, _, _), n in nodes.items() if x == 0]
    tip = [n for (x, _, _), n in nodes.items() if x == 100]
    deck = [
        f"*INCLUDE,INPUT={mesh_name}", "*NSET,NSET=CLAMP", ",".join(map(str, root)),
        "*NSET,NSET=TIP", ",".join(map(str, tip)), "*MATERIAL,NAME=SYNTHETIC",
        "*ELASTIC", "70000.0,0.3", "*SOLID SECTION,ELSET=SOLID,MATERIAL=SYNTHETIC",
        "*BOUNDARY", "CLAMP,1,3,0", "*STEP,NLGEOM=NO", "*STATIC,SOLVER=SPOOLES", "*CLOAD",
        *(f"{node},3,{50 * weight / (20 * depth):.16g}" for node, weight in tip_weights.items() if weight),
        "*NODE PRINT,NSET=CLAMP", "U,RF", "*NODE PRINT,NSET=TIP", "U", "*END STEP",
    ]
    output = [" displacements (vx,vy,vz) for set CLAMP and time  0.1000000E+01", "",
              *(f"{node} 0 0 0" for node in root), "",
              " forces (fx,fy,fz) for set CLAMP and time  0.1000000E+01", ""]
    a, b, c = nodes[(0, 0, 0)], nodes[(0, 0, depth)], nodes[(0, 20, 0)]
    output += [f"{node} {5000 / depth if node == b else -5000 / depth if node == a else 0}"
               f" 0 {-25 if node in (a, c) else 0}" for node in root]
    output += ["", " displacements (vx,vy,vz) for set TIP and time  0.1000000E+01", ""]
    d = {n: center + (0.0003 * (y*y - 400/3) + 0.002 * (z - depth/2) if quadratic else 0)
         for (x, y, z), n in nodes.items() if x == 100}
    output += [f"{node} 0 0 {d[node]:.16g}" for node in tip]
    raw = tuple(("\n".join(rows) + "\n").encode() for rows in (deck, mesh, output))
    return raw, sum(d.values()) / len(d)


def test_audit_integrates_quadratic_faces_and_sums_moments():
    raw, ordinary_mean = raw_reference()
    result = campaign.reconstruct(*raw, mesh_name="reference-2-mesh.inp", depth_mm=6.6)
    assert result["mean_tip_displacement_mm"] == pytest.approx(0.49, abs=1e-14)
    assert abs(ordinary_mean - result["mean_tip_displacement_mm"]) > 1e-5
    assert result["tip_area_mm2"] == pytest.approx(132)
    assert result["tip_facets"] == 2
    assert result["equilibrium"]["clamp_force_n"] == pytest.approx([0, 0, -50])
    assert result["equilibrium"]["clamp_moment_n_mm"] == pytest.approx([0, 5000, 0])
    assert result["equilibrium"]["applied_clamp_moment_n_mm"] == pytest.approx([0, -5000, 0])


@pytest.mark.parametrize(("part", "before", "after"), [
    (0, b"INPUT=reference-2-mesh.inp", b"INPUT=../reference-2-mesh.inp"),
    (0, b"70000.0,0.3", b"70000.0,0.0"),
    (0, b"CLAMP,1,3,0", b"TIP,1,3,0"),
    (0, b"*CLOAD\n", b"*CLOAD\n1,3,1\n"),
    (1, b"2, 100", b"2, 99"),
    (2, b"and time  0.1000000E+01", b"and time  0.5000000E+01"),
    (2, b" 0 0 0\n", b" 0 NaN 0\n"),
    (2, b" 0 0 0\n", b" 0 0.01 0\n"),
    (2, b"for set TIP", b"for set CLAMP"),
])
def test_audit_rejects_wrong_artifacts(part, before, after):
    raw = list(raw_reference()[0])
    assert before in raw[part]
    raw[part] = raw[part].replace(before, after, 1)
    with pytest.raises(ValueError):
        campaign.reconstruct(*raw, mesh_name="reference-2-mesh.inp", depth_mm=6.6)


@pytest.mark.parametrize(("candidate", "reference", "decisions", "coverage", "comparison"), [
    ([0.47, 0.49], [0.48, 0.49], ["pass", "pass"], "reference_within_candidate", "agreement"),
    ([0.47, 0.49], [0.49, 0.495], ["pass", "pass"], "partial_overlap", "agreement"),
    ([0.46, 0.49], [0.51, 0.52], ["pass", "fail"], "miss", "definite_disagreement"),
    ([0.48, 0.50], [0.51, 0.52], ["inconclusive", "fail"], "miss", "candidate_inconclusive"),
    ([0.51, 0.52], [0.49, 0.50], ["fail", "inconclusive"], "miss", "reference_unresolved"),
    ([0.50, 0.52], [0.49, 0.51], ["inconclusive", "inconclusive"], "partial_overlap", "reference_unresolved"),
])
def test_interval_rules(candidate, reference, decisions, coverage, comparison):
    result = campaign.compare_intervals(candidate, reference)
    assert result["candidate_decision"] == decisions[0]
    assert result["reference_decision"] == decisions[1]
    assert result["interval_coverage"] == coverage
    assert result["comparison"] == comparison


def native_receipt(objects, case, center, changes=(-0.0009, -0.0003, 0), raw_changes=None):
    """Synthetic receipt whose every reference level has raw deck, mesh and nodal output.

    ``changes`` are the displacements the receipt claims relative to ``center``; ``raw_changes``
    (default: the same) are the displacements actually written in the raw nodal output.
    """
    archive = campaign.ROOT / "docs/cad-evaluations/wide-beam-cli-evidence/borderline.json"
    receipt = json.loads(archive.read_bytes())
    receipt["schema"] = campaign.NATIVE
    binding = json.loads((objects / fixture_plan(objects)["reference"]["binding_sha256"]).read_bytes())
    receipt["binding"] = dict(binding, step_sha256=case["step_sha256"])
    for level in receipt["primary"] + receipt["reference"]:
        level["step_sha256"] = case["step_sha256"]
    depth = case["thickness_mm"]
    native_reference = receipt["reference"]
    receipt["measurement"]["reference_displacement_mm"] = center + changes[-1]
    receipt["runtime_measurements"] = dict(wall_seconds=20, cpu_seconds=18, peak_process_rss_kib=500)
    receipt["geometry"]["bounds_mm"][-1] = depth
    receipt["geometry"]["dimensions_mm"][-1] = depth
    for entry in receipt["geometry"]["boundaries"].values():
        entry["area_mm2"] = 20 * depth
        entry["centroid_mm"][-1] = depth / 2
    for index, (level, (nx, ny, nz), change, raw_change) in enumerate(zip(
            native_reference, campaign.REFERENCE_GRIDS, changes, raw_changes or changes)):
        level["mean_tip_displacement_mm"] = center + change
        raw, _ = raw_reference(depth, center + raw_change, tuple(20*i/ny for i in range(ny + 1)),
                               tuple(100*i/nx for i in range(nx + 1)), tuple(depth*i/nz for i in range(nz + 1)),
                               mesh_name=f"reference-{index}-mesh.inp")
        for blob, field in zip(raw, ("artifact", "mesh_artifact", "nodal_output")):
            level[field]["sha256"] = put(objects, blob)
        # C3D20 structured mesh nodes are corners and the midpoints of all mesh edges.
        level["node_count"] = ((nx+1)*(ny+1)*(nz+1) + nx*(ny+1)*(nz+1)
                               + (nx+1)*ny*(nz+1) + (nx+1)*(ny+1)*nz)
        level["equilibrium"].update(
            applied_clamp_moment_n_mm=[0, -5000, 0], applied_force_n=[0, 0, 50],
            applied_tip_couple_n_mm=[0, 0, 0], clamp_force_n=[0, 0, -50],
            clamp_moment_n_mm=[0, 5000, 0], relative_applied_couple_error=0,
            relative_applied_force_error=0, relative_force_residual=0, relative_moment_residual=0,
        )
        for region in ("support", "load"):
            level["boundary_map"][region].update(receipt["geometry"]["boundaries"][region])
    del receipt["receipt_sha256"]
    return receipt


def bind_native(objects, receipt):
    return put(objects, dict(receipt, receipt_sha256=sha256(encode(receipt)).hexdigest()))


def attempt(objects, case, digest, side, method, **fields):
    record = dict(
        schema=campaign.ATTEMPT, freeze_sha256=digest, case_id=case["id"], step_sha256=case["step_sha256"],
        side=side, method_sha256=sha256(encode(method)).hexdigest(),
        started_at="2026-01-01T00:01:00Z", finished_at="2026-01-01T00:01:30Z",
        status="completed", resource_usage=dict(wall_seconds=20, cpu_seconds=18, peak_process_rss_kib=500),
        gate_failures=[], artifacts_sha256=[put(objects, (case["id"] + side).encode())],
    )
    record.update(fields)
    return record


def test_report_preserves_denominators_and_offline_audit(objects):
    plan = fixture_plan(objects)
    data = encode(plan)
    lock = campaign.freeze(data, objects)
    digest = sha256(lock).hexdigest()
    case, other, _ = plan["cases"][-3:]
    receipt = native_receipt(objects, case, 0.49)
    reference = attempt(objects, case, digest, "reference", plan["reference"],
                        native_receipt_sha256=bind_native(objects, receipt))
    candidate = attempt(objects, case, digest, "candidate", plan["candidate"], estimate_mm=0.51)
    timeout = attempt(objects, other, digest, "candidate", plan["candidate"], estimate_mm=None,
                      status="failed", gate_failures=["wall_timeout"], resource_usage=None)
    index = dict(schema=campaign.INDEX, freeze_sha256=digest,
                 cases={case["id"]: dict(candidate=[put(objects, candidate)], reference=[put(objects, reference)]),
                        other["id"]: dict(candidate=[put(objects, timeout)])})
    result = campaign.report(data, lock, digest, encode(index), objects)
    summary = result["held_out"]
    reference_result = result["results"][case["id"]]["reference"]
    assert reference_result["audit"]["passed"] is True, reference_result["gate_failures"]
    assert [level["passed"] for level in reference_result["audit"]["levels"]] == [True, True, True]
    assert summary["planned"] == 3
    assert summary["candidate_evaluated"] == {"count": 1, "denominator": 3}
    assert summary["unevaluated"] == {"count": 2, "denominator": 3}
    assert summary["definite_disagreements"] == {"count": 1, "denominator": 1}
    assert summary["interval_misses"] == {"count": 1, "denominator": 1}
    assert summary["cost"]["candidate"]["measured"] == {"count": 1, "denominator": 2}
    assert summary["cost"]["candidate"]["total_wall_seconds"] == 20
    assert result["results"][other["id"]]["candidate"] is None
    assert result["results"][other["id"]]["candidate_attempts"][0]["gate_failures"] == ["wall_timeout"]
    assert result["review_status"] == "withheld_for_independent_review"
    assert result["regression"]["planned"] == 3

    # A resealed native record with a different claimed displacement still fails the independent audit.
    receipt["measurement"]["reference_displacement_mm"] += 0.0001
    for level in receipt["reference"]:
        level["mean_tip_displacement_mm"] += 0.0001
    reference["native_receipt_sha256"] = bind_native(objects, receipt)
    index["cases"][case["id"]]["reference"] = [put(objects, reference)]
    withheld = campaign.report(data, lock, digest, encode(index), objects)
    row = withheld["results"][case["id"]]["reference"]
    assert row["interval_mm"] is None
    for level in range(3):
        assert row["audit"]["levels"][level]["differences"]["mean_tip_displacement_mm"] == pytest.approx(-0.0001)
        assert f"reference_displacement_mismatch:level{level}" in row["gate_failures"]
    assert withheld["held_out"]["interval_misses"] == {"count": 0, "denominator": 0}

    # A wrong raw reaction cannot be excused by a native receipt claiming equilibrium.
    dat = receipt["reference"][-1]["nodal_output"]
    content = (objects / dat["sha256"]).read_bytes()
    assert b" 0 -25\n" in content
    dat["sha256"] = put(objects, content.replace(b" 0 -25\n", b" 0 -24\n", 1))
    reference["native_receipt_sha256"] = bind_native(objects, receipt)
    index["cases"][case["id"]]["reference"] = [put(objects, reference)]
    bad_reaction = campaign.report(data, lock, digest, encode(index), objects)
    row = bad_reaction["results"][case["id"]]["reference"]
    assert row["audit"]["levels"][-1]["values"]["equilibrium"]["relative_force_residual"] == pytest.approx(0.02)
    assert "reference_gate_relative_force_residual:level2" in row["gate_failures"]

    mesh_sha = receipt["reference"][-1]["mesh_artifact"]["sha256"]
    (objects / mesh_sha).write_bytes(b"modified mesh")
    with pytest.raises(ValueError, match="digest mismatch"):
        campaign.report(data, lock, digest, encode(index), objects)


@pytest.mark.parametrize(("field", "value"), [
    ("freeze_sha256", "a" * 64), ("case_id", "near_low"), ("step_sha256", "1" * 64),
    ("method_sha256", "2" * 64), ("side", "reference"),
    ("started_at", "2025-12-31T23:59:00Z"), ("finished_at", "2026-01-01T00:00:00Z"),
])
def test_report_rejects_rebound_attempts(objects, field, value):
    plan = fixture_plan(objects)
    data = encode(plan)
    lock = campaign.freeze(data, objects)
    digest = sha256(lock).hexdigest()
    case = plan["cases"][-1]
    record = attempt(objects, case, digest, "candidate", plan["candidate"], estimate_mm=0.45)
    record[field] = value
    index = dict(schema=campaign.INDEX, freeze_sha256=digest,
                 cases={case["id"]: dict(candidate=[put(objects, record)])})
    with pytest.raises(ValueError, match="attempt"):
        campaign.report(data, lock, digest, encode(index), objects)


def test_over_budget_attempt_counts_cost_and_cannot_supply_comparison(objects):
    plan = fixture_plan(objects)
    data = encode(plan)
    lock = campaign.freeze(data, objects)
    digest = sha256(lock).hexdigest()
    case = plan["cases"][-1]
    record = attempt(objects, case, digest, "candidate", plan["candidate"], estimate_mm=0.45)
    record["resource_usage"]["cpu_seconds"] = 101
    index = dict(schema=campaign.INDEX, freeze_sha256=digest,
                 cases={case["id"]: dict(candidate=[put(objects, record)])})
    result = campaign.report(data, lock, digest, encode(index), objects)
    row = result["results"][case["id"]]["candidate"]
    assert row["interval_mm"] is None
    assert row["gate_failures"] == ["resource_limit_cpu_seconds"]
    assert result["held_out"]["cost"]["candidate"]["total_cpu_seconds"] == 101


# ---- Review reproductions -------------------------------------------------------------------


def side_entry(*identities):
    return list(identities)


def frozen(objects, mutate=None):
    plan = fixture_plan(objects)
    if mutate:
        mutate(plan)
    data = encode(plan)
    lock = campaign.freeze(data, objects)
    return plan, data, lock, sha256(lock).hexdigest()


def run_report(objects, plan, data, lock, digest, cases):
    index = dict(schema=campaign.INDEX, freeze_sha256=digest,
                 cases={name: {side: side_entry(*(put(objects, r) for r in records))
                               for side, records in sides.items()} for name, sides in cases.items()})
    return campaign.report(data, lock, digest, encode(index), objects)


def reference_row(objects, receipt_changes=None, mutate_plan=None, mutate_receipt=None, center=0.49,
                  case_index=-1, **kwargs):
    plan, data, lock, digest = frozen(objects, mutate_plan)
    case = plan["cases"][case_index]
    receipt = native_receipt(objects, case, center, **kwargs)
    if mutate_receipt:
        mutate_receipt(receipt)
    record = attempt(objects, case, digest, "reference", plan["reference"],
                     native_receipt_sha256=bind_native(objects, receipt))
    result = run_report(objects, plan, data, lock, digest, {case["id"]: dict(reference=[record])})
    return result["results"][case["id"]]["reference"], result


def test_reference_half_width_must_cover_richardson_remainder(objects):
    # prior=0.0013, last=0.0009 passes the convergence gate; remainder 0.0009**2/0.0004 > 0.001.
    row, _ = reference_row(objects, changes=(-0.0022, -0.0009, 0))
    assert "reference_half_width_below_convergence_remainder" in row["gate_failures"]
    assert "reference_convergence_gate" not in row["gate_failures"]
    assert row["interval_mm"] is None
    assert row["audit"]["convergence"]["required_half_width_mm"] == pytest.approx(0.0009**2 / 0.0004)


def test_reference_half_width_covering_remainder_is_usable(objects):
    row, _ = reference_row(objects)
    assert row["gate_failures"] == []
    assert row["interval_mm"] == pytest.approx([0.489, 0.491])
    assert row["audit"]["convergence"]["required_half_width_mm"] == pytest.approx(0.0003)


def test_coarse_reference_levels_are_rebuilt_from_raw_output(objects):
    # The receipt claims a converging sequence; the raw coarse outputs do not converge.
    row, _ = reference_row(objects, changes=(-0.0009, -0.0003, 0), raw_changes=(-0.0003, -0.0002, 0))
    assert "reference_displacement_mismatch:level0" in row["gate_failures"]
    assert "reference_displacement_mismatch:level1" in row["gate_failures"]
    assert "reference_convergence_gate" in row["gate_failures"]
    assert row["interval_mm"] is None
    assert [level["values"]["mean_tip_displacement_mm"] for level in row["audit"]["levels"]] == pytest.approx(
        [0.4897, 0.4898, 0.49])


def test_reference_interval_is_centered_on_rebuilt_value(objects):
    # Loose registered displacement tolerance: a resealed shift passes the mismatch check but
    # cannot move the interval, which is centered on the independently rebuilt displacement.
    row, _ = reference_row(
        objects, changes=(-0.0009 + 5e-5, -0.0003 + 5e-5, 5e-5), raw_changes=(-0.0009, -0.0003, 0),
        mutate_plan=lambda p: p["reference"]["audit_tolerances"].update(displacement_mm=1e-4))
    assert row["gate_failures"] == []
    assert row["interval_mm"] == pytest.approx([0.489, 0.491], abs=1e-12)


@pytest.mark.parametrize("index, depth", [(-2, 6.561622), (-1, 6.250002), (-2, 6.6 + 4e-3)])
def test_held_out_requires_registered_physical_separation(objects, index, depth):
    plan = fixture_plan(objects)
    plan["cases"][index]["thickness_mm"] = depth
    with pytest.raises(ValueError, match="separation"):
        campaign.freeze(encode(plan), objects)


def test_held_out_separation_applies_to_non_held_out_cases(objects):
    plan = fixture_plan(objects)
    plan["cases"].append(dict(id="extra_regression", role="regression", thickness_mm=7.102,
                              step_sha256=put(objects, b"extra regression step")))
    with pytest.raises(ValueError, match="separation"):
        campaign.freeze(encode(plan), objects)


@pytest.mark.parametrize("mutate", [
    lambda p: p.pop("held_out_min_separation_mm"),
    lambda p: p.update(held_out_min_separation_mm=campaign.GEOMETRY_TOL),
    lambda p: p["reference"]["limits"].update(wall_seconds=901),
    lambda p: p["reference"]["limits"].update(peak_process_rss_kib=6291457),
    lambda p: p["reference"].update(half_width_mm=1.5e-16),
    lambda p: p["candidate"].update(allowance_mm=1.5e-16),
])
def test_freeze_rejects_unenforceable_registration(objects, mutate):
    plan = fixture_plan(objects)
    mutate(plan)
    with pytest.raises(ValueError):
        campaign.freeze(encode(plan), objects)


def test_attempt_ledger_counts_every_attempt_and_selects_first_completed(objects):
    plan, data, lock, digest = frozen(objects)
    case = plan["cases"][-1]
    failed = attempt(objects, case, digest, "candidate", plan["candidate"], estimate_mm=None,
                     status="failed", gate_failures=["crash"], resource_usage=None,
                     started_at="2026-01-01T00:01:00Z", finished_at="2026-01-01T00:01:10Z")
    first = attempt(objects, case, digest, "candidate", plan["candidate"], estimate_mm=0.51,
                    started_at="2026-01-01T00:02:00Z", finished_at="2026-01-01T00:02:20Z")
    better = attempt(objects, case, digest, "candidate", plan["candidate"], estimate_mm=0.45,
                     started_at="2026-01-01T00:03:00Z", finished_at="2026-01-01T00:03:20Z")
    result = run_report(objects, plan, data, lock, digest, {case["id"]: dict(candidate=[failed, first, better])})
    row = result["results"][case["id"]]
    assert row["candidate"]["estimate_mm"] == 0.51
    assert row["candidate_selected_index"] == 1
    assert len(row["candidate_attempts"]) == 3
    cost = result["held_out"]["cost"]["candidate"]
    assert cost["attempts"] == 3
    assert cost["cases_attempted"] == {"count": 1, "denominator": 3}
    assert cost["measured"] == {"count": 2, "denominator": 3}
    assert cost["total_wall_seconds"] == 40
    assert result["held_out"]["candidate_gated"] == {"count": 1, "denominator": 3}
    with pytest.raises(ValueError, match="chronological"):
        run_report(objects, plan, data, lock, digest, {case["id"]: dict(candidate=[better, first])})
    with pytest.raises(ValueError, match="duplicate"):
        run_report(objects, plan, data, lock, digest, {case["id"]: dict(candidate=[first, first])})
    single = encode(dict(schema=campaign.INDEX, freeze_sha256=digest,
                         cases={case["id"]: dict(candidate=put(objects, first))}))
    with pytest.raises(ValueError, match="list"):
        campaign.report(data, lock, digest, single, objects)


@pytest.mark.parametrize(("candidate", "reference", "coverage"), [
    ([0.48, 0.49], [0.47, 0.495], "candidate_within_reference"),
    ([0.47, 0.495], [0.48, 0.49], "reference_within_candidate"),
    ([0.48, 0.49], [0.48, 0.49], "reference_within_candidate"),
    ([0.47, 0.49], [0.49, 0.495], "partial_overlap"),
])
def test_interval_containment_labels(candidate, reference, coverage):
    assert campaign.compare_intervals(candidate, reference)["interval_coverage"] == coverage


def test_summary_splits_disagreement_direction_and_pairs_costs(objects):
    plan, data, lock, digest = frozen(objects)
    cases = {}
    for case, estimate, wall in ((plan["cases"][-1], 0.51, 7), (plan["cases"][-2], None, 11)):
        receipt = native_receipt(objects, case, 0.49)
        cases[case["id"]] = dict(reference=[attempt(objects, case, digest, "reference", plan["reference"],
                                                    native_receipt_sha256=bind_native(objects, receipt))])
        if estimate is not None:
            cases[case["id"]]["candidate"] = [attempt(
                objects, case, digest, "candidate", plan["candidate"], estimate_mm=estimate,
                resource_usage=dict(wall_seconds=wall, cpu_seconds=1, peak_process_rss_kib=1))]
    summary = run_report(objects, plan, data, lock, digest, cases)["held_out"]
    assert summary["definite_disagreements"] == {"count": 1, "denominator": 1}
    assert summary["unsafe_disagreements"] == {"count": 0, "denominator": 1}
    assert summary["conservative_disagreements"] == {"count": 1, "denominator": 1}
    paired = summary["cost"]["paired"]
    assert paired["cases"] == {"count": 1, "denominator": 3}
    assert paired["candidate_total_wall_seconds"] == 7
    assert paired["reference_total_wall_seconds"] == 20
    assert summary["cost"]["reference"]["total_wall_seconds"] == 40


@pytest.mark.parametrize(("kwargs", "code"), [
    (dict(mutate_receipt=lambda r: r["tensile_patch"].update(relative_error=1e-4)), "native_tensile_patch_gate"),
    (dict(changes=(-0.0002, -0.0003, 0)), "reference_convergence_gate"),
])
def test_reference_quality_gates_withhold_row_instead_of_aborting(objects, kwargs, code):
    row, result = reference_row(objects, **kwargs)
    assert code in row["gate_failures"]
    assert row["interval_mm"] is None
    assert result["held_out"]["reference_gated"] == {"count": 1, "denominator": 1}


def test_failed_reference_attempt_is_gated_and_counted(objects):
    plan, data, lock, digest = frozen(objects)
    case = plan["cases"][-1]
    failed = attempt(objects, case, digest, "reference", plan["reference"], native_receipt_sha256=None,
                     status="failed", gate_failures=["native_mesh_failure"])
    result = run_report(objects, plan, data, lock, digest, {case["id"]: dict(reference=[failed])})
    row = result["results"][case["id"]]
    assert row["reference"] is None and row["reference_decision"] is None
    assert row["reference_attempts"][0]["gate_failures"] == ["native_mesh_failure"]
    summary = result["held_out"]
    assert summary["reference_gated"] == {"count": 1, "denominator": 1}
    assert summary["reference_evaluated"] == {"count": 0, "denominator": 3}
    assert summary["cost"]["reference"]["measured"] == {"count": 1, "denominator": 1}


# ---- Second review reproductions ------------------------------------------------------------


def _two_far_band_cases(p):
    # Separation sized for decision resolution: every compliant band case is decisive by construction.
    p.update(held_out_min_separation_mm=0.05)
    p["cases"][-3].update(thickness_mm=6.5)
    p["cases"][-2].update(thickness_mm=6.65)


@pytest.mark.parametrize("mutate", [
    # Predicted |delta - 0.5| ~ 0.011 mm > 2 * (allowance 0.003 + half-width 0.001).
    lambda p: p["cases"][-2].update(thickness_mm=6.61),
    lambda p: p["cases"][-3].update(thickness_mm=6.51),
    _two_far_band_cases,
])
def test_held_out_must_sample_near_threshold_zone_on_both_sides(objects, mutate):
    plan = fixture_plan(objects)
    mutate(plan)
    with pytest.raises(ValueError, match="near-threshold"):
        campaign.freeze(encode(plan), objects)


@pytest.mark.parametrize("band", [[6.2, 6.9], [6.5, 7.9], [6.01, 6.65]])
def test_transition_band_width_is_bounded(objects, band):
    plan = fixture_plan(objects)
    plan["transition_band_mm"] = band
    with pytest.raises(ValueError, match="transition band"):
        campaign.freeze(encode(plan), objects)


def test_near_threshold_predictions_for_fixture():
    zone = campaign.NEAR_THRESHOLD_FACTOR * (0.003 + 0.001)
    assert abs(campaign._predicted_mm(6.54) - 0.5) <= zone
    assert abs(campaign._predicted_mm(6.58) - 0.5) <= zone
    assert abs(campaign._predicted_mm(6.61) - 0.5) > zone
    assert campaign._predicted_mm(campaign.SCOUTED) == 0.5


@pytest.mark.parametrize(("estimate", "decision", "unsafe"), [
    (-0.2, "pass", 1), (0, "pass", 1), (-1e300, "pass", 1), (5.0, "fail", 0), (1e300, "fail", 0),
])
def test_out_of_range_candidate_estimate_is_scored_not_aborted(objects, estimate, decision, unsafe):
    plan, data, lock, digest = frozen(objects)
    case = plan["cases"][-1]
    receipt = native_receipt(objects, case, 0.51)
    reference = attempt(objects, case, digest, "reference", plan["reference"],
                        native_receipt_sha256=bind_native(objects, receipt))
    candidate = attempt(objects, case, digest, "candidate", plan["candidate"], estimate_mm=estimate)
    result = run_report(objects, plan, data, lock, digest,
                        {case["id"]: dict(candidate=[candidate], reference=[reference])})
    row = result["results"][case["id"]]
    assert row["candidate"]["gate_failures"] == []
    assert row["candidate"]["estimate_outside_admissible_range"] is True
    assert row["candidate_decision"] == decision
    assert row["reference_decision"] == "fail"
    assert row["interval_coverage"] == "miss"
    summary = result["held_out"]
    assert summary["interval_misses"] == {"count": 1, "denominator": 1}
    assert summary["unsafe_disagreements"] == {"count": unsafe, "denominator": 1}
    assert summary["candidate_outside_admissible_range"] == {"count": 1, "denominator": 1}


def test_in_range_candidate_estimate_is_not_flagged(objects):
    plan, data, lock, digest = frozen(objects)
    case = plan["cases"][-1]
    candidate = attempt(objects, case, digest, "candidate", plan["candidate"], estimate_mm=0.45)
    result = run_report(objects, plan, data, lock, digest, {case["id"]: dict(candidate=[candidate])})
    assert result["results"][case["id"]]["candidate"]["estimate_outside_admissible_range"] is False
    assert result["results"][case["id"]]["candidate"]["interval_mm"] == pytest.approx([0.447, 0.453])
    assert result["held_out"]["candidate_outside_admissible_range"] == {"count": 0, "denominator": 1}


@pytest.mark.parametrize("estimate", [True, "0.5", None])
def test_completed_candidate_still_needs_a_finite_number(objects, estimate):
    plan, data, lock, digest = frozen(objects)
    case = plan["cases"][-1]
    candidate = attempt(objects, case, digest, "candidate", plan["candidate"], estimate_mm=estimate)
    with pytest.raises(ValueError, match="candidate estimate"):
        run_report(objects, plan, data, lock, digest, {case["id"]: dict(candidate=[candidate])})


@pytest.mark.parametrize(("center", "gated"), [(0.499, True), (0.4995, False)])
def test_scouted_control_reference_must_reach_registered_lower_bound(objects, center, gated):
    # Ritz and nested C3D20 values are lower bounds on compliance; a reference interval wholly below
    # the registered independent bound falsifies ground truth at the scouted control.
    row, result = reference_row(objects, center=center, case_index=1)
    assert row["audit"]["registered_lower_bound_mm"] == campaign.REGISTERED_LOWER_BOUNDS_MM[campaign.SCOUTED]
    if gated:
        assert row["gate_failures"] == ["reference_below_registered_lower_bound"]
        assert row["interval_mm"] is None
        assert result["regression"]["reference_gated"] == {"count": 1, "denominator": 1}
    else:
        assert row["gate_failures"] == []
        assert row["interval_mm"] == pytest.approx([0.4985, 0.5005])


def test_lower_bound_is_not_applied_to_other_cases(objects):
    row, _ = reference_row(objects, center=0.49)
    assert row["audit"]["registered_lower_bound_mm"] is None
    assert row["gate_failures"] == []


def test_extraction_failure_at_one_level_leaves_convergence_unverified(objects):
    def corrupt(receipt):
        output = receipt["reference"][0]["nodal_output"]
        content = (objects / output["sha256"]).read_bytes()
        assert b"for set TIP" in content
        output["sha256"] = put(objects, content.replace(b"for set TIP", b"for set CLAMP", 1))

    row, _ = reference_row(objects, mutate_receipt=corrupt)
    assert "reference_extraction_failed:level0" in row["gate_failures"]
    assert "reference_convergence_unverified" in row["gate_failures"]
    assert row["interval_mm"] is None
    assert row["audit"]["convergence"] is None
    assert "error" in row["audit"]["levels"][0]
    assert [level["passed"] for level in row["audit"]["levels"]] == [False, True, True]


@pytest.mark.parametrize("mutate", [
    lambda r: r["reference"][0].pop("boundary_map"),
    lambda r: r["reference"][2]["boundary_map"]["load"].pop("facet_count"),
    lambda r: r["geometry"]["boundaries"].pop("load"),
    lambda r: r["geometry"].pop("bounds_mm"),
    lambda r: r["reference"][1]["equilibrium"].pop("clamp_force_n"),
    lambda r: r["reference"][1]["equilibrium"].update(relative_force_residual="0"),
    lambda r: r["reference"][1].update(node_count=12.0),
])
def test_malformed_receipt_structure_rejects_ledger(objects, mutate):
    with pytest.raises(ValueError, match="structure"):
        reference_row(objects, mutate_receipt=mutate)


def test_freeze_source_hash_ignores_checkout_line_endings(tmp_path, monkeypatch):
    source = campaign.Path(campaign.__file__).read_bytes().replace(b"\r\n", b"\n")
    lf, crlf = tmp_path / "lf.py", tmp_path / "crlf.py"
    lf.write_bytes(source)
    crlf.write_bytes(source.replace(b"\n", b"\r\n"))
    seals = []
    for path in (lf, crlf):
        monkeypatch.setattr(campaign, "__file__", str(path))
        seals.append(json.loads(campaign._seal(b"{}")))
    assert seals[0] == seals[1]
    assert seals[0]["campaign_source_sha256"] == sha256(source).hexdigest()


def test_deeply_nested_json_is_rejected_as_input(objects, capsys):
    with pytest.raises(ValueError, match="nesting"):
        campaign._json(b"[" * 100000 + b"]" * 100000)
    path = objects.parent / "plan.json"
    path.write_bytes(b"[" * 100000 + b"]" * 100000)
    assert campaign.main(["freeze", str(path), "--objects", str(objects),
                          "--output", str(objects.parent / "lock.json")]) == 2
