import pytest


def test_product_requires_field_audit():
    from engineering.program.adapters.wide_beam import _stage_argv

    assert (
        _stage_argv("python", "verify", ["a", "b", "--artifacts", "c"])[2]
        == "tools.wide_beam_fea.field_audit"
    )
    assert _stage_argv("python", "score", [])[2] == "cad_evaluations.wide_beam"


@pytest.mark.parametrize(
    "mutation",
    [
        "none",
        "u",
        "load",
        "node",
        "clamp",
        "residual",
        "nan",
        "interior",
        "brick",
        "map",
    ],
)
def test_native_q2_field(tmp_path, mutation):
    import numpy as np
    from tools.wide_beam_fea import primary, replay, field_audit

    step = tmp_path / "candidate.step"
    replay.make_fixture(step, 8)
    path = tmp_path / "primary-0.npz"
    grid = (5, 1, 1)
    result = primary.solve(replay.geometry_from_step(step), grid, path)
    with np.load(path) as data:
        arr = dict(data)
    if mutation == "none":
        assert (
            field_audit.check_q2(arr, grid, 8, result["mean_tip_displacement_mm"])[
                "mean_mm"
            ]
            > 0
        )
        return
    if mutation == "interior":
        arr["displacements"][np.flatnonzero(arr["dof_locations"][0] == 10)[0]] += 0.001
    if mutation == "brick":
        arr["bricks"][0, 0] = arr["bricks"][1, 0]
    if mutation == "map":
        arr["element_dofs"][24, 0] += 3
    if mutation == "u":
        arr["displacements"][arr["tip_dofs"][-1]] += 1
    if mutation == "load":
        arr["forces"][0] += 1
    if mutation == "node":
        arr["dof_locations"][0, 0] += 1
    if mutation == "clamp":
        arr["clamp_dofs"][0] = -1
    if mutation == "residual":
        arr["residual"][0] += 1
    if mutation == "nan":
        arr["forces"][0] = np.nan
    with pytest.raises(ValueError):
        field_audit.check_q2(arr, grid, 8, result["mean_tip_displacement_mm"])


def test_tensile_raw(tmp_path):
    from tools.wide_beam_fea import replay, reference, field_audit

    step = tmp_path / "candidate.step"
    replay.make_fixture(step, 8)
    reference.solve(
        step,
        replay.geometry_from_step(step),
        (10, 3, 1),
        tmp_path / "tensile-patch.inp",
        tensile=True,
    )
    deck, mesh, data = [
        (tmp_path / ("tensile-patch" + s)).read_bytes()
        for s in (".inp", "-mesh.inp", ".dat")
    ]
    assert field_audit.tensile(deck, mesh, data) == pytest.approx(
        5000 / 11200000, rel=1e-5
    )
    for bad, output in [
        (deck.replace(b"5,1,-", b"5,3,-"), data),
        (deck, data.replace(b"1.388889E+00", b"9.388889E+00")),
        (deck.replace(b"70000.0,0.0", b"70000.0,0.3"), data),
        (deck, data.replace(b"4.464286E-04", b"9.464286E-04")),
        (deck, data[:50]),
    ]:
        with pytest.raises(ValueError):
            field_audit.tensile(bad, mesh, output)
    with pytest.raises(ValueError):
        field_audit.tensile(deck, mesh[:100], data)


def test_translated_mesh_and_swapped_triples(tmp_path):
    import numpy as np
    from tools.wide_beam_fea import replay, primary, field_audit

    step = tmp_path / "candidate.step"
    replay.make_fixture(step, 8)
    path = tmp_path / "field.npz"
    grid = (5, 1, 1)
    result = primary.solve(replay.geometry_from_step(step), grid, path)
    mean = result["mean_tip_displacement_mm"]
    with np.load(path) as f:
        arr = dict(f)
    for key in ("vertices", "dof_locations"):
        arr[key][0] += 5e-7
    field_audit.check_q2(arr, grid, 8, mean)
    with pytest.raises(ValueError):
        field_audit.check_q2(arr, grid, 8, mean, bounds=[0, 0, 0, 100, 20, 8])
    ids = arr["element_dofs"][:, 0].reshape(-1, 3)
    ids[[8, 9]] = ids[[9, 8]]
    with pytest.raises(ValueError, match="element order"):
        field_audit.check_q2(arr, grid, 8, mean)


def test_measurement_rejects_same_verdict_wrong_numbers():
    from tools.wide_beam_fea import field_audit as audit

    actual = dict(
        status="pass", signed_margin_mm=0.1, displacement_interval_mm=[0.399, 0.401]
    )
    audit.compare_measurement(actual, actual)
    for update in [
        dict(status="fail"),
        dict(signed_margin_mm=0.11),
        dict(signed_margin_mm=True),
        dict(displacement_interval_mm=[0.399, 0.402]),
        dict(displacement_interval_mm=[0.399]),
        dict(signed_margin_mm=float("nan")),
    ]:
        with pytest.raises(ValueError):
            audit.compare_measurement(actual, dict(actual, **update))
