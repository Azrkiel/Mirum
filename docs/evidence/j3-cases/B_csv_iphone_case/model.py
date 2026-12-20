import cadquery as cq

material = "TPU, Shore 95A"
nominal_phone_size = (71.374, 149.606, 7.874)
fabrication_release = False
interface = None

interface_format = """
With interface = None, result is a fit-envelope preview only. Its corner
radius is a placeholder, and it has no device-specific openings or buttons.
Set fabrication_release = True to reject preview geometry.

For a device-specific model, replace interface with a dictionary populated
from a checked iPhone 17 drawing or measurements of the intended device.
Use millimeters in a phone-centered frame: X right as viewed from the
screen, Y toward the top, and Z toward the screen.

verified_source: drawing revision or measured-device record
phone_size: (width, height, depth); depth excludes the camera protrusion
body_sections: ordered (z, width, height, corner_radius) samples of the bare
    body, from z = -depth/2 at the rear to z = depth/2 at the screen.
    Include stations wherever the edge profile changes.
active_display: (x, y, width, height, radius) enclosing the active display
camera: (x, y, width, height, radius) enclosing the full rear camera module,
    including the lenses, flash, and adjacent sensors, before clearance
usb_overmold: (x, z, width, height, radius) of the intended connector's
    insertion envelope, centered at the verified receptacle centerline,
    before clearance
microphone, speaker: nonempty lists of (x, z, width, height, radius)
    reliefs enclosing the corresponding bottom openings
camera_control: (y, z, length, height, radius) open relief on +X, sized for
    both touch and press access, not just the control's exposed face
buttons: dictionary with action, volume_up, volume_down, and side entries.
    Each entry has flexure and boss profiles (y, z, length, height, radius),
    signed rest_x, and a positive rest_gap. Set rest_x to the most outward
    installed position of the unpressed phone across the boss footprint.
Verify installed fit, cable insertion, and control travel on the intended
phone before releasing the part for fabrication.
"""

rear_wall = 1.4
perimeter_wall = 1.5
cavity_clearance = 0.25
lip_rise = 0.8
lip_projection = 0.4
flexure_web = 0.6
outer_offset = cavity_clearance + perimeter_wall
eps = 0.01
volume_tol = 1e-5


def rounded_wire(wp, profile):
    u, v, width, height, r = map(float, profile)
    if not (0 < r < min(width, height) / 2):
        raise ValueError("A rounded profile needs positive dimensions and 0 < radius < half its shorter side.")

    left, right = u - width / 2, u + width / 2
    bottom, top = v - height / 2, v + height / 2
    d = r / (2.0 ** 0.5)
    return (
        wp.moveTo(left + r, bottom)
        .lineTo(right - r, bottom)
        .threePointArc((right - r + d, bottom + r - d), (right, bottom + r))
        .lineTo(right, top - r)
        .threePointArc((right - r + d, top - r + d), (right - r, top))
        .lineTo(left + r, top)
        .threePointArc((left + r - d, top - r + d), (left, top - r))
        .lineTo(left, bottom + r)
        .threePointArc((left + r - d, bottom + r - d), (left + r, bottom))
        .close()
    )


def offset_profile(profile, offset):
    u, v, width, height, r = map(float, profile)
    return (u, v, width + 2 * offset, height + 2 * offset, r + offset)


def prism(plane, profile, distance):
    if distance <= 0:
        raise ValueError("Extrusion distance must be positive.")
    return rounded_wire(cq.Workplane(plane), profile).extrude(distance)


def xy_plane(z):
    return cq.Plane(origin=(0, 0, z), xDir=(1, 0, 0), normal=(0, 0, 1))


def side_prism(profile, x0, x1):
    plane = cq.Plane(origin=(x0, 0, 0), xDir=(0, 1, 0), normal=(1, 0, 0))
    return prism(plane, profile, x1 - x0)


def xy_profile(section, offset):
    _, width, height, radius = section
    return offset_profile((0, 0, width, height, radius), offset)


