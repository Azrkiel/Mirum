"""One-way tray clearance and registered axial field transfer at a declared state."""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, replace
from fractions import Fraction

from .tray_screen import Check, TrayCase, _clearance, _energy, _finite, _upper_limit
from .tray_study import AXES, Region, StudyBinding, _declared, _named, _nonnegative, _require


@dataclass(frozen=True)
class HeatWindow:
    """A declared averaging interval and control volume for heat accounting."""

    start_s: float
    end_s: float
    control_volume_id: str

    def valid_for(self, end_s: float | None) -> bool:
        return (_nonnegative(self.start_s) and _finite(self.end_s)
                and self.start_s < self.end_s == end_s and _named(self.control_volume_id))


@dataclass(frozen=True)
class Exposure:
    id: str
    heat_region: Region
    sink_region: Region
    sink_temperature_k: float
    heat_in_w: float
    material_model_id: str
    time_s: float | None  # None denotes steady state.
    heat_input_window: HeatWindow | None = None


@dataclass(frozen=True)
class GapSite:
    target: Region
    source: Region
    coordinate_mm: float
    reference_temperature_k: float


@dataclass(frozen=True)
class ThermalCase:
    """Coordinates and motions are projections onto axis in the assembly datum.

    The axis points across the gap from tray to neighbor. Only two rigid axial
    translations and a piecewise-linear absolute temperature field are admitted.
    The sampled segment connects the zero-motion and displaced registrations at
    one declared thermal state. A transient sample does not bound the history.
    """

    tray: GapSite
    neighbor: GapSite
    axis: str
    exposure: Exposure
    energy_limit_w: float
    transfer_limit_k: float
    registration_limit_mm: float
    coupling_limit_mm: float
    minimum_gap_mm: float

    def validate(self, occurrences: set[str], tray_occurrence: str) -> None:
        for site in (self.tray, self.neighbor):
            _require(isinstance(site, GapSite) and _declared(site.target, occurrences)
                     and _declared(site.source, occurrences) and _finite(site.coordinate_mm)
                     and _nonnegative(site.reference_temperature_k), 'thermal gap sites and references')
        neighbor = self.neighbor.target.occurrence_id
        _require(self.tray.target.occurrence_id == tray_occurrence and neighbor != tray_occurrence
                 and all(site.source.occurrence_id in (tray_occurrence, neighbor)
                         for site in (self.tray, self.neighbor)), 'two thermal motion occurrences')
        _require(self.axis in AXES and _finite(self.neighbor.coordinate_mm - self.tray.coordinate_mm),
                 'thermal gap axis and finite separation')
        exposure = self.exposure
        _require(isinstance(exposure, Exposure) and _named(exposure.id) and _named(exposure.material_model_id)
                 and _declared(exposure.heat_region, occurrences) and _declared(exposure.sink_region, occurrences)
                 and _nonnegative(exposure.sink_temperature_k) and _nonnegative(exposure.heat_in_w)
                 and (exposure.time_s is None or _nonnegative(exposure.time_s)), 'thermal exposure')
        window = exposure.heat_input_window
        _require(window is None or (isinstance(window, HeatWindow) and window.valid_for(exposure.time_s)),
                 'heat input averaging window')
        _require(all(map(_nonnegative, (self.energy_limit_w, self.transfer_limit_k, self.registration_limit_mm,
                                       self.coupling_limit_mm, self.minimum_gap_mm))), 'thermal limits')


@dataclass(frozen=True)
class TemperatureField:
    """Absolute Kelvin at source knots in the undisplaced assembly datum."""

    binding: StudyBinding
    source: Region
    x_mm: tuple[float, ...]
    temperature_k: tuple[float, ...]
    producer_id: str


@dataclass(frozen=True)
class FieldWitness:
    """Caller-declared comparison coordinate and temperature at a target."""

    field: TemperatureField
    source_coordinate_mm: float
    temperature_k: float


@dataclass(frozen=True)
class HeatInventory:
    """Declared stored energies at two times, relative to the same reference in J."""

    start_s: float
    end_s: float
    start_energy_j: float
    end_energy_j: float
    control_volume_id: str | None = None


