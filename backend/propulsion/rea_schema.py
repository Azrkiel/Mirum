"""Deterministic Domain F routing vocabulary for the classifier.

The requirements agent asks for ``specs.PropulsionSpec`` through the ordinary
``DesignRequirements`` JSON schema, so there is no separate schema here.
"""

from __future__ import annotations

import re


# ---------------------------------------------------------------------------
# Classifier vocabulary (two-tier, used by ``mentions_propulsion``)
# ---------------------------------------------------------------------------
# Two tiers so benign homographs ("bell crank", "bellhousing", "throat lozenge",
# "air duct", "inlet manifold") do not force Domain F:
#   * strong tokens — a single occurrence routes to propulsion. Matched as a
#     plain substring (so plurals like "nozzles"/"nacelles" still hit). None of
#     these is a prefix of a common non-propulsion word.
#   * weak tokens — ambiguous single words that also appear in unrelated parts.
#     Matched as whole words and only corroborated: one weak hit is NOT enough;
#     routing needs a strong hit or >= 2 distinct weak hits (e.g. "throat" + "bell").
_STRONG_PROPULSION_VOCAB: tuple[str, ...] = (
    "nozzle",
    "de laval",
    "converging-diverging",
    "convergent-divergent",
    "combustion chamber",
    "thrust chamber",
    "afterburner",
    "nacelle",
    "inlet duct",
    "fuel inlet",
    "oxidizer inlet",
    "injector",
    "bypass ratio",
    "fan face",
    "highlight radius",
)

_WEAK_PROPULSION_VOCAB: tuple[str, ...] = (
    "throat",
    "bell",
    "cowl",
    "cowling",
    "inlet",
    "duct",
    "dome",
)

# Public, ordered vocabulary kept for the classifier's reasoning string and any
# external callers that iterate it.
PROPULSION_VOCAB: tuple[str, ...] = (
    _STRONG_PROPULSION_VOCAB + _WEAK_PROPULSION_VOCAB
)


def _whole_word_present(token: str, text: str) -> bool:
    """True if ``token`` occurs as a standalone word, not a prefix of a longer
    word (so 'bell' does not match 'bellhousing', 'cowl' not 'cowlick')."""
    return re.search(rf"\b{re.escape(token)}\b", text) is not None


def mentions_propulsion(text: str) -> bool:
    """Cheap two-tier keyword trigger used by the REA and classifier alike.

    A single strong token routes to Domain F. Weak, ambiguous tokens count only
    when corroborated: a strong hit, or at least two distinct weak hits
    (e.g. 'throat' + 'bell'), is required. This stops benign homographs
    ('bell crank', 'bellhousing', 'throat lozenge', 'air duct') from forcing the
    propulsion domain.
    """
    lo = text.lower()
    if any(token in lo for token in _STRONG_PROPULSION_VOCAB):
        return True
    weak_hits = sum(1 for token in _WEAK_PROPULSION_VOCAB if _whole_word_present(token, lo))
    return weak_hits >= 2