def loft_xy(rows):
    if len(rows) < 2:
        raise ValueError("A loft requires at least two sections.")
    first = rows[0]
    previous_z = first[0]
    wp = rounded_wire(cq.Workplane(xy_plane(previous_z)), xy_profile(first[:4], first[4]))
    for row in rows[1:]:
        z = row[0]
        if z <= previous_z:
            raise ValueError("Loft sections must be in strictly increasing Z order.")
        wp = rounded_wire(
            wp.transformed(offset=(0, 0, z - previous_z)),
            xy_profile(row[:4], row[4]),
        )
        previous_z = z
    return wp.loft(ruled=True, combine=True)


def volume(workplane):
    return sum(solid.Volume() for solid in workplane.solids().vals())


def section_at(z, sections):
    for a, b in zip(sections, sections[1:]):
        if a[0] <= z <= b[0]:
            t = (z - a[0]) / (b[0] - a[0])
            return tuple(i + t * (j - i) for i, j in zip(a[1:], b[1:]))
    raise ValueError("The requested Z lies outside the body sections.")


if interface is None:
    if fabrication_release:
        raise ValueError("Fabrication requires verified iPhone 17 interface data.")
    width, height, depth = nominal_phone_size
    preview_radius = 8.0
    sections = [
        (-depth / 2, width, height, preview_radius),
        (depth / 2, width, height, preview_radius),
    ]
else:
    if not interface.get("verified_source"):
        raise ValueError("Supply the checked drawing revision or measurement record.")
    width, height, depth = map(float, interface["phone_size"])
    sections = [tuple(map(float, row)) for row in interface["body_sections"]]

if min(width, height, depth) <= 0 or len(sections) < 2:
    raise ValueError("Supply a positive phone envelope and at least two body sections.")

rear_z = -depth / 2
screen_z = depth / 2
bottom_z = rear_z - rear_wall
front_z = screen_z + lip_rise

if abs(sections[0][0] - rear_z) > 1e-6 or abs(sections[-1][0] - screen_z) > 1e-6:
    raise ValueError("Body sections must span the rear and screen planes.")
sections[0] = (rear_z, *sections[0][1:])
sections[-1] = (screen_z, *sections[-1][1:])
if any(a[0] >= b[0] for a, b in zip(sections, sections[1:])):
    raise ValueError("Body sections must be ordered by increasing Z.")
if abs(max(row[1] for row in sections) - width) > eps or abs(
    max(row[2] for row in sections) - height
) > eps:
    raise ValueError("The body sections must match the specified envelope width and height.")

outer_rows = (
    [(bottom_z, *sections[0][1:], outer_offset)]
    + [(*row, outer_offset) for row in sections]
    + [(front_z, *sections[-1][1:], outer_offset)]
)
outer = loft_xy(outer_rows)
cavity = loft_xy([(*row, cavity_clearance) for row in sections])
lip_profile = xy_profile(sections[-1], cavity_clearance - lip_projection)
lip_plane = xy_plane(screen_z - eps)
lip_bore = prism(lip_plane, lip_profile, lip_rise + 2 * eps)
result = outer.cut(cavity).cut(lip_bore)

