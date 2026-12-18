"""Property-based tests for Mirum's B-rep geometry (cad_utils builders + certify_geometry).

Each test states a rule that must hold for every valid input, and Hypothesis
generates inputs that try to break it. Like test_geometry_ocp_backend.py these
need CadQuery/OCP: a missing kernel is a failure, not a skip.

Invariants (see the PR description for why each should hold):

1. Closed 2-manifold: in every solid, each real edge is used exactly twice by
   faces, once in each direction (FORWARD + REVERSED). No dangling or
   non-manifold edges, and the face adjacency graph of each shell is connected.
2. Euler-Poincare: V - E + F - (L - F) = 2 (S - G), where L counts face loops,
   S shells and G the genus (number of through-holes). Builders with a known
   number of holes must produce exactly that genus.
3. Closed-form volumes: prisms, tubes, hex nuts, flanged housings and
   chamfered rings (Pappus's theorem) match their formulas.
4. Rigid motions and mirroring keep volume, area, topology and validity.
5. Booleans obey inclusion-exclusion: |A u B| + |A n B| = |A| + |B| and
   |A - B| = |A| - |A n B|.
6. Determinism: the same parameters build the same geometry twice.
7. Symmetry: a gear with Z teeth has its centre of mass on the axis and an
   isotropic in-plane inertia tensor.
8. certify_geometry agrees with the kernel: valid builder output passes after a
   STEP round trip, and removing one face of a box leaves exactly that face's
   edges free and fails certification.
"""
from __future__ import annotations

import math
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

import cadquery as cq
import pytest
from hypothesis import HealthCheck, assume, given, note, settings
from hypothesis import strategies as st
from OCP.BRep import BRep_Tool
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.TopAbs import (
    TopAbs_EDGE, TopAbs_FACE, TopAbs_FORWARD, TopAbs_REVERSED, TopAbs_SHELL,
    TopAbs_VERTEX, TopAbs_WIRE,
)
from OCP.TopExp import TopExp, TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.TopTools import TopTools_IndexedMapOfShape

import cad_utils
from verification import geometry

# database=None: the offline gate's working directory is read-only.
# derandomize=True: the gate must be reproducible. Set
# MIRUM_HYPOTHESIS_EXAMPLES higher locally to explore more inputs.
_EXAMPLES = int(os.environ.get("MIRUM_HYPOTHESIS_EXAMPLES", "25"))
PROPERTY = settings(max_examples=_EXAMPLES, deadline=None, database=None, derandomize=True,
                    suppress_health_check=[HealthCheck.too_slow, HealthCheck.filter_too_much])

REL = 1e-6


# ---------------------------------------------------------------------------
# Topology helpers (pure OCP so the checks don't depend on CadQuery wrappers)
# ---------------------------------------------------------------------------

def _map(shape, kind) -> TopTools_IndexedMapOfShape:
    m = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, kind, m)
    return m


def _explore(shape, kind):
    exp = TopExp_Explorer(shape, kind)
    while exp.More():
        yield exp.Current()
        exp.Next()


@dataclass(frozen=True)
class Topology:
    vertices: int
    edges: int          # real edges (degenerated pole edges excluded)
    faces: int
    loops: int          # wires bounding faces, summed over faces
    shells: int
    bad_edges: tuple    # (edge index, forward uses, reversed uses, other uses)
    face_components: int

    @property
    def euler(self) -> int:
        return self.vertices - self.edges + self.faces - (self.loops - self.faces)

    @property
    def genus(self) -> float:
        return (2 * self.shells - self.euler) / 2