@dataclass(frozen=True)
class ThermalEvidence:
    binding: StudyBinding
    tray_motion_mm: float
    neighbor_motion_mm: float
    heat_out_w: float
    storage_rate_w: float | None  # Steady state requires explicit zero; transient uses the inventory.
    tray: FieldWitness
    neighbor: FieldWitness
    source_id: str = 'caller_declared_thermal_state'
    raw_report: bytes | None = None
    inventory: HeatInventory | None = None
    heat_output_window: HeatWindow | None = None


@dataclass(frozen=True)
class FieldSample:
    source_coordinate_mm: float
    temperature_k: float
    delta_temperature_k: float


@dataclass(frozen=True)
class ThermalResult:
    energy: Check
    transfer: Check
    registration: Check
    one_way: Check
    clearance: Check
    tray: FieldSample | None = None
    neighbor: FieldSample | None = None


@dataclass(frozen=True)
class _Transfer:
    value: Check
    registration: Check
    sample: FieldSample | None = None


def _map_site(site: GapSite, witness: FieldWitness, binding: StudyBinding, relative_motion: float,
              case: ThermalCase) -> _Transfer:
    def invalid(reason: str, status: str = 'invalid') -> _Transfer:
        return _Transfer(Check(status, reason=reason), Check('blocked', reason=reason))

    if not isinstance(witness, FieldWitness) or not isinstance(witness.field, TemperatureField):
        return invalid('missing_temperature_field', 'missing')
    profile = witness.field
    if profile.binding != binding:
        return invalid('stale_temperature_field', 'stale')
    if profile.source != site.source or not _named(profile.producer_id):
        return invalid('incompatible_temperature_source')
    x, temperature = profile.x_mm, profile.temperature_k
    if (not isinstance(x, tuple) or not isinstance(temperature, tuple) or len(x) < 2 or len(x) != len(temperature)
            or not all(map(_finite, x)) or not all(map(_nonnegative, temperature))
            or not all(left < right and _finite(right - left) for left, right in zip(x, x[1:]))):
        return invalid('invalid_temperature_profile')
    if not _finite(witness.source_coordinate_mm) or not _nonnegative(witness.temperature_k):
        return invalid('invalid_transfer_witness')
    # Pull the moved target back through the source occurrence's translation.
    mapped = site.coordinate_mm + relative_motion
    if not _finite(mapped):
        return invalid('nonfinite_source_coordinate')
    registration = _upper_limit(abs(mapped - witness.source_coordinate_mm), case.registration_limit_mm)
    if min(mapped, site.coordinate_mm) < x[0] or max(mapped, site.coordinate_mm) > x[-1]:
        return _Transfer(Check('invalid', reason='field_out_of_domain'), registration)
    right = bisect_left(x, mapped)
    if x[right] == mapped:
        absolute = temperature[right]
    else:
        left = right - 1
        fraction = (mapped - x[left]) / (x[right] - x[left])
        absolute = temperature[left] + fraction * (temperature[right] - temperature[left])
    transfer = _upper_limit(abs(absolute - witness.temperature_k), case.transfer_limit_k)
    return _Transfer(transfer, registration, FieldSample(mapped, absolute, absolute - site.reference_temperature_k))


def _combine(first: Check, second: Check) -> Check:
    for check in (first, second):
        if check.status not in ('pass', 'fail'):
            return check
    return max((first, second), key=lambda check: check.value)


def _heat_balance(case: ThermalCase, evidence: ThermalEvidence) -> Check:
    time = case.exposure.time_s
    storage = evidence.storage_rate_w
    inventory = evidence.inventory
    input_window = case.exposure.heat_input_window
    output_window = evidence.heat_output_window
    scope = 'declared_heat_balance' if time is None else 'interval_heat_balance'
    if time is None:
        if inventory is not None or output_window is not None or (_finite(storage) and storage != 0):
            return Check('invalid', reason='steady_state_storage', scope=scope)
    else:
        if inventory is None:
            return Check('missing', reason='heat_inventory_required', scope=scope)
        if (not isinstance(inventory, HeatInventory) or not _nonnegative(inventory.start_s)
                or not _finite(inventory.end_s) or not inventory.start_s < inventory.end_s == time
                or not all(map(_finite, (inventory.start_energy_j, inventory.end_energy_j)))):
            return Check('invalid', reason='invalid_heat_inventory', scope=scope)
        if input_window is None or output_window is None or inventory.control_volume_id is None:
            return Check('missing', reason='heat_accounting_window_required', scope=scope)
        inventory_window = HeatWindow(inventory.start_s, inventory.end_s, inventory.control_volume_id)
        if (not isinstance(output_window, HeatWindow) or not output_window.valid_for(time)
                or input_window != output_window or input_window != inventory_window):
            return Check('invalid', reason='heat_accounting_window_mismatch', scope=scope)
        if storage is not None:
            return Check('invalid', reason='storage_rate_from_inventory_required', scope=scope)
        # Subtract exactly before rounding so a large baseline cannot erase the change.
        stored_change = Fraction(inventory.end_energy_j) - Fraction(inventory.start_energy_j)
        try:
            # The change itself must be representable, as before exact subtraction.
            float(stored_change)
            storage = float(stored_change / (Fraction(inventory.end_s) - Fraction(inventory.start_s)))
        except OverflowError:
            storage = None
        if not _finite(storage):
            return Check('invalid', reason='invalid_heat_inventory', scope=scope)
    check = _energy(TrayCase(heat_in_w=case.exposure.heat_in_w, heat_out_w=evidence.heat_out_w,
                             storage_rate_w=storage, energy_limit_w=case.energy_limit_w))
    return replace(check, scope=scope)


