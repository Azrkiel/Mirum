"""Short-lived previews for the single-process generation API."""

import secrets
import time
from dataclasses import dataclass, field
from threading import Lock

from schemas import AssemblyManifest, DesignRequirements


@dataclass(frozen=True)
class PlanBinding:
    session_digest: bytes = field(repr=False)
    model: str
    prompt: str = field(repr=False)
    references: tuple = ()  # (file id, role) pairs; a plan made from other files is another plan
    study_attempt: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class GenerationPlan:
    requirements: DesignRequirements | None = field(repr=False)
    manifest: AssemblyManifest = field(repr=False)
    # Attached files as read for the preview, and the sizes the user's own text gave before they were added.
    references: "ReferenceContext | None" = field(default=None, repr=False)  # noqa: F821
    stated_dimensions: dict | None = field(default=None, repr=False)


class GenerationPlans:
    def __init__(self, max_plans: int = 256, max_file_bytes: int = 256 * 1024**2):
        self._max_plans = max_plans
        self._max_file_bytes = max_file_bytes
        self._entries: dict[str, tuple[float, PlanBinding, GenerationPlan]] = {}
        self._lock = Lock()

    def _prune(self, now: float) -> None:
        for plan_id, (expires, _, _) in list(self._entries.items()):
            if expires <= now:
                del self._entries[plan_id]

    def _drop_oldest_files(self) -> None:
        """Plans keep the pictures of their files alive, so those are bounded here too. The newest plan stays."""
        while True:
            holding = [k for k, (_, _, plan) in self._entries.items() if plan.references is not None]
            files = {id(f.reference): f.reference.size for k in holding for f in self._entries[k][2].references.files}
            if len(holding) < 2 or sum(files.values()) <= self._max_file_bytes:
                return
            del self._entries[holding[0]]

    def purge(self) -> None:
        with self._lock:
            self._prune(time.monotonic())

    def store(self, binding: PlanBinding, plan: GenerationPlan, *, ttl: float) -> str:
        plan_id = secrets.token_urlsafe(32)
        with self._lock:
            now = time.monotonic()
            self._prune(now)
            if len(self._entries) >= self._max_plans:
                del self._entries[next(iter(self._entries))]
            self._entries[plan_id] = (now + ttl, binding, plan)
            self._drop_oldest_files()
        return plan_id

    def discard(self, plan_id: str, binding: PlanBinding) -> None:
        with self._lock:
            entry = self._entries.get(plan_id)
            if entry is not None and entry[1] == binding:
                del self._entries[plan_id]

    def lookup(self, plan_id: str, binding: PlanBinding) -> GenerationPlan | None:
        with self._lock:
            self._prune(time.monotonic())
            entry = self._entries.get(plan_id)
        if entry is None or entry[1] != binding:
            return None
        plan = entry[2]
        # A generation can refine its manifest. Keep the preview intact for retries.
        return GenerationPlan(
            plan.requirements.model_copy(deep=True) if plan.requirements is not None else None,
            plan.manifest.model_copy(deep=True),
            references=plan.references,  # immutable
            stated_dimensions=dict(plan.stated_dimensions) if plan.stated_dimensions is not None else None,
        )