def topology(solid) -> Topology:
    """Count cells of one solid and check every edge has one FORWARD and one REVERSED use."""
    s = solid.wrapped if hasattr(solid, "wrapped") else solid
    edge_map = _map(s, TopAbs_EDGE)
    degenerate = {i for i in range(1, edge_map.Extent() + 1)
                  if BRep_Tool.Degenerated_s(TopoDS.Edge_s(edge_map.FindKey(i)))}
    face_map = _map(s, TopAbs_FACE)

    uses = {i: [0, 0, 0] for i in range(1, edge_map.Extent() + 1) if i not in degenerate}
    for occurrence in _explore(s, TopAbs_EDGE):   # orientation composed down the tree
        i = edge_map.FindIndex(occurrence)
        if i in degenerate:
            continue
        o = occurrence.Orientation()
        uses[i][0 if o == TopAbs_FORWARD else 1 if o == TopAbs_REVERSED else 2] += 1
    bad = tuple((i, *u) for i, u in uses.items() if u != [1, 1, 0])

    # Face adjacency graph: faces are nodes, a shared edge is an arc. Union-find.
    parent = list(range(face_map.Extent() + 1))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    first_face_of_edge: dict[int, int] = {}
    loops = 0
    for fi in range(1, face_map.Extent() + 1):
        face = face_map.FindKey(fi)
        loops += _map(face, TopAbs_WIRE).Extent()
        for e in _explore(face, TopAbs_EDGE):
            ei = edge_map.FindIndex(e)
            if ei in first_face_of_edge:
                parent[find(fi)] = find(first_face_of_edge[ei])
            else:
                first_face_of_edge[ei] = fi
    components = len({find(fi) for fi in range(1, face_map.Extent() + 1)})

    return Topology(
        vertices=_map(s, TopAbs_VERTEX).Extent(),
        edges=edge_map.Extent() - len(degenerate),
        faces=face_map.Extent(),
        loops=loops,
        shells=_map(s, TopAbs_SHELL).Extent(),
        bad_edges=bad,
        face_components=components,
    )


def single_solid(obj) -> cq.Solid:
    shape = obj.val() if isinstance(obj, cq.Workplane) else obj
    solids = shape.Solids()
    assert len(solids) == 1, f"expected exactly one solid, got {len(solids)}"
    return solids[0]


def assert_closed_manifold(solid, genus=None) -> Topology:
    assert solid.isValid(), "BRepCheck_Analyzer reports an invalid shape"
    topo = topology(solid)
    assert topo.bad_edges == (), f"edges not used exactly once each way: {topo.bad_edges[:5]} ({topo})"
    assert topo.face_components == topo.shells, f"face adjacency graph is disconnected ({topo})"
    assert topo.euler % 2 == 0, f"odd Euler characteristic ({topo})"
    if genus is not None:
        assert topo.genus == genus, f"genus {topo.genus}, expected {genus} ({topo})"
    assert solid.Volume() > 0
    return topo


def mass_props(shape):
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape.wrapped, props)
    return props


def outline_area(wire, n=2000):
    """Area enclosed by a closed planar wire in XY, by the shoelace formula over dense
    samples of its edges. Independent of the kernel's surface and volume integration."""
    pts = []
    for edge in wire.Edges():
        seg = [edge.positionAt(i / n) for i in range(n + 1)]
        if pts and (seg[0] - pts[-1]).Length > (seg[-1] - pts[-1]).Length:
            seg.reverse()
        pts.extend(seg[1:] if pts else seg)
    twice = sum(a.x * b.y - b.x * a.y for a, b in zip(pts, pts[1:] + pts[:1]))
    return abs(twice) / 2


def precise_volume(shape, eps=1e-7):
    """Volume by adaptive integration to relative error eps.

    Shape.Volume() (and certify_geometry) use OCCT's fixed-order integration,
    which is exact for planes and quadrics but can be about 1% low on thin
    B-spline faces such as a NACA 0001 section.
    """
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape.wrapped, props, eps)
    return props.Mass()


def certify(shape) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        path = str(Path(tmp) / "part.step")
        cq.exporters.export(shape, path)
        return geometry.certify_geometry(path)


def approx(expected):
    return pytest.approx(expected, rel=REL, abs=1e-9)


# ---------------------------------------------------------------------------
# Strategies: valid parameters for each builder, with known genus / volume
# ---------------------------------------------------------------------------

def dim(lo, hi):
    return st.floats(min_value=lo, max_value=hi, allow_nan=False, allow_infinity=False)


@st.composite
def spacers(draw):
    od = draw(dim(4, 80))
    idia = od * draw(dim(0.1, 0.9))
    length = draw(dim(1, 60))
    r_out, r_in = od / 2, idia / 2
    chamfer = draw(st.one_of(st.just(0.0), dim(0.05, 0.4)).map(
        lambda f: f * min(r_out - r_in, length)))
    assume(chamfer == 0 or chamfer >= 0.02)
    # Pappus: each 45-degree chamfer removes a c^2/2 triangle swept round its centroid circle.
    volume = math.pi * (r_out ** 2 - r_in ** 2) * length - 2 * math.pi * chamfer ** 2 * (r_out + r_in)
    return dict(OD=od, ID=idia, length=length, chamfer=chamfer), 1, volume


