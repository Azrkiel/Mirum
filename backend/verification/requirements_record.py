"""Typed free-form requirements record (unification J1).

REA's ``DesignRequirements`` is model output with free-form dimension names. This module
turns it, without any model call, into a closed record of what can be measured on the
delivered STEP: overall (envelope) dimensions, hole requirements and a mass limit. Anything
it cannot classify is kept, with a typed reason, as an unmeasurable item, so a result with an
unmeasured statement can never reach L1 (plan D10).

``reviewed`` is true only when the record was shown in the plan preview and the user
generated from that plan (plan D9).
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

RECORD_VERSION = 'freeform_requirements_v1'

ENVELOPE_WORDS = {
    'length': 'length', 'len': 'length', 'long': 'length',
    'width': 'width', 'wide': 'width', 'breadth': 'width',
    'height': 'height', 'tall': 'height', 'high': 'height',
    'depth': 'depth', 'deep': 'depth',
    'thickness': 'thickness', 'thick': 'thickness',
    'diameter': 'diameter', 'dia': 'diameter', 'od': 'diameter',
}
QUALIFIERS = {'overall', 'total', 'outer', 'outside', 'external', 'max', 'maximum', 'plate', 'base', 'block',
              'part', 'body', 'mm', 'nominal'}
HOLE_WORDS = {'hole', 'holes', 'bore', 'bores'}
DIAMETER_WORDS = {'diameter', 'dia', 'd'}
COUNT_WORDS = {'count', 'number', 'num', 'qty', 'quantity', 'n'}
NUMBER_WORDS = {'one': 1, 'two': 2, 'three': 3, 'four': 4, 'five': 5, 'six': 6, 'seven': 7, 'eight': 8,
                'nine': 9, 'ten': 10, 'eleven': 11, 'twelve': 12, 'a': 1, 'an': 1, 'single': 1}

_STRICT = ConfigDict(extra='forbid', frozen=True, strict=True)


class StatedDimension(BaseModel):
    model_config = _STRICT
    name: str
    value_mm: float = Field(gt=0, allow_inf_nan=False)
    kind: Literal['length', 'width', 'height', 'depth', 'thickness', 'diameter']


class HoleRequirement(BaseModel):
    """``(n, d)``: exactly n holes of diameter d. ``(None, d)``: at least one hole of diameter d.
    ``(n, None)``: holes not claimed by a diameter requirement number exactly n."""
    model_config = _STRICT
    count: int | None = Field(default=None, ge=1, le=1000)
    diameter_mm: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    origin: Literal['key_dimensions', 'prompt']
    text: str = ''

    @model_validator(mode='after')
    def something_stated(self):
        if self.count is None and self.diameter_mm is None:
            raise ValueError('A hole requirement states a count, a diameter or both')
        return self


class UnmeasurableItem(BaseModel):
    model_config = _STRICT
    item: str
    reason: Literal['unclassified_dimension', 'non_positive_value', 'conflicting_hole_counts',
                    'conflicting_mass_limits', 'unknown_material', 'thread_size_without_diameter',
                    'invalid_hole_count']


class RequirementsRecord(BaseModel):
    model_config = _STRICT
    schema_version: Literal['freeform_requirements_v1'] = RECORD_VERSION
    reviewed: bool
    source_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    material_class: str | None = None
    density_kg_m3: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    dimensions: tuple[StatedDimension, ...] = ()
    holes: tuple[HoleRequirement, ...] = ()
    mass_limit_kg: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    unmeasurable: tuple[UnmeasurableItem, ...] = ()

    def as_reviewed(self) -> 'RequirementsRecord':
        return self.model_copy(update=dict(reviewed=True))

    def stated_count(self) -> int:
        return len(self.dimensions) + len(self.holes) + (self.mass_limit_kg is not None)


def strict_density(material_class: str | None) -> tuple[str | None, float | None]:
    """Canonical material and density only for a known class: no aluminum fallback, no partial match."""
    if not isinstance(material_class, str) or not material_class.strip():
        return None, None
    from verification.material import _ALIASES, _DENSITY_TABLE
    key = material_class.lower().strip().replace('-', '_').replace(' ', '_')
    key = _ALIASES.get(key, key)
    return (key, _DENSITY_TABLE[key]) if key in _DENSITY_TABLE else (material_class, None)


def _tokens(name: str) -> list[str]:
    return [t for t in re.split(r'[^a-z0-9]+', name.lower()) if t]


def classify(name: str) -> tuple[str, str | None]:
    """``('envelope', kind)``, ``('hole_diameter', None)``, ``('hole_count', None)`` or ``('unmeasurable', None)``."""
    tokens = _tokens(name)
    words = set(tokens)
    if (words & {'inner', 'inside', 'internal'} and words & DIAMETER_WORDS) or words == {'id'} or words == {'id', 'mm'}:
        rest = words - {'inner', 'inside', 'internal', 'id', 'mm'} - DIAMETER_WORDS - QUALIFIERS - {'bore', 'hole'}
        return ('hole_diameter', None) if not rest else ('unmeasurable', None)
    if words & HOLE_WORDS:
        if words & COUNT_WORDS:
            return 'hole_count', None
        if words & DIAMETER_WORDS and not words - HOLE_WORDS - DIAMETER_WORDS - QUALIFIERS - {
                'through', 'clearance', 'mounting', 'bolt', 'corner', 'center', 'centre'}:
            return 'hole_diameter', None
        return 'unmeasurable', None
    rest = [t for t in tokens if t not in QUALIFIERS]
    if len(rest) == 1 and rest[0] in ENVELOPE_WORDS:
        return 'envelope', ENVELOPE_WORDS[rest[0]]
    return 'unmeasurable', None


_NUM = r'(\d+(?:\.\d+)?)'
_COUNT = r'(\d+|' + '|'.join(sorted(NUMBER_WORDS, key=len, reverse=True)) + r')'
_ADJ = r'(?:(?:through|thru|mounting|bolt|corner|clearance|countersunk|counterbored|evenly[- ]spaced|equally[- ]spaced|' \
       r'small|round|circular|pinned|pin|screw|fixing)[- ]?\s*)*'
_HOLE_PATTERNS = (
    # 4x M6 holes / four M6 bolt holes (thread size: count only)
    re.compile(_COUNT + r'\s*(?:[x×]\s*)?m(\d+(?:\.\d+)?)\s*' + _ADJ + r'holes?\b'),
    # 4 x Ø6 (mm) holes, four 6 mm holes, 4 6mm diameter holes
    re.compile(_COUNT + r'\s*(?:[x×]\s*)?(?:[Øø⌀]\s*)?' + _NUM + r'\s*mm\s*(?:diameter|dia\.?)?\s*' + _ADJ + r'holes?\b'),
    re.compile(_COUNT + r'\s*(?:[x×]\s*)?[Øø⌀]\s*' + _NUM + r'\s*(?:mm)?\s*' + _ADJ + r'(?:holes?\b)?'),
    # four holes of (a) 6 mm diameter / 4 holes with diameter 6 mm / 4 holes, 6 mm in diameter
    re.compile(_COUNT + r'\s+' + _ADJ + r'holes?\s*(?:,|of|with|each)?\s*(?:a\s+)?(?:diameter\s+(?:of\s+)?)?(?:[Øø⌀]\s*)?'
               + _NUM + r'\s*mm\b'),
    # four holes (count only)
    re.compile(_COUNT + r'\s+' + _ADJ + r'holes?\b(?!\s*(?:saw|punch|pattern|cutter|plug)s?\b)'),
)
_MASS_PATTERNS = (
    re.compile(r'(?:under|below|less than|at most|no more than|not (?:to )?exceed(?:ing)?|max(?:imum)?(?: of)?|'
               r'<=?|≤)\s*(?:a\s+)?(?:(?:total\s+)?(?:mass|weight)\s+(?:of\s+)?)?' + _NUM + r'\s*(kg|g|grams?|kilograms?)\b'),
    re.compile(r'(?:mass|weight)\s*(?:limit|budget|cap)?\s*(?:of|:|=|is|must be|should be)?\s*(?:under|below|at most|'
               r'less than|no more than|<=?|≤|max(?:imum)?)?\s*' + _NUM + r'\s*(kg|g|grams?|kilograms?)\s*(?:max(?:imum)?|or less)'),
    re.compile(r'(?:max(?:imum)?|limit)\s+(?:mass|weight)\s*(?:of|:|=|is)?\s*' + _NUM + r'\s*(kg|g|grams?|kilograms?)\b'),
    re.compile(r'(?:mass|weight)\s+(?:limit|budget|cap)\s*(?:of|:|=|is)?\s*' + _NUM + r'\s*(kg|g|grams?|kilograms?)\b'),
    re.compile(r'weigh(?:s|ing)?\s+(?:under|below|less than|at most|no more than)\s+' + _NUM + r'\s*(kg|g|grams?|kilograms?)\b'),
)


def _count(token: str) -> int:
    return int(token) if token.isdigit() else NUMBER_WORDS[token]


def parse_prompt_holes(prompt: str) -> tuple[list[HoleRequirement], list[UnmeasurableItem]]:
    """Hole statements in the prompt; each character span is used by at most one pattern."""
    text = prompt.lower() if isinstance(prompt, str) else ''
    taken: list[tuple[int, int]] = []
    holes, issues = [], []
    for index, pattern in enumerate(_HOLE_PATTERNS):
        for m in pattern.finditer(text):
            if any(m.start() < b and a < m.end() for a, b in taken):
                continue
            if m.start() > 0 and (text[m.start() - 1].isalnum() or text[m.start() - 1] == '.'):
                continue  # "12.4 holes", "m4 holes" inside a larger token
            count = _count(m.group(1))
            if not 1 <= count <= 1000:
                issues.append(UnmeasurableItem(item=m.group(0).strip(), reason='invalid_hole_count'))
                taken.append(m.span())
                continue
            span = m.group(0).strip()
            if index == 0:
                holes.append(HoleRequirement(count=count, origin='prompt', text=span))
                issues.append(UnmeasurableItem(item=span, reason='thread_size_without_diameter'))
            elif index == 4:
                holes.append(HoleRequirement(count=count, origin='prompt', text=span))
            else:
                holes.append(HoleRequirement(count=count, diameter_mm=float(m.group(2)), origin='prompt', text=span))
            taken.append(m.span())
    return holes, issues


def parse_prompt_mass_limit(prompt: str) -> tuple[float | None, list[UnmeasurableItem]]:
    text = prompt.lower() if isinstance(prompt, str) else ''
    limits, spans = set(), []
    taken: list[tuple[int, int]] = []
    for pattern in _MASS_PATTERNS:
        for m in pattern.finditer(text):
            if any(m.start() < b and a < m.end() for a, b in taken):
                continue
            value = float(m.group(1)) * (1.0 if m.group(2).startswith('k') else 1e-3)
            if value > 0 and math.isfinite(value):
                limits.add(value)
                spans.append(m.group(0).strip())
            taken.append(m.span())
    if len(limits) > 1:
        return None, [UnmeasurableItem(item='; '.join(spans), reason='conflicting_mass_limits')]
    return (next(iter(limits)) if limits else None), []


def _source_sha256(requirements, prompt: str) -> str:
    try:
        payload = requirements.model_dump(mode='json') if requirements is not None else None
    except Exception:
        payload = None
    blob = json.dumps(dict(requirements=payload, prompt=prompt if isinstance(prompt, str) else ''),
                      sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode('utf-8')).hexdigest()


def build_record(requirements, prompt: str, *, reviewed: bool = False) -> RequirementsRecord:
    """Deterministic and total: never raises on a ``DesignRequirements`` (or None) and any prompt."""
    dims: list[StatedDimension] = []
    key_holes: list[float] = []
    key_counts: list[int] = []
    issues: list[UnmeasurableItem] = []
    key_dimensions = getattr(requirements, 'key_dimensions', None) or {}
    for name in sorted(key_dimensions) if isinstance(key_dimensions, dict) else ():
        value = key_dimensions[name]
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(float(value)) \
                or float(value) <= 0:
            issues.append(UnmeasurableItem(item=str(name), reason='non_positive_value'))
            continue
        role, kind = classify(str(name))
        if role == 'envelope':
            dims.append(StatedDimension(name=str(name), value_mm=float(value), kind=kind))
        elif role == 'hole_diameter':
            key_holes.append(float(value))
        elif role == 'hole_count':
            if float(value).is_integer() and 1 <= value <= 1000:
                key_counts.append(int(value))
            else:
                issues.append(UnmeasurableItem(item=str(name), reason='invalid_hole_count'))
        else:
            issues.append(UnmeasurableItem(item=str(name), reason='unclassified_dimension'))

    prompt_holes, prompt_issues = parse_prompt_holes(prompt)
    issues += prompt_issues
    holes: list[HoleRequirement] = list(prompt_holes)
    stated_diameters = [h.diameter_mm for h in holes if h.diameter_mm is not None]
    for d in key_holes:
        if not any(abs(d - s) <= 1e-9 for s in stated_diameters):
            if len(key_holes) == 1 and len(key_counts) == 1 and not prompt_holes:
                holes.append(HoleRequirement(count=key_counts[0], diameter_mm=d, origin='key_dimensions'))
                key_counts = []
            else:
                holes.append(HoleRequirement(diameter_mm=d, origin='key_dimensions'))
    if key_counts:
        prompt_total = sum(h.count for h in prompt_holes if h.count is not None)
        if len(set(key_counts)) > 1 or (prompt_holes and prompt_total != key_counts[0]):
            issues.append(UnmeasurableItem(item='hole count', reason='conflicting_hole_counts'))
        elif not prompt_holes:
            holes.append(HoleRequirement(count=key_counts[0], origin='key_dimensions'))

    mass_limit, mass_issues = parse_prompt_mass_limit(prompt)
    issues += mass_issues
    material, density = strict_density(getattr(requirements, 'material_class', None))
    if mass_limit is not None and density is None:
        issues.append(UnmeasurableItem(item=f'mass limit {mass_limit:g} kg', reason='unknown_material'))
    return RequirementsRecord(reviewed=bool(reviewed), source_sha256=_source_sha256(requirements, prompt),
                              material_class=material, density_kg_m3=density, dimensions=tuple(dims),
                              holes=tuple(holes), mass_limit_kg=mass_limit, unmeasurable=tuple(issues))
