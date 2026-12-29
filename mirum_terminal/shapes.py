"""The ready-made shapes: what each one is, its sizes, and how sizes become a checked spec.

Pure (pydantic only): listing shapes and checking sizes never loads the CAD kernel. ``build.py`` runs the builders.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from . import use_backend

UNITS = (('_rad_per_mm', 'rad/mm'), ('_g_cm3', 'g/cm3'), ('_mm', 'mm'), ('_kg', 'kg'), ('_deg', 'deg'),
         ('_m_s', 'm/s'), ('_m', 'm'), ('_frac', ''))


def plain(value, limit: int) -> str:
    """Outside text as part of one terminal line: no control characters, so it cannot move the cursor or recolour."""
    text = ' '.join(str(value).split())
    return ''.join(c for c in text if c.isprintable())[:limit]


def slug(text: str) -> str:
    """A file name part from outside text: a-z, 0-9 and dashes, never a name Windows keeps for itself."""
    name = re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')[:40].strip('-') or 'part'
    return f'part-{name}' if re.fullmatch(r'con|prn|aux|nul|com\d|lpt\d', name) else name


class SizeError(ValueError):
    """Sizes that do not make a valid part, in words for the person who typed them."""


@dataclass(frozen=True)
class Size:
    key: str
    label: str
    unit: str
    default: Any
    choices: tuple = ()

    def parse(self, text: str):
        """The typed value of what someone wrote, or ``SizeError``."""
        text = text.strip()
        if self.choices:
            found = [c for c in self.choices if str(c).lower() == text.lower()]
            if not found:
                raise SizeError(f'{self.label}: choose one of {", ".join(map(str, self.choices))}')
            return found[0]
        if self.unit and text.lower().endswith(self.unit.lower()):
            text = text[:-len(self.unit)].strip()
        try:
            value = float(text)
        except ValueError:
            raise SizeError(f'{self.label}: "{plain(text, 40)}" is not a number') from None
        if value != value or value in (float('inf'), float('-inf')):
            raise SizeError(f'{self.label}: use an ordinary number')
        if isinstance(self.default, int):
            if value != int(value):
                raise SizeError(f'{self.label}: use a whole number')
            return int(value)
        return value


@dataclass(frozen=True)
class Shape:
    id: str
    title: str
    about: str
    gives: str
    minutes: str
    sizes: tuple
    make_spec: Callable[[dict], Any] = field(repr=False)
    timeout_s: int = 300
    notes: tuple = ()  # what to say about where it came from

    def defaults(self) -> dict:
        return {s.key: s.default for s in self.sizes}

    def spec(self, values: dict):
        """The validated spec for ``values`` over the defaults; ``SizeError`` when the part cannot be made."""
        unknown = sorted(set(values) - {s.key for s in self.sizes})
        if unknown:
            raise SizeError(f'{self.title} has no size called {", ".join(unknown)}')
        from pydantic import ValidationError
        try:
            return self.make_spec({**self.defaults(), **values})
        except ValidationError as exc:
            raise SizeError('; '.join(self._reason(e) for e in exc.errors())) from None

    def _reason(self, error: dict) -> str:
        key = '.'.join(str(p) for p in error['loc'])
        labels = {s.key: s.label for s in self.sizes}
        # a tagged union puts the style name first
        label = labels.get(key) or labels.get(key.split('.', 1)[-1])
        text = re.sub(r'^Value error, ', '', error['msg'])
        for k, name in sorted(labels.items(), key=lambda kv: -len(kv[0])):
            text = re.sub(rf'(?<![\w.]){re.escape(k)}(?![\w.])', name.lower(), text)
        return f'{label}: {text}' if label else text


def words(key: str) -> tuple[str, str]:
    """('Chamber radius', 'mm') from 'chamber_radius_mm'."""
    leaf = key.replace('.', ' ')
    unit = ''
    for suffix, name in UNITS:
        if leaf.endswith(suffix):
            leaf, unit = leaf[:-len(suffix)] + (' fraction' if suffix == '_frac' else ''), name
            break
    text = leaf.replace('_', ' ').strip()
    return text[:1].upper() + text[1:], unit


def _size(key: str, default, label: str | None = None, choices: tuple = ()) -> Size:
    name, unit = words(key)
    return Size(key, label or name, unit, default, choices)


def _flatten(record: dict, prefix: str = '') -> dict:
    out = {}
    for key, value in record.items():
        if isinstance(value, dict):
            out.update(_flatten(value, f'{prefix}{key}.'))
        else:
            out[prefix + key] = value
    return out


def _unflatten(values: dict) -> dict:
    out: dict = {}
    for key, value in values.items():
        node = out
        *parents, leaf = key.split('.')
        for parent in parents:
            node = node.setdefault(parent, {})
        node[leaf] = value
    return out


# ------------------------------------------------------------------ the shapes

def _chamber() -> Shape:
    from engineering.regen_presets import EXAMPLES
    from engineering.regen_spec import ASSUMPTIONS, RegenChamberSpec
    fixed = {'family': 'regen_chamber', 'units': 'mm', 'assumptions': ASSUMPTIONS}
    preset = {k: v for k, v in EXAMPLES['reference'].items() if k not in fixed}
    labels = {'voxel_size_mm': 'Mesh detail (0.4 fine, 1.0 coarse)', 'channel_count': 'Cooling channels',
              'channel_twist_rad_per_mm': 'Channel twist'}

    def make(values):
        if values['voxel_size_mm'] < 0.4:  # the coarse range the browser app allows (regen_web.BrowserSpec)
            raise SizeError('Mesh detail: 0.4 mm is the finest this builder makes')
        return RegenChamberSpec(**fixed, **values)
    return Shape('rocket-chamber', 'Rocket chamber with cooling channels',
                 'Combustion chamber and nozzle with spiral cooling channels inside the wall', 'STL', '1 to 3 min',
                 tuple(_size(k, v, labels.get(k)) for k, v in preset.items()), make, timeout_s=1200)


def _glider() -> Shape:
    from gliders.spec import GliderRequest
    d = GliderRequest()
    keys = ('objective', 'launch_height_m', 'payload_mass_kg', 'payload_diameter_m', 'payload_length_m',
            'max_wingspan_m', 'max_length_m', 'max_total_mass_kg', 'max_flight_speed_m_s', 'evaluations', 'seed')
    labels = {'objective': 'Fly for longest', 'evaluations': 'Designs to try (8 to 120)', 'seed': 'Random seed'}
    choices = {'objective': ('distance', 'duration')}

    def default(key):  # some float fields have whole-number defaults, which would make their sizes whole numbers
        value = getattr(d, key)
        return float(value) if GliderRequest.model_fields[key].annotation is float else value
    return Shape('glider', 'Glider, designed for you',
                 'Searches wing, tail and body designs for the best glide and gives you the winner', 'STL, templates',
                 '1 to 3 min', tuple(_size(k, default(k), labels.get(k), choices.get(k, ())) for k in keys),
                 lambda values: GliderRequest(**values, top_k=1), timeout_s=1200)


def _bay() -> Shape:
    from engineering.equipment_bay import EquipmentBaySpec

    def make(values):
        from math import pi
        values = dict(values)
        return EquipmentBaySpec(preferred_angle_rad=0.0 if values.pop('module_angle_deg') == 0 else pi / 2,
                                supplier='nominal', **values)
    return Shape('equipment-bay', 'Equipment bay assembly',
                 'A drilled tray with 8 to 12 electronics modules, turned so they fit, and a parts list',
                 'STEP, parts list', 'under 1 min',
                 (_size('length_mm', 560.0, 'Bay length'), _size('width_mm', 260.0, 'Bay width'),
                  _size('module_count', 10, 'Modules', (8, 10, 12)),
                  _size('module_angle_deg', 0, 'Module angle to try first', (0, 90))), make)


def _dragster(style: str, title: str, about: str) -> Shape:
    from dragsters.spec_v2 import SPEC_V2_ADAPTER
    from dragsters.styles import load_preset
    preset = _flatten(load_preset(style).model_dump(mode='json'))
    fixed = {'schema_version': 2, 'style': style, 'units': 'mm', 'stock': None, 'material': None}
    return Shape(f'dragster-{style.replace("_", "-")}', title, about, 'STEP', 'under 1 min',
                 tuple(_size(k, v) for k, v in preset.items() if k not in fixed),
                 lambda values: SPEC_V2_ADAPTER.validate_json(json.dumps({**fixed, **_unflatten(values)})))


def _race_car() -> Shape:
    from dragsters.race import cars

    def make(values):
        return cars.load(values['season'])
    return Shape('race-car', 'CO2 race car, found by search',
                 'A whole CO2 dragster with wheels, axles and bearings, the fastest Mirum found within the TSA high school rules', 'STEP assembly, scorecard', 'under 1 min',
                 (_size('season', '2025', 'Rules of the season', cars.SEASONS),), make)


def _design(name: str, title: str, about: str) -> Shape:
    from . import reverie
    return reverie.shape((reverie.DESIGNS / f'{name}.mir').read_bytes(), id=name, title=title, about=about)


def _laptop() -> Shape:
    from . import assembly
    model, _ = assembly.ready_made('laptop-enclosure')
    return assembly.shape(model, id='laptop-enclosure', title='Laptop enclosure',
                          about='A laptop as 89 separate parts in place: case, board, keys, hinges and lid. Shapes only, nothing runs')


def _all() -> tuple:
    use_backend()
    return (  # the most involved parts first
        _chamber(), _glider(),
        _design('motor-housing', 'Finned motor housing',
                'Turned housing with cooling fins, bearing seat, bolt flange, seal groove and cable entry'),
        _design('valve-manifold', 'Hydraulic valve manifold',
                'Block with two long galleries crossed by a row of stepped valve ports and side outlets'),
        _laptop(), _bay(), _race_car(),
        _dragster('narrow_waist', 'CO2 dragster, narrow waist', 'Race car body with a pinched waist and raised rear'),
        _dragster('teardrop', 'CO2 dragster, teardrop', 'Race car body with one smooth teardrop curve'),
        _dragster('wedge', 'CO2 dragster, wedge', 'Low straight-sided race car body, the simplest to cut'),
    )


_CATALOG: tuple = ()


def catalog() -> tuple:
    global _CATALOG
    if not _CATALOG:
        _CATALOG = _all()
    return _CATALOG


def components() -> tuple:
    """The electrical components, by what they are for: ((group, (shape, ...)), ...)."""
    from .electrical import component
    groups: dict = {}
    for id, found in component.families().items():
        groups.setdefault(found.group, []).append(component.shape(id))
    return tuple((group, tuple(found)) for group, found in groups.items())


def get(shape_id: str) -> Shape:
    for shape in catalog():
        if shape.id == shape_id:
            return shape
    from .electrical import component
    if found := component.shape(shape_id):
        return found
    raise SizeError(f'There is no shape called "{plain(shape_id, 40)}". Run "mirum list" or "mirum list components" to see them.')