@st.composite
def shafts(draw):
    d = draw(dim(2, 80))
    length = draw(dim(1, 120))
    r = d / 2
    chamfer = draw(st.one_of(st.just(0.0), dim(0.05, 0.4)).map(lambda f: f * min(r, length)))
    assume(chamfer == 0 or chamfer >= 0.02)
    volume = math.pi * r * r * length - 2 * math.pi * chamfer ** 2 * (r - chamfer / 3)
    return dict(diameter=d, length=length, chamfer_end=chamfer), 0, volume


@st.composite
def nuts(draw):
    d = draw(dim(3, 30))
    pitch = draw(dim(0.25, 0.6 * d / 1.0825))
    representation = draw(st.sampled_from(["preview", "envelope"]))
    bore = d if representation == "envelope" else d - 1.0825 * pitch
    af = draw(st.one_of(st.none(), dim(1.05, 2.5).map(lambda f: f * bore)))
    height = draw(st.one_of(st.none(), dim(0.2, 2.0).map(lambda f: f * d)))
    kwargs = dict(nominal_diameter=d, pitch=pitch, width_across_flats=af, height=height,
                  representation=representation)
    af_eff, h_eff = cad_utils._ISO_HEX_NUT_DIMS.get(d, (1.5 * d, 0.8 * d))
    af_eff = af if af is not None else af_eff
    h_eff = height if height is not None else h_eff
    assume(bore < af_eff * 0.98)
    volume = (math.sqrt(3) / 2 * af_eff ** 2 - math.pi * bore ** 2 / 4) * h_eff
    return kwargs, 1, volume


@st.composite
def flanged_housings(draw):
    idia = draw(dim(2, 40))
    od = idia * draw(dim(1.2, 2.0))
    n = draw(st.integers(min_value=0, max_value=8))
    hole = draw(dim(1, 8))
    # Holes sit in the free flange ring, clear of the body and of each other.
    r_bolt = od / 2 + hole / 2 + draw(dim(0.5, 5))
    flange_od = 2 * (r_bolt + hole / 2 + draw(dim(0.5, 5)))
    if n >= 2:
        assume(2 * r_bolt * math.sin(math.pi / n) > hole + 0.5)
    height = draw(dim(2, 40))
    ft = draw(dim(1, 10))
    kwargs = dict(OD=od, ID=idia, height=height, flange_OD=flange_od, flange_thickness=ft,
                  bolt_circle_diameter=2 * r_bolt, n_bolt_holes=n, bolt_hole_diameter=hole)
    volume = (math.pi / 4 * ((flange_od ** 2 - idia ** 2) * ft + (od ** 2 - idia ** 2) * height)
              - n * math.pi * hole ** 2 / 4 * ft)
    return kwargs, 1 + n, volume


@st.composite
def gears(draw):
    z = draw(st.integers(min_value=6, max_value=60))
    module = draw(dim(1.0, 5.0))
    pa = draw(dim(14.5, 25.0))
    thickness = draw(dim(1, 30))
    root_d = 2 * max(z * module / 2 - 1.25 * module, 0.5)
    bore = draw(st.one_of(st.just(0.0), dim(0.1, 0.8).map(lambda f: f * root_d)))
    kwargs = dict(num_teeth=z, module=module, pressure_angle_deg=pa, thickness=thickness,
                  bore_diameter=bore)
    return kwargs, 1 if bore > 0 else 0, None


@st.composite
def naca_codes(draw):
    m = draw(st.integers(0, 9))
    p = draw(st.integers(0, 9))
    t = draw(st.integers(1, 40))
    return f"{m}{p}{t:02d}"


BUILDERS = {
    "spacer": (cad_utils.make_spacer, spacers()),
    "shaft": (cad_utils.make_shaft, shafts()),
    "hex_nut": (cad_utils.make_hex_nut, nuts()),
    "flanged_housing": (cad_utils.make_flanged_housing, flanged_housings()),
    "gear": (cad_utils.make_involute_spur_gear, gears()),
}


def build(name, kwargs):
    note(f"{name}({kwargs})")
    return single_solid(BUILDERS[name][0](**kwargs))


# ---------------------------------------------------------------------------
# 1-3. Builders give closed manifold solids with the right genus and volume
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("name", sorted(BUILDERS))
def test_builder_output_is_closed_manifold_with_expected_genus_and_volume(name):
    @PROPERTY
    @given(case=BUILDERS[name][1])
    def check(case):
        kwargs, genus, volume = case
        solid = build(name, kwargs)
        assert_closed_manifold(solid, genus)
        if volume is not None:
            assert solid.Volume() == approx(volume)

    check()


