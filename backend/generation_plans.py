"""Short-lived previews for the single-process generation API."""

import secrets
import time
from dataclasses import dataclass, field, replace
from threading import Lock
from typing import Literal

from schemas import AssemblyManifest, DesignRequirements


@dataclass(frozen=True)
class PlanBinding:
    session_digest: bytes = field(repr=False)
    provider: Literal["chatgpt", "gemini"]
    model: str | None
    prompt: str = field(repr=False)


@dataclass(frozen=True)
class GenerationPlan:
    requirements: DesignRequirements | None = field(repr=False)
    manifest: AssemblyManifest = field(repr=False)
    # J1: the typed record shown in the plan preview. Generating from this plan is the review.
    record: object | None = field(default=None, repr=False)


class GenerationPlans:
    def __init__(self, max_plans: int = 256):
        self._max_plans = max_plans
        self._entries: dict[str, tuple[float, PlanBinding, GenerationPlan]] = {}
        self._lock = Lock()

    def _prune(self, now: float) -> None:
        for plan_id, (expires, _, _) in list(self._entries.items()):
            if expires <= now:
                del self._entries[plan_id]

    def store(self, binding: PlanBinding, plan: GenerationPlan, *, ttl: float) -> str:
        plan_id = secrets.token_urlsafe(32)
        with self._lock:
            now = time.monotonic()
            self._prune(now)
            if len(self._entries) >= self._max_plans:
                del self._entries[next(iter(self._entries))]
            self._entries[plan_id] = (now + ttl, binding, plan)
        return plan_id

    def lookup(self, plan_id: str, binding: PlanBinding) -> GenerationPlan | None:
        with self._lock:
            self._prune(time.monotonic())
            entry = self._entries.get(plan_id)
        if entry is None or entry[1] != binding:
            return None
        plan = entry[2]
        # A generation can refine its manifest. Keep the preview intact for retries.
        # replace() carries every other field, including the reviewed record (frozen, so shared).
        return replace(
            plan,
            requirements=plan.requirements.model_copy(deep=True) if plan.requirements is not None else None,
            manifest=plan.manifest.model_copy(deep=True),
        )
