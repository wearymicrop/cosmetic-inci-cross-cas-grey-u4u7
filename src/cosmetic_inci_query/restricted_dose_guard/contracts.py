"""Data contracts for priority-ordered ingredient blocking and dosage checks."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class DoseCheckItem:
    """Single ingredient candidate with resolved INCI, CAS, and proposed concentration.

    ``associated_cas_numbers`` carries every registration number bridged by the
    alias equivalence class. ``cas_check_mode`` decides whether the guard checks
    only ``primary_cas`` (``ISOLATED``) or every associated number
    (``STRICT_MERGED``) so cross-CAS leaks cannot slip through the primary key.
    """

    span_id: str
    canonical_inci: str
    primary_cas: str
    percent_ww: float | None
    associated_cas_numbers: tuple[str, ...] = field(default_factory=tuple)
    cas_check_mode: str = "ISOLATED"  # "ISOLATED" | "STRICT_MERGED"


@dataclass(frozen=True)
class RuleDecision:
    """Evaluated outcome of one matching rule before priority resolution."""

    rule_id: str
    tier: str
    product_scope: str
    max_percent: float
    regulatory_priority: int
    priority_key: tuple[int, int, int, str]
    outcome: str  # "BLOCKED" | "DOSAGE_EXCEEDED" | "WARN_NEAR_LIMIT" | "PASS"
    reason_code: str
    detail: str


@dataclass(frozen=True)
class GuardVerdict:
    """Deterministic verdict for one ingredient after resolving rule conflicts."""

    span_id: str
    canonical_inci: str
    primary_cas: str
    percent_ww: float | None
    verdict: str  # "BLOCKED" | "DOSAGE_EXCEEDED" | "WARN_NEAR_LIMIT" | "PASS"
    winning_rule_id: str
    reason_code: str
    max_allowed_percent: float | None
    conflict_rules: tuple[RuleDecision, ...] = field(default_factory=tuple)
    has_rule_conflict: bool = False
    checked_cas_numbers: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class BlockTicket:
    """Aggregated formula guard ticket across individual ingredients and synergy groups."""

    ticket_id: str
    edition_id: str
    edition_digest: str
    product_type: str
    overall_verdict: str  # "BLOCKED" | "DOSAGE_EXCEEDED" | "WARN_NEAR_LIMIT" | "PASS"
    blocked_ingredients: tuple[str, ...]
    exceeded_ingredients: tuple[str, ...]
    synergy_violations: tuple[str, ...]
    item_verdicts: tuple[GuardVerdict, ...]
    reason_codes: tuple[str, ...]
