"""Service facade for alias equivalence graph construction and span canonicalization."""

from __future__ import annotations

from typing import Any

from cosmetic_inci_query.alias_equiv_solver.contracts import (
    AliasEdge,
    AliasGraphStats,
    CanonicalMapping,
    EquivClass,
)
from cosmetic_inci_query.alias_equiv_solver.union_find_graph import (
    CanonicalUnionFind,
    fuzzy_match_term,
    normalize_alias_key,
)
from cosmetic_inci_query.core.lexicon_db import compute_payload_sha256
from cosmetic_inci_query.inci_span_parser.contracts import SpanParseResult


class AliasEquivSolverService:
    """Resolve colloquial cosmetic ingredient terms to standard INCI equivalence classes."""

    def __init__(
        self,
        edges: list[AliasEdge] | None = None,
        policy: dict[str, Any] | None = None,
    ) -> None:
        cfg = (policy or {}).get("alias_solver", {})
        self.min_jaccard = float(cfg.get("fuzzy_min_jaccard", 0.42))
        self.max_edit = int(cfg.get("max_edit_distance", 2))
        self.tier_order = list(cfg.get("canonical_tier_order", ["CAS", "INCI", "CN_STD", "TRADE", "COLLOQUIAL"]))
        # CAS-conflicted mappings may never keep full confidence
        self.conflict_confidence_cap = float(cfg.get("conflict_confidence_cap", 0.6))
        # Evidence threshold adjudicating isolated vs strict-merged cross-CAS checking
        self.strict_merge_min_confidence = float(cfg.get("strict_merge_min_confidence", 0.8))
        self._uf = CanonicalUnionFind(tier_order=self.tier_order)
        self._classes: dict[str, EquivClass] = {}
        self._member_to_rep: dict[str, str] = {}
        if edges:
            self.ingest_edges(edges)

    @classmethod
    def from_edge_dicts(
        cls,
        edge_dicts: list[dict[str, Any]],
        policy: dict[str, Any] | None = None,
    ) -> AliasEquivSolverService:
        """Build solver directly from JSON edge records."""
        edges = [
            AliasEdge(
                src=str(item["src"]),
                dst=str(item["dst"]),
                src_tier=str(item.get("src_tier", "COLLOQUIAL")),
                dst_tier=str(item.get("dst_tier", "INCI")),
                cas=str(item.get("cas", "")),
            )
            for item in edge_dicts
        ]
        return cls(edges=edges, policy=policy)

    def ingest_edges(self, edges: list[AliasEdge]) -> AliasGraphStats:
        """Insert alias edges into Union-Find and rebuild deterministic class tables."""
        for edge in edges:
            self._uf.union(edge)
        self._classes = self._uf.build_classes()
        self._member_to_rep = {
            member: rep
            for rep, eq_cls in self._classes.items()
            for member in eq_cls.members
        }
        return self._uf.stats(self._classes)

    def classes(self) -> dict[str, EquivClass]:
        """Return canonical equivalence classes keyed by representative."""
        return dict(self._classes)

    def graph_digest(self) -> str:
        """Deterministic SHA-256 over equivalence classes, CAS bridges, and conflicts.

        Any upstream edge ingestion changes the digest, letting downstream
        ranker caches invalidate instead of silently reusing stale rewrites.
        """
        payload = [
            {
                "representative": eq.representative,
                "members": list(eq.members),
                "cas_numbers": list(eq.cas_numbers),
                "has_cas_conflict": eq.has_cas_conflict,
            }
            for _, eq in sorted(self._classes.items())
        ]
        return compute_payload_sha256(payload)

    def _adjudicate_cas_check_mode(self, match_evidence: float) -> str:
        """Decide cross-CAS guard scope from match evidence strength.

        Strong evidence (exact union-find hit or high-scoring fuzzy match)
        selects ``STRICT_MERGED`` so the guard checks every associated
        registration number and leaks are plugged; weak evidence selects
        ``ISOLATED`` so a shaky bridge cannot falsely kill a clean ingredient.
        """
        return "STRICT_MERGED" if match_evidence >= self.strict_merge_min_confidence else "ISOLATED"

    def _mapping_from_class(
        self,
        eq_cls: EquivClass,
        span_id: str,
        surface: str,
        norm: str,
        match_mode: str,
        match_evidence: float,
        percent_ww: float | None,
        diagnostics: tuple[str, ...],
    ) -> CanonicalMapping:
        """Build a reconcilable mapping keeping all associated CAS and conflict state."""
        confidence = match_evidence
        conflict_status = "NONE"
        if eq_cls.has_cas_conflict:
            conflict_status = "CAS_CONFLICT"
            confidence = min(confidence, self.conflict_confidence_cap)
        return CanonicalMapping(
            span_id=span_id,
            raw_surface=surface,
            normalized_term=norm,
            canonical_inci=eq_cls.representative,
            primary_cas=eq_cls.cas_numbers[0] if eq_cls.cas_numbers else "",
            match_mode=match_mode,
            confidence=round(confidence, 4),
            percent_ww=percent_ww,
            equiv_members=eq_cls.members,
            diagnostics=diagnostics,
            associated_cas_numbers=eq_cls.cas_numbers,
            candidate_materials=eq_cls.members,
            conflict_status=conflict_status,
            cas_check_mode=self._adjudicate_cas_check_mode(match_evidence),
        )

    def resolve_term(
        self,
        term: str,
        span_id: str = "SP-00",
        raw_surface: str | None = None,
        percent_ww: float | None = None,
    ) -> CanonicalMapping:
        """Resolve a single term to its canonical INCI representative."""
        norm = normalize_alias_key(term)
        surface = raw_surface if raw_surface is not None else term
        if norm in self._member_to_rep:
            rep = self._member_to_rep[norm]
            eq_cls = self._classes[rep]
            diags = (eq_cls.conflict_code,) if eq_cls.has_cas_conflict else ()
            return self._mapping_from_class(
                eq_cls=eq_cls,
                span_id=span_id,
                surface=surface,
                norm=norm,
                match_mode="EXACT_UNION_FIND",
                match_evidence=1.0,
                percent_ww=percent_ww,
                diagnostics=diags,
            )

        matched_alias, score = fuzzy_match_term(
            norm,
            list(self._member_to_rep.keys()),
            min_jaccard=self.min_jaccard,
            max_edit=self.max_edit,
        )
        if matched_alias is not None:
            rep = self._member_to_rep[matched_alias]
            eq_cls = self._classes[rep]
            diags = ("FUZZY_CORRECTED",) + ((eq_cls.conflict_code,) if eq_cls.has_cas_conflict else ())
            return self._mapping_from_class(
                eq_cls=eq_cls,
                span_id=span_id,
                surface=surface,
                norm=norm,
                match_mode="FUZZY_EDIT",
                match_evidence=score,
                percent_ww=percent_ww,
                diagnostics=diags,
            )

        return CanonicalMapping(
            span_id=span_id,
            raw_surface=surface,
            normalized_term=norm,
            canonical_inci=norm,
            primary_cas="",
            match_mode="UNRESOLVED",
            confidence=0.0,
            percent_ww=percent_ww,
            equiv_members=(),
            diagnostics=("UNRESOLVED_ALIAS",),
            associated_cas_numbers=(),
            candidate_materials=(),
            conflict_status="NONE",
            cas_check_mode="ISOLATED",
        )

    def resolve_parse_result(self, parse_result: SpanParseResult) -> list[CanonicalMapping]:
        """Resolve all parsed ingredient spans from InciSpanParserService."""
        return [
            self.resolve_term(
                term=span.normalized_text,
                span_id=span.span_id,
                raw_surface=span.raw_surface,
                percent_ww=span.concentration.percent_ww if span.concentration else None,
            )
            for span in parse_result.ingredient_terms
        ]
