import copy
import pytest


def test_shifted_step_reconstruction(tmp_path):
    import cadquery as cq
    from tools.wide_beam_fea import replay, field_audit

    step = tmp_path / "shift.step"
    solid = (
        cq.Workplane("XY")
        .box(100, 20.0000005, 7.9999999, centered=False)
        .translate((6e-7, 6e-7, 6e-7))
    )
    cq.exporters.export(solid, str(step))
    out = tmp_path / "out"
    record = replay.run(step, out)
    assert record["status"] == "pass", record.get("reason")
    g = record["geometry"]
    assert min(g["bounds_mm"][:3]) > 5.9e-7 and g["dimensions_mm"][1] > 20.0000004
    assert field_audit.reconstruct(out, record)["measurement"]["status"] == "pass"
    for path, reason in [
        (("geometry", "boundaries", "support", "area_mm2"), "candidate area"),
        (("geometry", "boundaries", "load", "area_mm2"), "candidate area"),
        (("geometry", "dimensions_mm", 1), "candidate dimensions"),
        (("geometry", "bounds_mm", 0), "mesh differs"),
        (("measurement", "signed_margin_mm"), "measurement mismatch"),
        (("primary", 0, "mean_tip_displacement_mm"), "primary field mismatch"),
        (("tensile_patch", "geometry", "bounds_mm", 1), "bounds"),
    ]:
        bad = copy.deepcopy(record)
        if path[0] == "tensile_patch":
            bad["tensile_patch"]["geometry"] = copy.deepcopy(g)
        target = bad
        for k in path[:-1]:
            target = target[k]
        target[path[-1]] += 1 if path[-1] == "area_mm2" else 5e-8
        del bad["receipt_sha256"]
        bad["receipt_sha256"] = replay.document_sha256(bad)
        with pytest.raises(ValueError, match=reason):
            field_audit.reconstruct(out, bad)
