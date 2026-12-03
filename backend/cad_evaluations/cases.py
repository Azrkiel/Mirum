"""Public mechanical benchmark inputs and stable content identities."""
from dataclasses import asdict, dataclass
from hashlib import sha256
import json

SUITE_ID = "mirum-mechanical-v1"
MAX_STEP_BYTES = 8 * 1024 * 1024
SIZE_TOLERANCE_MM = 0.15
FIT_TOLERANCE_MM = 0.15
MAX_MATERIAL_ERROR = 1e-5
Bounds = tuple[float, float, float, float, float, float]

# Width, depth, total height, and nominal bore diameter in millimetres.
_DIMENSIONS = {
    "plate": ((80, 54, 6, 6), (98, 64, 8, 8)),
    "rail": ((92, 26, 5, 5), (120, 34, 7, 7)),
    "tray": ((88, 62, 6, 5), (110, 74, 8, 6)),
    "enclosure": ((96, 70, 18, 5), (118, 86, 22, 6)),
}
_LABELS = {
    "plate": "Mounting plate", "rail": "Mounting rail", "tray": "Connector tray",
    "enclosure": "Board enclosure",
}
_REPAIRS = {
    "plate": "shifted_bore", "rail": "missing_bore",
    "tray": "blocked_access", "enclosure": "board_collision",
}


def _corners(box: Bounds) -> str:
    lo = ", ".join(f"{v:g}" for v in box[:3])
    hi = ", ".join(f"{v:g}" for v in box[3:])
    return f"({lo}) to ({hi}) mm"


@dataclass(frozen=True)
class Case:
    id: str
    title: str
    family: str
    track: str
    width: int
    depth: int
    thickness: int
    mount_depth: int
    bore_diameter: int
    mounts: tuple[tuple[float, float], ...]
    access: Bounds | None
    board_insertion: Bounds | None
    walls: tuple[Bounds, ...]
    starter_variant: str | None

    def requirements(self) -> list[str]:
        items = [
            "Export one valid solid as STEP in millimetres. Use X and Y in the mounting plane, "
            "center the outer envelope on the origin in that plane, and use Z=0 for the underside.",
            "Submit up to 8 MiB with native STEP topology tolerances at or below 0.001 mm.",
            f"Keep the overall bounds at {self.width} × {self.depth} × {self.thickness} mm "
            f"within {SIZE_TOLERANCE_MM:g} mm on each min and max coordinate.",
            f"From Z=0 to Z={self.mount_depth:g} mm, leave each listed center clear for a "
            f"Ø{self.bore_diameter - 2 * FIT_TOLERANCE_MM:g} mm plug.",
            f"At each center, retain a seating annulus from Z=0 to Z={self.mount_depth:g} mm "
            f"and radius {self.bore_diameter / 2 + FIT_TOLERANCE_MM:g} "
            f"to {self.bore_diameter / 2 + 2:g} mm.",
        ]
        if self.access is not None:
            items.append(f"Leave the connector access prism clear from {_corners(self.access)}.")
        if self.board_insertion is not None:
            items.append(f"Leave the straight board insertion prism clear from {_corners(self.board_insertion)}.")
            items.extend(f"Retain wall material in prism {index} from {_corners(wall)}."
                         for index, wall in enumerate(self.walls, start=1))
        items.append(f"Each volume check allows at most {MAX_MATERIAL_ERROR:g} of its probe volume as error.")
        return items

    def brief(self) -> dict:
        """The public task contains every scored requirement and tolerance."""
        return {
            "id": self.id, "title": self.title, "family": self.family, "track": self.track,
            "suite": SUITE_ID, "split": "public-development", "case_sha256": case_digest(self),
            "dimensions_mm": [self.width, self.depth, self.thickness],
            "mount_depth_mm": self.mount_depth, "bore_diameter_mm": self.bore_diameter,
            "mounts_mm": [list(mount) for mount in self.mounts],
            "keepouts_mm": {"connector_access": self.access, "board_insertion": self.board_insertion},
            "wall_probes_mm": self.walls,
            "requirements": self.requirements(),
            "starter_available": self.starter_variant is not None,
            "board_available": self.board_insertion is not None,
        }


def _enclosure_probes(w, d, h, base):
    x, y = w / 2, d / 2
    insertion = (-x + 6, -y + 6, base, x - 6, y - 6, h)
    # Keep a real wall on every side, with a gap where the connector leaves.
    z0, z1 = base + 1, h - 1
    walls = (
        (-x + 1, -y + 5, z0, -x + 3, y - 5, z1),
        (x - 3, -y + 5, z0, x - 1, y - 5, z1),
        (-x + 5, -y + 1, z0, x - 5, -y + 3, z1),
        (-x + 5, y - 3, z0, -10, y - 1, z1),
        (10, y - 3, z0, x - 5, y - 1, z1),
    )
    return insertion, walls


def _make_cases() -> tuple[Case, ...]:
    cases = []
    for family, dimensions in _DIMENSIONS.items():
        for index, (width, depth, thickness, bore) in enumerate(dimensions, start=1):
            x = width / 2 - 12
            y = depth / 2 - (11 if family == "enclosure" else 10)
            ys = (0,) if family == "rail" else (-y, y)
            mounts = tuple((xx, yy) for xx in (-x, x) for yy in ys)
            mount_depth = thickness
            insertion, walls, access = None, (), None
            if family == "tray":
                access = (-8, depth / 2 - 16, 0, 8, depth / 2, thickness)
            elif family == "enclosure":
                mount_depth = 4
                access = (-8, depth / 2 - 9, mount_depth, 8, depth / 2, mount_depth + 7)
                insertion, walls = _enclosure_probes(width, depth, thickness, mount_depth)
            for track in ("design", "repair"):
                cases.append(Case(
                    f"{family}-{index:02d}-{track}", f"{_LABELS[family]} {index:02d} · {track.title()}",
                    family, track, width, depth, thickness, mount_depth, bore, mounts, access,
                    insertion, walls, _REPAIRS[family] if track == "repair" else None,
                ))
    return tuple(cases)


_CASES = _make_cases()
_BY_ID = {case.id: case for case in _CASES}


def all_cases() -> tuple[Case, ...]:
    return _CASES


def case_by_id(case_id: str) -> Case:
    return _BY_ID[case_id]


def _digest(data) -> str:
    payload = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return sha256(payload.encode("ascii")).hexdigest()


def case_digest(case: Case) -> str:
    return _digest({
        "suite": SUITE_ID, "case": asdict(case), "requirements": case.requirements(),
        "size_tolerance_mm": SIZE_TOLERANCE_MM, "fit_tolerance_mm": FIT_TOLERANCE_MM,
        "material_error": MAX_MATERIAL_ERROR, "max_step_bytes": MAX_STEP_BYTES,
    })


def suite_digest() -> str:
    return _digest([case_digest(case) for case in all_cases()])
