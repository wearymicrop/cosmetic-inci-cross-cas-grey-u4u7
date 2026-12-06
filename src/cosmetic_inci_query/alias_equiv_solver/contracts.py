"""Data contracts for cosmetic ingredient alias equivalence resolution."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class AliasEdge:
    """Undirected equivalence edge between two ingredient names or codes."""

    src: str
    dst: str
    src_tier: str = "COLLOQUIAL"
    dst_tier: str = "INCI"
    cas: str = ""


@dataclass(frozen=True)
class EquivClass:
    """Canonicalized equivalence cluster with deterministic representative."""

    representative: str
    representative_tier: str
    cas_numbers: tuple[str, ...]
    members: tuple[str, ...]
    has_cas_conflict: bool = False
    conflict_code: str = ""


@dataclass(frozen=True)
class CanonicalMapping:
    """Resolution outcome for a single parsed query span.

    Cross-CAS bridged classes keep every associated registration number in
    ``associated_cas_numbers`` (never just the first), all candidate raw
    materials in ``candidate_materials``, and an explicit ``conflict_status``
    so downstream guard/ranker/audit stages can reconcile the correction.
    """

    span_id: str
    raw_surface: str
    normalized_term: str
    canonical_inci: str
    primary_cas: str
    match_mode: str  # "EXACT_UNION_FIND" | "FUZZY_EDIT" | "UNRESOLVED"
    confidence: float
    percent_ww: float | None
    equiv_members: tuple[str, ...] = field(default_factory=tuple)
    diagnostics: tuple[str, ...] = field(default_factory=tuple)
    associated_cas_numbers: tuple[str, ...] = field(default_factory=tuple)
    candidate_materials: tuple[str, ...] = field(default_factory=tuple)
    conflict_status: str = "NONE"  # "NONE" | "CAS_CONFLICT"
    cas_check_mode: str = "ISOLATED"  # "ISOLATED" | "STRICT_MERGED"


@dataclass(frozen=True)
class AliasGraphStats:
    """Summary of Union-Find equivalence graph construction."""

    total_nodes: int
    total_classes: int
    cas_conflict_classes: int
    edge_count: int
