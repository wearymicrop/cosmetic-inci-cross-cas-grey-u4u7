"""Service facade for priority-ordered cosmetic ingredient dosage and banlist guard."""

from __future__ import annotations

from typing import Any

from cosmetic_inci_query.alias_equiv_solver.contracts import CanonicalMapping
from cosmetic_inci_query.banlist_vocab_store.contracts import BanlistSnapshot, IngredientRule
from cosmetic_inci_query.banlist_vocab_store.service import BanlistVocabStoreService
from cosmetic_inci_query.restricted_dose_guard.contracts import BlockTicket, DoseCheckItem, GuardVerdict
from cosmetic_inci_query.restricted_dose_guard.priority_resolver import (
    check_synergy_groups,
    resolve_ingredient_rules,
    worst_verdict,
)


class RestrictedDoseGuardService:
    """Evaluate resolved INCI ingredients against versioned banlist snapshots."""

    def __init__(
        self,
        vocab_store: BanlistVocabStoreService | None = None,
        policy: dict[str, Any] | None = None,
    ) -> None:
        self.vocab_store = vocab_store
        cfg = (policy or {}).get("dose_guard", {})
        self.near_limit_ratio = float(cfg.get("near_limit_ratio", 0.85))
        self.synergy_caps = {
            str(k).upper(): float(v)
            for k, v in dict(cfg.get("synergy_groups", {"SALICYLATES": 2.0, "PARABENS": 0.8})).items()
        }

    @staticmethod
    def cas_check_scope(item: DoseCheckItem) -> tuple[str, ...]:
        """Compute the deterministic CAS scope the guard must check for an item.

        ``STRICT_MERGED`` keeps the primary number plus every associated
        registration number (duplicates removed, order stable); ``ISOLATED``
        restricts checking to the primary number only.
        """
        if item.cas_check_mode == "STRICT_MERGED":
            merged: list[str] = []
            for cas in (item.primary_cas, *item.associated_cas_numbers):
                clean = cas.strip()
                if clean and clean not in merged:
                    merged.append(clean)
            return tuple(merged)
        return (item.primary_cas.strip(),) if item.primary_cas.strip() else ()

    def _collect_rules(
        self,
        snapshot: BanlistSnapshot,
        canonical_inci: str,
        cas_scope: tuple[str, ...],
    ) -> list[IngredientRule]:
        """Find all candidate rules matching the INCI name or any CAS in scope."""
        if self.vocab_store is not None:
            seen: dict[str, IngredientRule] = {}
            for cas in cas_scope or ("",):
                for rule in self.vocab_store.lookup_rules(snapshot, canonical_inci, cas):
                    seen[rule.rule_id] = rule
            return [seen[k] for k in sorted(seen)]
        seen_local: dict[str, IngredientRule] = {}
        for r in snapshot.by_inci.get(canonical_inci, ()):
            seen_local[r.rule_id] = r
        for cas in cas_scope:
            for r in snapshot.by_cas.get(cas, ()):
                seen_local[r.rule_id] = r
        return [seen_local[k] for k in sorted(seen_local)]

    def evaluate_items(
        self,
        items: list[DoseCheckItem],
        snapshot: BanlistSnapshot,
        product_type: str = "leave_on",
        ticket_id: str = "TKT-001",
    ) -> BlockTicket:
        """Evaluate candidate ingredients against snapshot rules with deterministic conflict ordering."""
        verdicts: list[GuardVerdict] = []
        cas_scope_by_span: dict[str, tuple[str, ...]] = {}
        for item in items:
            cas_scope = self.cas_check_scope(item)
            cas_scope_by_span[item.span_id] = cas_scope
            cand_rules = self._collect_rules(snapshot, item.canonical_inci, cas_scope)
            verdicts.append(
                resolve_ingredient_rules(
                    item=item,
                    candidate_rules=cand_rules,
                    product_type=product_type,
                    near_limit_ratio=self.near_limit_ratio,
                    checked_cas=cas_scope,
                )
            )

        synergy_violations = check_synergy_groups(
            items, snapshot, product_type, self.synergy_caps, cas_scope_by_span=cas_scope_by_span
        )
        all_outcomes = [v.verdict for v in verdicts]
        if synergy_violations:
            all_outcomes.append("DOSAGE_EXCEEDED")
        overall = worst_verdict(all_outcomes)

        blocked = tuple(sorted({v.canonical_inci for v in verdicts if v.verdict == "BLOCKED"}))
        exceeded = tuple(sorted({v.canonical_inci for v in verdicts if v.verdict == "DOSAGE_EXCEEDED"}))
        reason_codes = tuple(sorted({v.reason_code for v in verdicts} | set(synergy_violations)))
        return BlockTicket(
            ticket_id=ticket_id,
            edition_id=snapshot.edition_id,
            edition_digest=snapshot.snapshot_digest,
            product_type=product_type,
            overall_verdict=overall,
            blocked_ingredients=blocked,
            exceeded_ingredients=exceeded,
            synergy_violations=tuple(synergy_violations),
            item_verdicts=tuple(verdicts),
            reason_codes=reason_codes,
        )

    def evaluate_mappings(
        self,
        mappings: list[CanonicalMapping],
        snapshot: BanlistSnapshot,
        product_type: str = "leave_on",
        ticket_id: str = "TKT-001",
    ) -> BlockTicket:
        """Convert CanonicalMapping records from AliasEquivSolverService and evaluate guard rules.

        Every associated registration number and the evidence-adjudicated check
        mode propagate into the guard so cross-CAS bridged aliases are verified
        against all linked numbers, never just the primary one.
        """
        items = [
            DoseCheckItem(
                span_id=m.span_id,
                canonical_inci=m.canonical_inci,
                primary_cas=m.primary_cas,
                percent_ww=m.percent_ww,
                associated_cas_numbers=m.associated_cas_numbers,
                cas_check_mode=m.cas_check_mode,
            )
            for m in mappings
        ]
        return self.evaluate_items(items=items, snapshot=snapshot, product_type=product_type, ticket_id=ticket_id)
