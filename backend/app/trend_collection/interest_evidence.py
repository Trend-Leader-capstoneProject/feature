"""Staging evidence contract and selection policy; no network or authority."""

from dataclasses import dataclass
from typing import Protocol

SELECTION_VERSION = "interest-selection-1"
EVIDENCE_CONTRACT_VERSION = "interest-evidence-1"
DISCOVERY_INTERVAL = 3


@dataclass(frozen=True, slots=True)
class EvidenceBinding:
    """Trusted caller's fixed provider identity and supported categories."""

    source_id: str
    policy_version: str
    category_pairs: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class EvidenceRequest:
    query: str
    category_pairs: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class EvidenceMatch:
    """Exact subject, one category and stable digest of verified source facts."""

    query: str
    parent_code: str
    child_name: str
    evidence_ref: str


class EvidenceResolver(Protocol):
    binding: EvidenceBinding

    def resolve(self, request: EvidenceRequest) -> EvidenceMatch | None:
        """One bounded attempt. None is a clean miss, not a transport error.

        A concrete provider must prove exact subject identity, unambiguous
        category and permitted field use. HTTP budgets and operational binding
        are separate provider-specific contracts.
        """
        ...


def pending_index(opportunity: int, *, direct: bool, count: int) -> int | None:
    """One-based source opportunity, not a global timer count.

    A stable pending list rotates. The future controller owns persistence.
    """
    if type(opportunity) is not int or opportunity < 1:
        raise ValueError("INVALID_INTEREST_OPPORTUNITY")
    if count == 0:
        return None
    if not direct:
        return (opportunity - 1) % count
    if opportunity % DISCOVERY_INTERVAL:
        return None
    return (opportunity // DISCOVERY_INTERVAL - 1) % count
