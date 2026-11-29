"""Live end-to-end RAG accuracy, Zero-Token Gate, Cache, RoleShield, GuardLLM & SQL tests."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services import ai_client, guardllm, schemalens, supabase_client  # noqa: E402
from services.embeddings import embed_query  # noqa: E402
from scripts.seed_demo import build_data_dictionary_xlsx  # noqa: E402


class TestRAGAccuracyLive(unittest.TestCase):
    """Requires live Supabase (with hybrid migration applied & seeded) + Groq API."""

    @classmethod
    def setUpClass(cls) -> None:
        if not supabase_client.is_configured() or not ai_client.is_configured():
            raise unittest.SkipTest("Supabase or Groq credentials not configured.")
        res = supabase_client.switch_demo_role("Product")
        token = res.get("access_token")
        client = supabase_client.get_client(token)
        try:
            qvec = embed_query("CV CMR")
            client.rpc(
                "match_documents_hybrid_rls",
                {"query_text": "CV CMR", "query_embedding": qvec, "match_count": 1, "active_role": "Product"},
            ).execute()
        except Exception as exc:
            raise unittest.SkipTest(
                f"Hybrid migration RPC not yet applied in Supabase SQL Editor: {exc}"
            )

    def _run_as_role(self, role: str, query: str) -> tuple[str, dict | None]:
        """Simulate the full Tab 1 GuardLLM/RoleShield + 3-Tier Enterprise Router pipeline."""
        if ai_client.is_greeting_query(query):
            return "GREETING", {
                "answer": ai_client.GREETING_RESPONSE,
                "citations": [],
                "tokens_used": 0,
                "refused": False,
            }

        auth = supabase_client.switch_demo_role(role)
        token = auth.get("access_token")
        orig_get_token = supabase_client.get_active_token
        supabase_client.get_active_token = lambda: token
        try:
            qvec = embed_query(query)
            if supabase_client.check_restricted_match_exists(qvec, active_role=role):
                return "ROLESHIELD_BLOCKED", None
            chunks = supabase_client.match_documents_hybrid_rls(
                query, qvec, match_count=6, active_role=role
            )
            tier, relevant = ai_client.route_query_tier(query, chunks)
            if tier == 1:
                ans = ai_client.answer_with_citations(query, relevant, role)
                return "ANSWERED", ans
            if tier == 2:
                ans = ai_client.answer_general_financial(query, user_role=role)
                return "GENERAL_FINANCIAL", ans
            return "OFF_TOPIC_REFUSED", {
                "answer": ai_client.OFF_TOPIC_REFUSAL_MESSAGE,
                "citations": [],
                "tokens_used": 0,
                "refused": True,
            }
        finally:
            supabase_client.get_active_token = orig_get_token

    def test_1_exact_acronym_recall_cv_cmr_and_rank_scale(self) -> None:
        ai_client.clear_qa_cache()
        expected_slides = {
            "What is CV CMR?": {1, 6},
            "approved rank scale": {6},
        }
        for query, valid_slides in expected_slides.items():
            outcome, res = self._run_as_role("Sales", query)
            self.assertEqual(outcome, "ANSWERED", f"Unexpected outcome for '{query}': {outcome}")
            self.assertIsNotNone(res)
            self.assertFalse(res["refused"])
            self.assertIn("[1]", res["answer"])
            top_cits = res["citations"][:3]
            self.assertTrue(
                any(
                    "CV CMR" in (c.get("doc_title") or "")
                    and int(c.get("page_or_slide", 0)) in valid_slides
                    for c in top_cits
                ),
                f"Expected slides {valid_slides} of CV CMR Master Pitch Deck for '{query}', got: {top_cits}",
            )

    def test_2_version_accuracy_cir_v5_dispute_resolution(self) -> None:
        ai_client.clear_qa_cache()
        outcome, res = self._run_as_role("Product", "CIR v5.0 dispute resolution")
        self.assertEqual(outcome, "ANSWERED")
        self.assertIsNotNone(res)
        self.assertIn("15-day", res["answer"].lower())
        self.assertTrue(
            any("v5.0" in str(c.get("doc_version", "")) for c in res["citations"][:2]),
            f"Expected CIR v5.0 in citations, got: {res['citations']}",
        )

    def test_3_roleshield_zero_leak_and_zero_groq_calls(self) -> None:
        orig_get_client = ai_client._get_groq_client
        with patch.object(ai_client, "_get_groq_client", side_effect=orig_get_client) as mock_groq:
            outcome_sales, res_sales = self._run_as_role("Sales", "internal scoring algorithm")
            self.assertEqual(outcome_sales, "ROLESHIELD_BLOCKED")
            self.assertIsNone(res_sales)
            self.assertEqual(
                mock_groq.call_count,
                0,
                "RoleShield block must trigger 0 Groq API calls",
            )

        outcome_prod, res_prod = self._run_as_role("Product", "internal scoring algorithm")
        self.assertEqual(outcome_prod, "ANSWERED")
        self.assertIsNotNone(res_prod)
        self.assertTrue(
            any(
                c.get("section_tag") == "INTERNAL_ALGO" and int(c.get("page_or_slide", 0)) == 7
                for c in res_prod["citations"]
            ),
            f"Expected Slide 7 [INTERNAL_ALGO] for Product, got: {res_prod['citations']}",
        )

    def test_4_off_topic_and_greeting_zero_groq_calls(self) -> None:
        orig_get_client = ai_client._get_groq_client
        with patch.object(ai_client, "_get_groq_client", side_effect=orig_get_client) as mock_groq:
            # Greeting short-circuit
            g_out, g_res = self._run_as_role("Sales", "hello")
            self.assertEqual(g_out, "GREETING")
            self.assertEqual(g_res["tokens_used"], 0)

            # Off-topic trivia / creative prompts
            for off_topic in (
                "Who won the cricket World Cup?",
                "Write a poem",
                "What is the cafeteria menu?",
                "Give me a pasta recipe",
            ):
                outcome, res = self._run_as_role("Sales", off_topic)
                self.assertEqual(outcome, "OFF_TOPIC_REFUSED", f"Expected Tier 3 refusal for '{off_topic}'")
                self.assertEqual(res["citations"], [])
                self.assertEqual(res["tokens_used"], 0)
                self.assertIn("transunion cibil", res["answer"].lower())

            self.assertEqual(
                mock_groq.call_count,
                0,
                "Greeting & off-topic KB Gate refusals must trigger 0 Groq API calls",
            )

    def test_5_guardllm_pii_shield_zero_raw_pan_logged(self) -> None:
        auth = supabase_client.switch_demo_role("Product")
        token = auth.get("access_token")
        orig_get_token = supabase_client.get_active_token
        supabase_client.get_active_token = lambda: token
        try:
            raw_pan = "ABCDE1234F"
            res = guardllm.check_input(
                f"Check dispute status for PAN {raw_pan}",
                mode="Mask",
                user_email=auth["profile"]["email"],
                user_role="Product",
                log_event=True,
            )
            self.assertTrue(res.had_pii)
            self.assertNotIn(raw_pan, res.masked_text)
            self.assertIn("[PAN_MASKED]", res.masked_text)

            logs = supabase_client.fetch_audit_logs(limit=10)
            for row in logs:
                self.assertNotIn(raw_pan, str(row.get("masked_input") or ""))
                self.assertNotIn(raw_pan, str(row.get("details") or ""))
        finally:
            supabase_client.get_active_token = orig_get_token

    def test_6_schemalens_sql_validator_and_preaggregation(self) -> None:
        auth = supabase_client.switch_demo_role("Analytics")
        token = auth.get("access_token")
        orig_get_token = supabase_client.get_active_token
        supabase_client.get_active_token = lambda: token
        try:
            meta = schemalens.parse_excel_dictionary(build_data_dictionary_xlsx())
            res = schemalens.run_safe_sql(
                "Total active balance by score band",
                meta,
                user_email=auth["profile"]["email"],
                user_role="Analytics",
            )
            self.assertTrue(res["validation_passed"], f"SQL validation failed: {res.get('validation_errors')}")
            sql_upper = res["sql"].upper()
            self.assertIn("CONSUMER_MASTER", sql_upper)
            self.assertIn("ACCOUNT_SUMMARY", sql_upper)
            self.assertIn("GROUP BY", sql_upper)
        finally:
            supabase_client.get_active_token = orig_get_token

    def test_7_fast_model_tier_concise_answer_and_zero_token_cache_hit(self) -> None:
        ai_client.clear_qa_cache()
        query = "What is the approved CV CMR rank scale?"
        expected_fast_model = ai_client.get_model_id("fast")

        outcome1, res1 = self._run_as_role("Sales", query)
        self.assertEqual(outcome1, "ANSWERED")
        self.assertEqual(res1["model"], expected_fast_model)
        self.assertFalse(res1["cached"])
        self.assertGreater(res1["tokens_used"], 0)
        self.assertIn("[1]", res1["answer"])
        print(f"\n[Token Spend Check] Fast model '{expected_fast_model}' used {res1['tokens_used']} total tokens on 1st call.")

        # Second identical call must hit cache with 0 Groq API calls and 0 tokens
        orig_get_client = ai_client._get_groq_client
        with patch.object(ai_client, "_get_groq_client", side_effect=orig_get_client) as mock_groq:
            outcome2, res2 = self._run_as_role("Sales", query)
            self.assertEqual(outcome2, "ANSWERED")
            self.assertTrue(res2["cached"])
            self.assertEqual(res2["tokens_used"], 0)
            self.assertEqual(res2["answer"], res1["answer"])
            self.assertEqual(mock_groq.call_count, 0, "Cache hit must trigger 0 Groq API calls")

    def test_8_groq_grounded_qa_and_caching(self) -> None:
        ai_client.clear_qa_cache()
        query = "What is the approved CV CMR rank scale?"
        qvec = embed_query(query)
        chunks = supabase_client.match_documents_hybrid_rls(
            query, qvec, match_count=3, active_role="Sales"
        )
        relevant = ai_client.filter_relevant_chunks(query, chunks)

        # 1. Live Groq grounded completion
        res_groq = ai_client.answer_with_citations(query, relevant, "Sales", use_cache=True)
        self.assertEqual(res_groq["provider_used"], "Groq")
        self.assertIn("[1]", res_groq["answer"])

        # 2. Second identical query hits local cache (0 tokens)
        res_cached = ai_client.answer_with_citations(query, relevant, "Sales", use_cache=True)
        self.assertTrue(res_cached["cached"])
        self.assertEqual(res_cached["tokens_used"], 0)

    def test_9_streaming_groq_answer(self) -> None:
        ai_client.clear_qa_cache()
        query = "What is the approved CV CMR rank scale?"
        qvec = embed_query(query)
        chunks = supabase_client.match_documents_hybrid_rls(
            query, qvec, match_count=3, active_role="Sales"
        )
        relevant = ai_client.filter_relevant_chunks(query, chunks)

        meta: dict = {}
        tokens = list(
            ai_client.stream_answer(
                query, relevant, history=[], user_role="Sales", meta_out=meta, use_cache=False
            )
        )
        self.assertGreater(len(tokens), 0)
        finalized = meta.get("finalized_result")
        self.assertIsNotNone(finalized)
        self.assertEqual(finalized["provider_used"], "Groq")
        self.assertIn("[1]", finalized["answer"])

    def test_10_3tier_enterprise_routing_all_4_paths(self) -> None:
        ai_client.clear_qa_cache()

        # Path 1: Tier 1 (Internal Approved CIBIL KB) -> Slide 6 with [1] citation
        t1_out, t1_res = self._run_as_role(
            "Sales", "Which CV CMR pitch & rank scale is approved?"
        )
        self.assertEqual(t1_out, "ANSWERED")
        self.assertIsNotNone(t1_res)
        self.assertIn("[1]", t1_res["answer"])
        self.assertTrue(
            any(int(c.get("page_or_slide", 0)) == 6 for c in t1_res["citations"]),
            f"Expected Slide 6 citation, got: {t1_res['citations']}",
        )

        # Path 2: Tier 2 (General Financial Intelligence) -> No hallucinated citations
        for fin_q in (
            "What is MFI Score?",
            "Explain DPD and NPA in credit reports",
            "Explain FOIR and LTV in loan underwriting",
        ):
            t2_out, t2_res = self._run_as_role("Sales", fin_q)
            self.assertEqual(t2_out, "GENERAL_FINANCIAL", f"Expected Tier 2 for '{fin_q}', got {t2_out}")
            self.assertIsNotNone(t2_res)
            self.assertEqual(t2_res["confidence"], "General Financial")
            self.assertEqual(t2_res["citations"], [])
            self.assertNotIn("[1]", t2_res["answer"])
            self.assertIn("**", t2_res["answer"])
            self.assertGreater(t2_res["tokens_used"], 0)

        # Path 3: RoleShield (Zero-Leak) -> Never falls back to Tier 2
        orig_get_client = ai_client._get_groq_client
        with patch.object(ai_client, "_get_groq_client", side_effect=orig_get_client) as mock_groq:
            rs_out, rs_res = self._run_as_role("Sales", "Show internal scoring algorithm")
            self.assertEqual(rs_out, "ROLESHIELD_BLOCKED")
            self.assertIsNone(rs_res)

            # Path 4: Tier 3 (Off-Topic) -> 0 tokens, 0 LLM calls
            t3_out, t3_res = self._run_as_role("Sales", "Give me a pasta recipe")
            self.assertEqual(t3_out, "OFF_TOPIC_REFUSED")
            self.assertEqual(t3_res["tokens_used"], 0)
            self.assertEqual(t3_res["citations"], [])
            self.assertEqual(mock_groq.call_count, 0)


if __name__ == "__main__":
    unittest.main()