if interface is not None:
    display_keepout = prism(lip_plane, interface["active_display"], lip_rise + 2 * eps)
    if volume(display_keepout.cut(lip_bore)) > volume_tol:
        raise ValueError("The retention lip would cover the active display.")

    camera_plane = xy_plane(bottom_z - eps)
    camera_depth = rear_wall + 2 * eps
    camera = prism(camera_plane, offset_profile(interface["camera"], 0.6), camera_depth)
    rear_footprint = prism(camera_plane, xy_profile(sections[0], cavity_clearance), camera_depth)
    if volume(camera.cut(rear_footprint)) > volume_tol:
        raise ValueError("The cleared camera opening must fit inside the rear-wall perimeter.")

    if not interface["microphone"] or not interface["speaker"]:
        raise ValueError("Supply verified microphone and speaker profiles.")

    bottom_plane = cq.Plane(origin=(0, 0, 0), xDir=(1, 0, 0), normal=(0, -1, 0))
    bottom_length = height / 2 + outer_offset + eps
    bottom_profiles = (
        [offset_profile(interface["usb_overmold"], 0.5)]
        + list(interface["microphone"])
        + list(interface["speaker"])
    )
    side_limit = width / 2 + outer_offset + eps
    relief = side_prism(interface["camera_control"], 0, side_limit)
    edge_openings = [relief] + [
        prism(bottom_plane, profile, bottom_length) for profile in bottom_profiles
    ]
    openings = [camera] + edge_openings
    for opening in openings:
        if volume(result.intersect(opening)) <= volume_tol:
            raise ValueError("A supplied opening does not intersect its target wall.")
        if volume(cavity.intersect(opening)) <= volume_tol:
            raise ValueError("A supplied opening does not reach the phone cavity.")

    lower_keepout = prism(
        xy_plane(bottom_z - eps),
        xy_profile(sections[0], outer_offset + eps),
        rear_wall + eps,
    )
    upper_keepout = prism(
        xy_plane(screen_z),
        xy_profile(sections[-1], outer_offset + eps),
        lip_rise + eps,
    )
    for opening in edge_openings:
        if volume(opening.intersect(lower_keepout)) > volume_tol:
            raise ValueError("An edge opening cuts into the rear wall.")
        if volume(opening.intersect(upper_keepout)) > volume_tol:
            raise ValueError("An edge opening cuts into the front retention lip.")

    for opening in openings:
        result = result.cut(opening)

    pocket_core = loft_xy([(*row, outer_offset - flexure_web) for row in sections])
    flexure_tools = []
    for name, side in (("action", -1), ("volume_up", -1), ("volume_down", -1), ("side", 1)):
        data = interface["buttons"][name]
        flex = tuple(map(float, data["flexure"]))
        boss = tuple(map(float, data["boss"]))
        fy, fz, fl, fh, fr = flex
        lower_z, upper_z = fz - fh / 2, fz + fh / 2
        if not rear_z + eps < lower_z < upper_z < screen_z - eps:
            raise ValueError(name + ": the flexure must remain between the rear wall and front lip.")

        probes = [lower_z, upper_z] + [
            row[0] for row in sections if lower_z < row[0] < upper_z
        ]
        cavity_x = []
        for z in probes:
            w, h, r = section_at(z, sections)
            if abs(fy) + fl / 2 >= h / 2 - r - eps:
                raise ValueError(name + ": the flexure must fit on the straight side land.")
            cavity_x.append(w / 2 + cavity_clearance)

        gap = float(data["rest_gap"])
        rest_x = side * float(data["rest_x"])
        contact_x = rest_x + gap
        if not (gap > 0 and 0 < rest_x < contact_x < min(cavity_x) - eps):
            raise ValueError(name + ": the boss needs an inward projection and a positive installed gap.")

        x0, x1 = (0, side_limit) if side > 0 else (-side_limit, 0)
        footprint = side_prism(flex, x0, x1)
        boss_footprint = side_prism(offset_profile(boss, 0.05), x0, x1)
        if volume(boss_footprint.cut(footprint)) > volume_tol:
            raise ValueError(name + ": the contact boss must fit inside the flexure footprint.")
        if any(
            volume(footprint.intersect(tool).intersect(outer)) > volume_tol
            for tool in openings + flexure_tools
        ):
            raise ValueError(name + ": the flexure overlaps another interface.")
        flexure_tools.append(footprint)

        pocket = footprint.intersect(pocket_core)
        if volume(result.intersect(pocket)) <= volume_tol:
            raise ValueError(name + ": the flexure pocket does not intersect the shell.")
        webbed_shell = result.cut(pocket)
        bx0, bx1 = (contact_x, side_limit) if side > 0 else (-side_limit, -contact_x)
        contact_boss = side_prism(boss, bx0, bx1).intersect(outer)
        if volume(webbed_shell.intersect(contact_boss)) <= volume_tol:
            raise ValueError(name + ": the contact boss does not join the flexure web.")
        result = webbed_shell.union(contact_boss)

solids = result.solids().vals()
if len(solids) != 1 or solids[0].Volume() <= 0 or not solids[0].isValid():
    raise ValueError("The case must be one valid solid with positive volume.")

bounds = solids[0].BoundingBox()
result = result.translate((
    -(bounds.xmin + bounds.xmax) / 2,
    -(bounds.ymin + bounds.ymax) / 2,
    -(bounds.zmin + bounds.zmax) / 2,
))

import cadquery as cq
if isinstance(result, cq.Assembly):
    result.save(r'output.glb')
else:
    _export_asm = cq.Assembly()
    _export_asm.add(result, name='part')
    _export_asm.save(r'output.glb')