def evaluate_thermal(case: ThermalCase | None, binding: StudyBinding, fit: Check,
                     evidence: ThermalEvidence | None) -> ThermalResult:
    def unavailable(status: str, reason: str) -> ThermalResult:
        check = Check(status, reason=reason)
        blocked = Check('blocked', reason=reason)
        return ThermalResult(check, check, check, blocked, blocked)

    if case is None:
        return unavailable('invalid', 'undeclared_thermal_case')
    if evidence is None:
        return unavailable('missing', 'thermal_evidence_missing')
    if (not isinstance(evidence, ThermalEvidence) or not _named(evidence.source_id)
            or (evidence.raw_report is not None and not isinstance(evidence.raw_report, bytes))):
        return unavailable('invalid', 'invalid_thermal_evidence')
    if evidence.binding != binding:
        return unavailable('stale', 'stale_thermal_evidence')
    energy = _heat_balance(case, evidence)

    motion = {case.tray.target.occurrence_id: evidence.tray_motion_mm,
              case.neighbor.target.occurrence_id: evidence.neighbor_motion_mm}
    if not all(map(_finite, motion.values())):
        invalid = Check('invalid', reason='invalid_gap_motion')
        blocked = Check('blocked', reason='invalid_gap_motion')
        return ThermalResult(energy, blocked, blocked, invalid, blocked)
    closure = evidence.tray_motion_mm - evidence.neighbor_motion_mm
    initial_gap = case.neighbor.coordinate_mm - case.tray.coordinate_mm
    gap = initial_gap - closure
    if not _finite(closure) or not _finite(gap):
        invalid = Check('invalid', reason='nonfinite_gap_motion')
        blocked = Check('blocked', reason='nonfinite_gap_motion')
        return ThermalResult(energy, blocked, blocked, invalid, blocked)

    def sample(site: GapSite, witness: FieldWitness) -> _Transfer:
        relative_motion = motion[site.target.occurrence_id] - motion[site.source.occurrence_id]
        return _map_site(site, witness, binding, relative_motion, case)

    tray, neighbor = sample(case.tray, evidence.tray), sample(case.neighbor, evidence.neighbor)
    transfer = replace(_combine(tray.value, neighbor.value), scope='declared_witness')
    registration = replace(_combine(tray.registration, neighbor.registration), scope='declared_witness')
    if min(initial_gap, gap) <= 0:
        one_way = Check('outside_one_way', abs(closure), reason='predicted_contact')
        clearance = Check('blocked', value=gap, reason='one_way')
    else:
        one_way, clearance = _clearance(TrayCase(
            initial_gap_mm=initial_gap, tray_displacement_mm=evidence.tray_motion_mm,
            neighbor_displacement_mm=evidence.neighbor_motion_mm, coupling_limit_mm=case.coupling_limit_mm,
            minimum_gap_mm=case.minimum_gap_mm,
        ), fit, energy, transfer, registration)
        if one_way.status == 'pass':
            # The declared translations have no field-to-motion model or article measurement.
            one_way = replace(one_way, status='unsupported', reason='unsupported_thermal_coupling')
            clearance = Check('blocked', value=gap, reason='unsupported_thermal_coupling')
    return ThermalResult(energy, transfer, registration, one_way, clearance, tray.sample, neighbor.sample)
