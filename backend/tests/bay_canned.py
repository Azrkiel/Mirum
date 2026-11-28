"""Canned equipment-bay measurements for fake-binary and fake-OCCT rows (N2e-2). No kernel and no OCCT needed.

The shapes follow the OCCT bay worker (`inspect`): a report with `step`, `outcome`, `envelope`, `mounting` and
`diagnostics`, plus the Python `search` and `bom`. The numbers describe the nominal bay of the nominal.mir fixture
(560 x 260, 10 modules, selected 90 degrees): envelope 480 x 250, 40 bore correspondences, all offset 0.
"""
from __future__ import annotations

import copy
import hashlib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / 'backend' / 'engineering' / 'fixtures' / 'equipment_bay'
NOMINAL = (FIXTURES / 'nominal.mir').read_bytes()
NATIVE = 'mirum-native'


def native_source(source: bytes = NOMINAL) -> bytes:
    assert source.count(b'backend = "occt"') == 1
    return source.replace(b'backend = "occt"', b'backend = "mirum-native"')


def rows(modules: int = 10, offset: float = 0.0, shifted_module: str | None = None, shift: float = 2.0):
    out = []
    for index in range(1, modules + 1):
        occurrence = f'module-{index:02}'
        for hole in ('h1', 'h2', 'h3', 'h4'):
            value = shift if occurrence == shifted_module else offset
            out.append({'occurrence_id': occurrence, 'definition_id': 'equipment-module', 'revision': 'nominal',
                        'module_hole_id': hole, 'tray_hole_id': f'{occurrence}.{hole}',
                        'offset_mm': value, 'tolerance_mm': 0.05, 'outcome': 'pass' if value <= 0.05 else 'fail'})
    return out


SEARCH = {'assembly_id': 'equipment-bay', 'selected_rotation_deg': 90, 'outcome': 'feasible', 'module_count': 10,
          'bay_allowance_mm': [560.0, 260.0],
          'candidates': [
              {'rotation_deg': 90, 'feasible': True, 'packaging_fits': True, 'predicted_envelope_mm': [480.0, 250.0],
               'clearance_mm': [80.0, 10.0], 'alignment_tolerance_mm': 0.05, 'failed_mounting_holes': []},
              {'rotation_deg': 0, 'feasible': False, 'packaging_fits': False, 'predicted_envelope_mm': [580.0, 210.0],
               'clearance_mm': [-20.0, 50.0], 'alignment_tolerance_mm': 0.05, 'failed_mounting_holes': []}]}
BOM = {'assembly_id': 'equipment-bay', 'schema_version': 1, 'items': [
    {'definition_id': 'equipment-module', 'quantity': 10, 'revision': 'nominal',
     'occurrences': [f'module-{i:02}' for i in range(1, 11)]},
    {'definition_id': 'mounting-tray', 'quantity': 1, 'revision': 'nominal', 'occurrences': ['tray']}]}


def native_block(*, envelope=(480.0, 250.0), correspondences=None):
    rows_ = rows() if correspondences is None else correspondences
    return {'definitions': [], 'occurrences': [], 'diagnostics': [],
            'envelope': {'allowance_mm': [560.0, 260.0], 'measured_mm': list(envelope), 'outcome': 'pass'},
            'mounting': {'correspondences': copy.deepcopy(rows_),
                         'counts': {'pass': len(rows_), 'fail': 0, 'unresolved': 0}}}


def occt_output(step: bytes, *, envelope=(480.0, 250.0), correspondences=None, search=None, bom=None):
    """What the OCCT bay worker's `inspect` returns for `step`."""
    rows_ = rows() if correspondences is None else correspondences
    failed = [row for row in rows_ if row['outcome'] == 'fail']
    fits = envelope[0] <= 560.0 and envelope[1] <= 260.0
    report = {'schema_version': 1, 'assembly_id': 'equipment-bay', 'tray_occurrence_id': 'tray',
              'step': {'bytes': len(step), 'sha256': hashlib.sha256(step).hexdigest()},
              'units': 'mm', 'outcome': 'pass' if fits and not failed else 'fail',
              'envelope': {'allowance_mm': [560.0, 260.0], 'measured_mm': list(envelope),
                           'outcome': 'pass' if fits else 'fail'},
              'mounting': {'correspondences': copy.deepcopy(rows_),
                           'counts': {'pass': len(rows_) - len(failed), 'fail': len(failed), 'unresolved': 0}},
              'diagnostics': []}
    return {'report': report, 'search': copy.deepcopy(SEARCH if search is None else search),
            'bom': copy.deepcopy(BOM if bom is None else bom)}