@PROPERTY
@given(code=naca_codes(), chord=dim(20, 400), span=dim(10, 800))
def test_naca_airfoil_is_closed_manifold_prism(code, chord, span):
    solid = single_solid(cad_utils.make_naca_airfoil(code, chord, span))
    assert_closed_manifold(solid, genus=0)
    bb = solid.BoundingBox()
    assert bb.zlen == pytest.approx(span, rel=1e-6)
    if code[0] == "0" or code[1] == "0":   # symmetric section: area = 0.68088 t c^2
        # (camber offsets the leading edge slightly ahead of x = 0, so only check here)
        assert bb.xlen == pytest.approx(chord, rel=1e-2)
        t = int(code[2:]) / 100
        # Measure the outline itself, not the kernel's volume integral (see the xfail below).
        area = outline_area(cad_utils.make_naca_wire(code, chord))
        assert area == pytest.approx(0.6808833 * t * chord ** 2, rel=1e-2)


@PROPERTY
@given(case=gears(), k=dim(0.5, 3.0))
def test_gear_volume_scales_with_the_cube_of_size(case, k):
    """Every radius is proportional to the module, so scaling module, face width
    and bore by k scales the volume by k^3 (the root-radius clamp stays inactive
    because module >= 1 and Z >= 6)."""
    kwargs, _, _ = case
    big = dict(kwargs, module=kwargs["module"] * k, thickness=kwargs["thickness"] * k,
               bore_diameter=kwargs["bore_diameter"] * k)
    assert build("gear", big).Volume() == pytest.approx(k ** 3 * build("gear", kwargs).Volume(), rel=1e-6)


@PROPERTY
@given(case=gears())
def test_gear_symmetry(case):
    """Z-fold rotational symmetry puts the centre of mass on the axis and makes the
    in-plane inertia tensor isotropic (Ixx = Iyy, Ixy = 0) for Z >= 3."""
    kwargs, _, _ = case
    solid = build("gear", kwargs)
    props = mass_props(solid)
    com, inertia = props.CentreOfMass(), props.MatrixOfInertia()
    scale = kwargs["num_teeth"] * kwargs["module"]
    assert abs(com.X()) < 1e-7 * scale and abs(com.Y()) < 1e-7 * scale
    assert abs(com.Z()) < 1e-7 * scale        # builder centres the face width on z = 0
    ixx, iyy, ixy = inertia.Value(1, 1), inertia.Value(2, 2), inertia.Value(1, 2)
    assert ixx == pytest.approx(iyy, rel=1e-6)
    assert abs(ixy) < 1e-6 * ixx


def test_bearing_housing_is_a_closed_cup():
    solid = single_solid(cad_utils.make_bearing_housing(22, 7, 30, 20, 2))
    assert_closed_manifold(solid, genus=0)


# ---------------------------------------------------------------------------
# Known bugs, kept as minimal failing examples
# ---------------------------------------------------------------------------

def test_shaft_keyway_depth_matches_request():
    """Regression: the keyway used to be cut twice as deep as keyway_depth."""
    d, length, width, depth = 20.0, 50.0, 6.0, 3.0
    shaft = single_solid(cad_utils.make_shaft(d, length, keyway_width=width, keyway_depth=depth,
                                              chamfer_end=0))
    removed = cq.Solid.makeCylinder(d / 2, length).cut(shaft)
    assert removed.BoundingBox().ymin == pytest.approx(d / 2 - depth, abs=1e-6)


@PROPERTY
@given(r=dim(3, 40), width_frac=dim(0.1, 0.8), depth_frac=dim(0.0, 1.0), length=dim(1, 80))
def test_shaft_keyway_volume(r, width_frac, depth_frac, length):
    a = r * width_frac
    d_min = r - math.sqrt(r * r - a * a) + 0.05 * r
    assume(d_min < 0.9 * r)
    depth = d_min + depth_frac * (0.9 * r - d_min)
    # Removed cross-section: circle cap above the floor y = r - depth over |x| <= a.
    removed = a * math.sqrt(r * r - a * a) + r * r * math.asin(a / r) - 2 * a * (r - depth)
    shaft = single_solid(cad_utils.make_shaft(2 * r, length, keyway_width=2 * a, keyway_depth=depth,
                                              chamfer_end=0))
    assert_closed_manifold(shaft, genus=0)
    assert shaft.Volume() == approx((math.pi * r * r - removed) * length)


