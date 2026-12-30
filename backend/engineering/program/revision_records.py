"""Persisted handoff from an accepted wide-beam job to delivered verification."""
from typing import Annotated, Literal

from pydantic import StringConstraints

from engineering.contracts import BundleIdentity, ContractModel, Sha256


_Id32 = Annotated[str, StringConstraints(pattern=r'^[0-9a-f]{32}$')]


class WideBeamDelivery(ContractModel):
    """The accepted publication and its approved candidate, linked to one revision."""

    schema_version: Literal['mirum_wide_beam_delivery_v1']
    job_id: _Id32
    revision_id: _Id32
    lifecycle: Literal['completed']
    outcome: Literal['accepted']
    brief_sha256: Sha256
    fixed_requirements_sha256: Sha256
    selected_candidate_sha256: Sha256
    bundle: BundleIdentity
