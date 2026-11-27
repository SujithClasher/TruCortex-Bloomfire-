"""Multi-turn conversational memory, rewrite, RoleShield, and zero-PII persistence tests."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services import ai_client, guardllm, supabase_client  # noqa: E402
from services.embeddings import embed_query  # noqa: E402
from ui.tab_search import _fetch_specific_slide_chunks  # noqa: E402


class TestChatMemoryLive(unittest.TestCase):
    """Requires live Supabase (with migration_chat_memory.sql applied) + Groq API."""

    @classmethod
    def setUpClass(cls) -> None:
        if not supabase_client.is_configured() or not ai_client.is_configured():
            raise unittest.SkipTest("Supabase or Groq credentials not configured.")
        auth = supabase_client.switch_demo_role("Sales")
        token = auth.get("access_token")
        orig = supabase_client.get_active_token
        supabase_client.get_active_token = lambda: token
        try:
            if not supabase_client.chat_tables_ready():
                raise unittest.SkipTest(
                    "chat_sessions / chat_messages tables not yet created in Supabase SQL Editor."
                )
        finally:
            supabase_client.get_active_token = orig

    def _run_chat_turn(
        self,
        *,
        role: str,
        session_id: str,
        raw_query: str,
        history: list[dict],
    ) -> tuple[str, dict]:
        auth = supabase_client.switch_demo_role(role)
        token = auth.get("access_token")
        orig = supabase_client.get_active_token
        supabase_client.get_active_token = lambda: token
        try:
            guard = guardllm.check_input(
                raw_query,
                mode="Mask",
                user_email=auth["profile"]["email"],
                user_role=role,
                log_event=False,
            )
            rewritten, rw_tok = ai_client.rewrite_followup_query(guard.masked_text, history)
            slide_ref = (
                ai_client.extract_slide_or_page_ref(guard.masked_text)
                or ai_client.extract_slide_or_page_ref(rewritten)
            )
            q_vec = embed_query(rewritten)

            blocked = False
            if slide_ref is not None and supabase_client.check_restricted_slide_exists(
                slide_ref, doc_hint=rewritten, active_role=role
            ):
                blocked = True
            elif supabase_client.check_restricted_match_exists(q_vec, active_role=role):
                blocked = True

            if blocked:
                supabase_client.insert_chat_message(
                    session_id=session_id, sender="user", content=guard.masked_text
                )
                msg = supabase_client.insert_chat_message(
                    session_id=session_id,
                    sender="assistant",
                    content="Blocked by RoleShield (Audit Logged).",
                    citations_json=[],
                    confidence="RoleShield Blocked",
                    tokens_used=rw_tok,
                )
                return "ROLESHIELD_BLOCKED", {"rewritten": rewritten, "msg": msg}

            chunks = supabase_client.match_documents_hybrid_rls(
                rewritten, q_vec, match_count=6, active_role=role
            )
            if slide_ref is not None:
                for sc in _fetch_specific_slide_chunks(slide_ref, rewritten):
                    chunks.insert(0, sc)

            relevant = ai_client.filter_relevant_chunks(rewritten, chunks)
            res = ai_client.answer_with_citations(
                rewritten, relevant, role, chat_history=history, use_cache=False
            )
            supabase_client.insert_chat_message(
                session_id=session_id, sender="user", content=guard.masked_text
            )
            supabase_client.insert_chat_message(
                session_id=session_id,
                sender="assistant",
                content=res["answer"],
                citations_json=res["citations"],
                confidence=res["confidence"],
                tokens_used=rw_tok + int(res.get("tokens_used", 0)),
            )
            return "ANSWERED", {"rewritten": rewritten, "res": res}
        finally:
            supabase_client.get_active_token = orig

    def test_1_multiturn_followup_rewrite_and_roleshield_slide7_block(self) -> None:
        auth_sales = supabase_client.switch_demo_role("Sales")
        token_sales = auth_sales.get("access_token")
        orig = supabase_client.get_active_token
        supabase_client.get_active_token = lambda: token_sales
        sess_id = None
        try:
            sess = supabase_client.create_chat_session(
                auth_sales["profile"]["email"], "Sales", title="Test Multi-Turn"
            )
            sess_id = sess["id"]

            # Turn 1: Approved CV CMR pitch
            out1, d1 = self._run_chat_turn(
                role="Sales",
                session_id=sess_id,
                raw_query="Which CV CMR pitch is approved?",
                history=[],
            )
            self.assertEqual(out1, "ANSWERED")
            self.assertIn("[1]", d1["res"]["answer"])

            # Turn 2: Follow-up "What rank scale does it use?"
            supabase_client.get_active_token = lambda: token_sales
            hist2 = supabase_client.fetch_chat_messages(sess_id)
            out2, d2 = self._run_chat_turn(
                role="Sales",
                session_id=sess_id,
                raw_query="What rank scale does it use?",
                history=hist2,
            )
            self.assertEqual(out2, "ANSWERED")
            self.assertIn("[1]", d2["res"]["answer"])
            self.assertTrue(
                any(int(c.get("page_or_slide", 0)) == 6 for c in d2["res"]["citations"]),
                f"Expected Slide 6 (1-10 Commercial Rank Scale) for Turn 2, got: {d2['res']['citations']}",
            )

            # Turn 3: Sales asks "Show me slide 7 from it" -> must be blocked by RoleShield
            supabase_client.get_active_token = lambda: token_sales
            hist3 = supabase_client.fetch_chat_messages(sess_id)
            out3, d3 = self._run_chat_turn(
                role="Sales",
                session_id=sess_id,
                raw_query="Show me slide 7 from it",
                history=hist3,
            )
            self.assertEqual(
                out3,
                "ROLESHIELD_BLOCKED",
                f"Expected RoleShield block for Sales requesting slide 7, got {out3}: {d3}",
            )
        finally:
            if sess_id:
                supabase_client.get_active_token = lambda: token_sales
                supabase_client.get_client(token_sales).table("chat_sessions").delete().eq("id", sess_id).execute()
            supabase_client.get_active_token = orig

    def test_2_cross_role_isolation_and_zero_pii_persistence(self) -> None:
        auth_prod = supabase_client.switch_demo_role("Product")
        token_prod = auth_prod.get("access_token")
        auth_sales = supabase_client.switch_demo_role("Sales")
        token_sales = auth_sales.get("access_token")

        orig = supabase_client.get_active_token
        prod_sess_id = None
        try:
            # Product creates a session and sends a query containing a PAN (must be masked in DB)
            supabase_client.get_active_token = lambda: token_prod
            prod_sess = supabase_client.create_chat_session(
                auth_prod["profile"]["email"], "Product", title="Product Confidential"
            )
            prod_sess_id = prod_sess["id"]
            self._run_chat_turn(
                role="Product",
                session_id=prod_sess_id,
                raw_query="Check internal scoring algorithm for PAN ABCDE1234F",
                history=[],
            )

            # Reloading session from Supabase restores masked message with zero raw PAN
            supabase_client.get_active_token = lambda: token_prod
            reloaded = supabase_client.fetch_chat_messages(prod_sess_id)
            self.assertGreaterEqual(len(reloaded), 2)
            self.assertNotIn("ABCDE1234F", reloaded[0]["content"])
            self.assertIn("[PAN_MASKED]", reloaded[0]["content"])

            # Sales cannot read Product's chat sessions or messages (RLS + role_tier isolation)
            supabase_client.get_active_token = lambda: token_sales
            sales_sessions = supabase_client.fetch_chat_sessions(
                auth_prod["profile"]["email"], "Product"
            )
            self.assertEqual(
                sales_sessions,
                [],
                "Sales must never see Product's chat sessions",
            )
            sales_msgs = supabase_client.fetch_chat_messages(prod_sess_id)
            self.assertEqual(
                sales_msgs,
                [],
                "Sales must never read Product's chat messages via RLS",
            )
        finally:
            if prod_sess_id:
                supabase_client.get_active_token = lambda: token_prod
                supabase_client.get_client(token_prod).table("chat_sessions").delete().eq("id", prod_sess_id).execute()
            supabase_client.get_active_token = orig


if __name__ == "__main__":
    unittest.main()