def test_shaft_rejects_keyway_deeper_than_the_shaft():
    with pytest.raises(ValueError, match="keyway_depth"):
        cad_utils.make_shaft(10.0, 20.0, keyway_width=3.0, keyway_depth=10.0)


@PROPERTY
@given(bore=dim(5, 120), wall_frac=dim(0.05, 0.6), width=dim(2, 60), lip=dim(0.5, 10),
       spare_frac=dim(0.0, 1.0))
def test_bearing_housing_bore_depth_matches_bearing_width(bore, wall_frac, width, lip, spare_frac):
    """Regression: the bore used to ignore bearing_width and always run
    housing_length - lip_thickness deep. The bore is bearing_width deep from the open
    end, so the cup's volume is the cylinder minus that bore, whatever the lip."""
    housing_od = bore * (1 + wall_frac)
    housing_length = width + lip + spare_frac * width
    solid = single_solid(cad_utils.make_bearing_housing(bore, width, housing_od, housing_length,
                                                        lip_thickness=lip))
    assert_closed_manifold(solid, genus=0)
    expected = math.pi / 4 * (housing_od ** 2 * housing_length - bore ** 2 * width)
    assert solid.Volume() == approx(expected)
    bb = solid.BoundingBox()
    assert bb.zmin == pytest.approx(0, abs=1e-6) and bb.zmax == pytest.approx(housing_length)


def test_bearing_housing_accepts_an_exact_fit_despite_rounding():
    """Regression: Hypothesis found width=2, lip=2.00001, housing_length=width+lip, where
    housing_length - lip rounds to just under width and the exact fit was rejected."""
    width, lip = 2.0, 2.00001
    housing_length = width + lip
    assert housing_length - lip < width  # the rounding this guards against
    solid = single_solid(cad_utils.make_bearing_housing(5.0, width, 7.5, housing_length,
                                                        lip_thickness=lip))
    assert_closed_manifold(solid, genus=0)
    bb = solid.BoundingBox()
    assert bb.zmax == pytest.approx(housing_length)


def test_bearing_housing_still_rejects_a_bearing_just_past_the_tolerance():
    with pytest.raises(ValueError, match="bearing_width"):
        cad_utils.make_bearing_housing(5.0, 2.0 + 1e-6, 7.5, 4.0, lip_thickness=2.0)


def test_bearing_housing_rejects_a_bearing_that_does_not_fit_above_the_lip():
    with pytest.raises(ValueError, match="bearing_width"):
        cad_utils.make_bearing_housing(22.0, 19.0, 30.0, 20.0, lip_thickness=2.0)


@pytest.mark.xfail(strict=True, reason=(
    "OCCT's volume integral is not reliable on this thin B-spline prism. For NACA 0001 "
    "(chord 20, span 10) the default and the adaptive settings give 26.87 and 25.70 mm^3 for "
    "the same solid, so at least one is off by 2% or more; the NACA formula gives 27.24. "
    "Anything that reads an airfoil's volume from the kernel inherits this error."))
def test_kernel_volume_of_thin_naca_section_matches_formula():
    chord, span = 20.0, 10.0
    solid = single_solid(cad_utils.make_naca_airfoil("0001", chord, span))
    assert precise_volume(solid) == pytest.approx(0.6808833 * 0.01 * chord ** 2 * span, rel=1e-2)


# ---------------------------------------------------------------------------
# 4. Rigid motions and mirroring
# ---------------------------------------------------------------------------

motion = st.tuples(
    st.tuples(dim(-500, 500), dim(-500, 500), dim(-500, 500)),       # translation
    st.tuples(dim(-1, 1), dim(-1, 1), dim(-1, 1)).filter(lambda v: math.hypot(*v) > 0.1),  # axis
    dim(-360, 360),                                                  # angle (degrees)
    st.sampled_from([None, "XY", "YZ", "XZ"]),                       # optional mirror
)


@PROPERTY
@given(name=st.sampled_from(["spacer", "hex_nut", "flanged_housing", "gear"]), data=st.data(),
       move=motion)
def test_rigid_motion_and_mirror_preserve_everything(name, data, move):
    kwargs, genus, _ = data.draw(BUILDERS[name][1])
    solid = build(name, kwargs)
    (tx, ty, tz), axis, angle, mirror = move
    moved = solid.rotate(cq.Vector(0, 0, 0), cq.Vector(*axis), angle).translate(cq.Vector(tx, ty, tz))
    if mirror:
        moved = moved.mirror(mirror)
    before, after = topology(solid), topology(moved)
    assert_closed_manifold(moved, genus)
    assert after == before
    assert moved.Volume() == approx(solid.Volume())
    assert moved.Area() == approx(solid.Area())


