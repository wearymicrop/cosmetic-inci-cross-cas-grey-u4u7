"""Unit tests for alias_equiv_solver subpackage."""

from __future__ import annotations

import random
import unittest

from cosmetic_inci_query.alias_equiv_solver import AliasEdge, AliasEquivSolverService
from cosmetic_inci_query.inci_span_parser import InciSpanParserService


class TestAliasEquivSolver(unittest.TestCase):
    """Order-invariant Union-Find and fuzzy alias correction tests."""

    def setUp(self) -> None:
        self.base_edges = [
            AliasEdge("烟酰胺", "NIACINAMIDE", "CN_STD", "INCI", "98-92-0"),
            AliasEdge("VB3", "烟酰胺", "COLLOQUIAL", "CN_STD", "98-92-0"),
            AliasEdge("维生素B3", "VB3", "COLLOQUIAL", "COLLOQUIAL", "98-92-0"),
            AliasEdge("Nicotinamide", "NIACINAMIDE", "TRADE", "INCI", "98-92-0"),
            AliasEdge("水杨酸", "SALICYLIC ACID", "CN_STD", "INCI", "69-72-7"),
            AliasEdge("BHA", "水杨酸", "COLLOQUIAL", "CN_STD", "69-72-7"),
        ]

    def test_order_invariant_union_find_representative(self) -> None:
        """Shuffling alias edges produces identical equivalence classes and representatives."""
        s1 = AliasEquivSolverService(edges=self.base_edges)
        shuffled = list(self.base_edges)
        rng = random.Random(5302)
        for _ in range(5):
            rng.shuffle(shuffled)
            s2 = AliasEquivSolverService(edges=shuffled)
            self.assertEqual(s1.classes(), s2.classes())
            self.assertEqual(
                s1.resolve_term("维生素B3").canonical_inci,
                s2.resolve_term("维生素B3").canonical_inci,
            )
            self.assertEqual(s2.resolve_term("VB3").canonical_inci, "NIACINAMIDE")

    def test_cas_priority_overrides_inci_when_present(self) -> None:
        """Higher-tier CAS node becomes canonical representative deterministically."""
        edges = [
            AliasEdge("98-92-0", "NIACINAMIDE", "CAS", "INCI", "98-92-0"),
            AliasEdge("VB3", "NIACINAMIDE", "COLLOQUIAL", "INCI", "98-92-0"),
        ]
        solver = AliasEquivSolverService(edges=edges)
        res = solver.resolve_term("VB3")
        self.assertEqual(res.canonical_inci, "98-92-0")

    def test_cas_conflict_detection_across_noisy_bridge(self) -> None:
        """Bridging two distinct CAS numbers emits ALIAS_CAS_CONFLICT diagnostic."""
        edges = self.base_edges + [
            AliasEdge("水杨酸乙基己酯", "SALICYLIC ACID", "TRADE", "INCI", "118-60-5"),
        ]
        solver = AliasEquivSolverService(edges=edges)
        res = solver.resolve_term("BHA")
        self.assertIn("ALIAS_CAS_CONFLICT", res.diagnostics)
        cls_obj = solver.classes()[res.canonical_inci]
        self.assertTrue(cls_obj.has_cas_conflict)
        self.assertEqual(cls_obj.cas_numbers, ("118-60-5", "69-72-7"))

    def test_fuzzy_edit_correction_for_misspelled_inci(self) -> None:
        """Misspelled INCI term within edit distance 2 resolves via FUZZY_EDIT."""
        solver = AliasEquivSolverService(edges=self.base_edges)
        res = solver.resolve_term("NIACINAMID")
        self.assertEqual(res.match_mode, "FUZZY_EDIT")
        self.assertEqual(res.canonical_inci, "NIACINAMIDE")
        self.assertIn("FUZZY_CORRECTED", res.diagnostics)

    def test_unresolved_unknown_term_returns_diagnostic(self) -> None:
        """Completely unknown compound returns UNRESOLVED with UNRESOLVED_ALIAS code."""
        solver = AliasEquivSolverService(edges=self.base_edges)
        res = solver.resolve_term("XYZZY_UNKNOWN_POLYMER")
        self.assertEqual(res.match_mode, "UNRESOLVED")
        self.assertEqual(res.confidence, 0.0)
        self.assertIn("UNRESOLVED_ALIAS", res.diagnostics)

    def test_resolve_parse_result_preserves_concentrations(self) -> None:
        """Resolved mappings from SpanParseResult preserve extracted concentrations."""
        parser = InciSpanParserService()
        solver = AliasEquivSolverService(edges=self.base_edges)
        parsed = parser.parse_query("VB3 5% + BHA 1.5% 精华")
        mappings = solver.resolve_parse_result(parsed)
        self.assertEqual([m.canonical_inci for m in mappings], ["NIACINAMIDE", "SALICYLIC ACID"])
        self.assertAlmostEqual(mappings[0].percent_ww or 0.0, 5.0)
        self.assertAlmostEqual(mappings[1].percent_ww or 0.0, 1.5)

    def test_cross_cas_bridge_keeps_all_associated_numbers(self) -> None:
        """Bridged class keeps every associated CAS plus candidates and conflict status."""
        edges = self.base_edges + [
            AliasEdge("水杨酸乙基己酯", "SALICYLIC ACID", "TRADE", "INCI", "118-60-5"),
        ]
        solver = AliasEquivSolverService(edges=edges)
        res = solver.resolve_term("BHA")
        self.assertEqual(res.associated_cas_numbers, ("118-60-5", "69-72-7"))
        self.assertEqual(res.primary_cas, "118-60-5")
        self.assertEqual(res.conflict_status, "CAS_CONFLICT")
        self.assertIn("SALICYLIC ACID", res.candidate_materials)
        self.assertIn("水杨酸乙基己酯", res.candidate_materials)

    def test_conflict_mapping_confidence_never_full_score(self) -> None:
        """Exact match on a CAS-conflicted class is capped below full confidence."""
        edges = self.base_edges + [
            AliasEdge("水杨酸乙基己酯", "SALICYLIC ACID", "TRADE", "INCI", "118-60-5"),
        ]
        solver = AliasEquivSolverService(edges=edges)
        conflicted = solver.resolve_term("水杨酸")
        self.assertEqual(conflicted.match_mode, "EXACT_UNION_FIND")
        self.assertLess(conflicted.confidence, 1.0)
        self.assertAlmostEqual(conflicted.confidence, solver.conflict_confidence_cap)
        clean = solver.resolve_term("VB3")
        self.assertEqual(clean.confidence, 1.0)
        self.assertEqual(clean.conflict_status, "NONE")

    def test_evidence_strength_adjudicates_cas_check_mode(self) -> None:
        """Strong exact evidence selects STRICT_MERGED; weak fuzzy evidence selects ISOLATED."""
        solver = AliasEquivSolverService(edges=self.base_edges)
        exact = solver.resolve_term("BHA")
        self.assertEqual(exact.cas_check_mode, "STRICT_MERGED")
        weak_fuzzy = solver.resolve_term("水杨算")
        self.assertEqual(weak_fuzzy.match_mode, "FUZZY_EDIT")
        self.assertLess(weak_fuzzy.confidence, solver.strict_merge_min_confidence)
        self.assertEqual(weak_fuzzy.cas_check_mode, "ISOLATED")

    def test_graph_digest_changes_on_upstream_edge_ingestion(self) -> None:
        """Alias graph digest is deterministic but changes when upstream edges change."""
        solver = AliasEquivSolverService(edges=self.base_edges)
        digest_before = solver.graph_digest()
        rebuilt = AliasEquivSolverService(edges=list(self.base_edges))
        self.assertEqual(digest_before, rebuilt.graph_digest())
        solver.ingest_edges([AliasEdge("水杨酸乙基己酯", "SALICYLIC ACID", "TRADE", "INCI", "118-60-5")])
        self.assertNotEqual(digest_before, solver.graph_digest())


if __name__ == "__main__":
    unittest.main()