# ---------------------------------------------------------------------------
# 5. Booleans: inclusion-exclusion
# ---------------------------------------------------------------------------

@st.composite
def overlapping_boxes(draw):
    a = [draw(dim(1, 50)) for _ in range(3)]
    b = [draw(dim(1, 50)) for _ in range(3)]
    # Offset B so the boxes overlap with positive measure on every axis.
    off = [-bi + draw(dim(0.05, 0.95)) * (ai + bi) for ai, bi in zip(a, b)]
    angle = draw(st.one_of(st.just(0.0), dim(-45, 45)))
    box_a = cq.Solid.makeBox(*a)
    box_b = cq.Solid.makeBox(*b, pnt=cq.Vector(*off))
    if angle:
        centre = cq.Vector(off[0] + b[0] / 2, off[1] + b[1] / 2, 0)
        box_b = box_b.rotate(centre, centre + cq.Vector(0, 0, 1), angle)
    return box_a, box_b


@PROPERTY
@given(boxes=overlapping_boxes())
def test_booleans_obey_inclusion_exclusion(boxes):
    a, b = boxes
    union, inter, diff = a.fuse(b), a.intersect(b), a.cut(b)
    va, vb, vu, vi, vd = (s.Volume() for s in (a, b, union, inter, diff))
    note(f"|A|={va} |B|={vb} |AuB|={vu} |AnB|={vi} |A-B|={vd}")
    scale = va + vb
    assert vu + vi == pytest.approx(va + vb, rel=1e-6, abs=1e-9 * scale)
    assert vd == pytest.approx(va - vi, rel=1e-6, abs=1e-9 * scale)
    assert max(va, vb) <= vu * (1 + 1e-9) and vi <= min(va, vb) * (1 + 1e-9)
    for result in (union, inter, diff):
        for solid in result.Solids():
            assert_closed_manifold(solid)


# ---------------------------------------------------------------------------
# 6. Determinism
# ---------------------------------------------------------------------------

def fingerprint(solid):
    bb = solid.BoundingBox()
    c = solid.Center()
    return (topology(solid), solid.Volume(), solid.Area(), (c.x, c.y, c.z),
            (bb.xmin, bb.ymin, bb.zmin, bb.xmax, bb.ymax, bb.zmax))


@PROPERTY
@given(name=st.sampled_from(sorted(BUILDERS)), data=st.data())
def test_same_parameters_build_identical_geometry(name, data):
    kwargs, _, _ = data.draw(BUILDERS[name][1])
    assert fingerprint(build(name, kwargs)) == fingerprint(build(name, kwargs))


# ---------------------------------------------------------------------------
# 8. certify_geometry agrees with the kernel
# ---------------------------------------------------------------------------

@PROPERTY
@given(name=st.sampled_from(sorted(BUILDERS)), data=st.data(),
       shift=st.tuples(dim(-1000, 1000), dim(-1000, 1000), dim(-1000, 1000)))
def test_certify_geometry_accepts_builder_output_anywhere(name, data, shift):
    kwargs, _, _ = data.draw(BUILDERS[name][1])
    solid = build(name, kwargs)
    here, there = certify(solid), certify(solid.translate(cq.Vector(*shift)))
    for cert in (here, there):
        assert cert["passed"] is True, cert["failures"]
        assert cert["volume_mm3"] == pytest.approx(solid.Volume(), rel=1e-6)
        assert cert["surface_area_mm2"] == pytest.approx(solid.Area(), rel=1e-6)
    assert there["bounding_box"] == pytest.approx(here["bounding_box"], rel=1e-6, abs=1e-5)


@PROPERTY
@given(size=st.tuples(dim(1, 100), dim(1, 100), dim(1, 100)), k=st.integers(0, 5))
def test_removing_one_face_frees_exactly_its_edges(size, k):
    box = cq.Solid.makeBox(*size)
    faces = box.Faces()
    shell = cq.Shell.makeShell(faces[:k] + faces[k + 1:])
    topo = topology(shell)
    assert len(topo.bad_edges) == len(faces[k].Edges()) == 4
    assert all(f + r == 1 and other == 0 for _, f, r, other in topo.bad_edges)
    cert = certify(shell)
    assert cert["passed"] is False and cert["checks"]["is_solid"] is False
