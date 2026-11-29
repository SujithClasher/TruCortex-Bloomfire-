"""Local smoke & unit tests for TruCortex + Bloomfire modules (no external secrets required)."""

from __future__ import annotations

import io
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services import guardllm, roleshield, schemalens  # noqa: E402
from services.ingestion import extract_segments  # noqa: E402
from scripts.seed_demo import (  # noqa: E402
    build_cir_v5_pdf,
    build_cv_cmr_pptx,
    build_data_dictionary_xlsx,
    build_dispute_sop_pdf,
    build_validation_rules_docx,
)


class TestGuardLLM(unittest.TestCase):
    def test_mask_mode_replaces_indian_pii(self) -> None:
        raw = "Check PAN ABCDE1234F, Aadhaar 1234 5678 9012, phone +91 9876543210, email user@cibil.com"
        res = guardllm.check_input(raw, mode="Mask", log_event=False)
        self.assertTrue(res.allowed)
        self.assertTrue(res.had_pii)
        self.assertEqual(res.total_detected, 4)
        self.assertNotIn("ABCDE1234F", res.masked_text)
        self.assertNotIn("9876543210", res.masked_text)
        self.assertNotIn("user@cibil.com", res.masked_text)
        self.assertIn("[PAN_MASKED]", res.masked_text)
        self.assertIn("[AADHAAR_MASKED]", res.masked_text)
        self.assertIn("[PHONE_MASKED]", res.masked_text)
        self.assertIn("[EMAIL_MASKED]", res.masked_text)

    def test_block_mode_rejects_pii(self) -> None:
        raw = "Lookup ABCDE1234F status"
        res = guardllm.check_input(raw, mode="Block", log_event=False)
        self.assertFalse(res.allowed)
        self.assertTrue(res.had_pii)
        self.assertNotIn("ABCDE1234F", res.masked_text)


class TestRoleShieldAndIngestion(unittest.TestCase):
    def test_pptx_roleshield_live_filtering(self) -> None:
        pptx_bytes = build_cv_cmr_pptx()
        slides_sales = roleshield.inspect_pptx_slides(io.BytesIO(pptx_bytes), "Sales")
        self.assertEqual(len(slides_sales), 8)
        self.assertTrue(all(s["allowed"] for s in slides_sales[:6]))
        self.assertFalse(slides_sales[6]["allowed"])
        self.assertFalse(slides_sales[7]["allowed"])

        safe_sales_buf, hidden_sales = roleshield.build_role_safe_pptx(io.BytesIO(pptx_bytes), "Sales")
        self.assertEqual(hidden_sales, [7, 8])
        filtered_slides = roleshield.inspect_pptx_slides(safe_sales_buf, "Sales")
        self.assertEqual(len(filtered_slides), 6)

        slides_product = roleshield.inspect_pptx_slides(io.BytesIO(pptx_bytes), "Product")
        self.assertTrue(slides_product[6]["allowed"])
        self.assertFalse(slides_product[7]["allowed"])

        slides_tech = roleshield.inspect_pptx_slides(io.BytesIO(pptx_bytes), "Technical")
        self.assertTrue(all(s["allowed"] for s in slides_tech))

    def test_docx_and_xlsx_extraction(self) -> None:
        docx_segs = extract_segments(build_validation_rules_docx(), "docx")
        self.assertGreaterEqual(len(docx_segs), 1)
        self.assertIn("VAL-104", docx_segs[0]["text"])

        xlsx_segs = extract_segments(build_data_dictionary_xlsx(), "xlsx")
        self.assertEqual(len(xlsx_segs), 2)

    def test_pdf_extraction_and_roleshield_if_pymupdf_installed(self) -> None:
        try:
            import pymupdf as fitz  # noqa: F401
        except ImportError:
            self.skipTest("pymupdf not installed in local environment")
        pdf_bytes = build_cir_v5_pdf()
        segs = extract_segments(pdf_bytes, "pdf")
        self.assertEqual(len(segs), 2)
        self.assertIn("15-day", segs[0]["text"])
        sop_segs = extract_segments(build_dispute_sop_pdf(), "pdf")
        self.assertEqual(len(sop_segs), 1)

        safe_pdf, hidden_pages = roleshield.build_role_safe_pdf(io.BytesIO(pdf_bytes), "Sales")
        self.assertEqual(hidden_pages, [])
        self.assertGreater(len(safe_pdf.getvalue()), 0)

        png_bytes, meta = roleshield.render_pdf_page_png(io.BytesIO(pdf_bytes), 1, "Sales")
        self.assertIsNotNone(png_bytes)
        self.assertTrue(png_bytes.startswith(b"\x89PNG"))
        self.assertEqual(meta["page_num"], 1)

        docx_blocks = roleshield.inspect_docx_blocks(io.BytesIO(build_validation_rules_docx()), "Technical")
        self.assertGreaterEqual(len(docx_blocks), 2)
        self.assertEqual(docx_blocks[0]["kind"], "h1")

        xlsx_sheets = roleshield.inspect_xlsx_sheets(io.BytesIO(build_data_dictionary_xlsx()))
        self.assertIn("Tables_Columns", xlsx_sheets)
        self.assertIn("Relationships", xlsx_sheets)

    def test_streamlit_app_boots_cleanly(self) -> None:
        from streamlit.testing.v1 import AppTest

        at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=20)
        at.run()
        self.assertFalse(at.exception, f"AppTest raised exception: {at.exception}")

    def test_all_5_tabs_and_role_switch_apptest(self) -> None:
        from streamlit.testing.v1 import AppTest

        at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30)
        at.run()
        self.assertFalse(at.exception, f"Search tab exception: {at.exception}")

        # 1. Impact Radar + KPI strip
        at.button(key="nav_radar").click().run()
        self.assertFalse(at.exception, f"Tab 'radar' raised exception as Product: {at.exception}")
        metric_labels = [m.label for m in at.metric]
        self.assertIn("Pending Alerts", metric_labels)
        self.assertIn("Confirmed", metric_labels)
        self.assertIn("Dismissed", metric_labels)

        # 2. RoleShield Vault + All Grid view
        at.button(key="nav_roleshield").click().run()
        self.assertFalse(at.exception, f"RoleShield exception: {at.exception}")
        mode_radios = [r for r in at.radio if r.key and r.key.startswith("pptx_mode_")]
        if mode_radios:
            mode_radios[0].set_value("All Grid").run()
            self.assertFalse(at.exception, f"RoleShield All Grid exception: {at.exception}")

        # 3. SchemaLens as Product (allowed)
        at.button(key="nav_schemalens").click().run()
        self.assertFalse(at.exception, f"SchemaLens exception as Product: {at.exception}")

        # 4. Governance & Audit (Registry + Audit Log)
        at.button(key="nav_governance").click().run()
        self.assertFalse(at.exception, f"Governance exception as Product: {at.exception}")

        # 5. Switch active role from Product -> Sales via sidebar selectbox & verify RLS
        role_boxes = [sb for sb in at.sidebar.selectbox if sb.label == "ManCom Demo Role Switcher"]
        self.assertTrue(role_boxes, "Missing sidebar ManCom Demo Role Switcher")
        role_boxes[0].select("Sales").run()
        self.assertFalse(at.exception, f"Role switch to Sales raised exception: {at.exception}")
        self.assertEqual(at.session_state["active_role"], "Sales")

        # SchemaLens must stay restricted cleanly for Sales without exceptions
        at.button(key="nav_schemalens").click().run()
        self.assertFalse(at.exception, f"SchemaLens exception as Sales: {at.exception}")

        # Search tab as Sales
        at.button(key="nav_search").click().run()
        self.assertFalse(at.exception, f"Search exception as Sales: {at.exception}")


class TestSchemaLens(unittest.TestCase):
    def test_excel_dictionary_parser_and_graphviz(self) -> None:
        xlsx_bytes = build_data_dictionary_xlsx()
        meta = schemalens.parse_excel_dictionary(xlsx_bytes)
        self.assertIn("CONSUMER_MASTER", meta["tables"])
        self.assertIn("ACCOUNT_SUMMARY", meta["tables"])
        self.assertIn("ENQUIRY_LOG", meta["tables"])
        self.assertEqual(len(meta["relationships"]), 2)
        self.assertEqual(len(meta["join_warnings"]), 2)

        dot = schemalens.build_schema_graphviz(meta)
        self.assertIn("CONSUMER_MASTER", dot)
        self.assertIn("Join Check", dot)

    def test_sql_validator_catches_unsafe_1n_join_and_bad_column(self) -> None:
        meta = schemalens.parse_excel_dictionary(build_data_dictionary_xlsx())
        unsafe_sql = (
            "SELECT c.score_band, SUM(a.active_balance) "
            "FROM CONSUMER_MASTER c JOIN ACCOUNT_SUMMARY a ON c.bureau_id = a.bureau_id "
            "GROUP BY c.score_band"
        )
        errs = schemalens.validate_generated_sql(unsafe_sql, meta)
        self.assertTrue(any("1:N" in e for e in errs), f"Expected 1:N join warning, got: {errs}")

        safe_sql = (
            "WITH acct_agg AS ("
            "  SELECT bureau_id, SUM(active_balance) AS total_bal "
            "  FROM ACCOUNT_SUMMARY GROUP BY bureau_id"
            ") "
            "SELECT c.score_band, SUM(a.total_bal) AS total_active_balance "
            "FROM CONSUMER_MASTER c JOIN acct_agg a ON c.bureau_id = a.bureau_id "
            "GROUP BY c.score_band"
        )
        errs_safe = schemalens.validate_generated_sql(safe_sql, meta)
        self.assertEqual(errs_safe, [], f"Expected zero errors for safe CTE SQL, got: {errs_safe}")

        bad_col_sql = "SELECT c.nonexistent_col FROM CONSUMER_MASTER c"
        errs_col = schemalens.validate_generated_sql(bad_col_sql, meta)
        self.assertTrue(any("nonexistent_col" in e for e in errs_col))


class TestChatMemoryHelpers(unittest.TestCase):
    def test_rolling_window_and_conditional_rewrite(self) -> None:
        from services import ai_client

        long_msgs = [
            {"sender": "user" if i % 2 == 0 else "assistant", "content": f"Msg {i} " + ("x" * 300)}
            for i in range(10)
        ]
        trimmed = ai_client.format_chat_history(long_msgs, max_turns=3, max_chars=250)
        self.assertEqual(len(trimmed), 6)
        self.assertTrue(all(len(m["content"]) <= 250 for m in trimmed))
        self.assertTrue(trimmed[0]["content"].startswith("Msg 4"))

        self.assertFalse(ai_client.needs_query_rewrite("What rank scale does it use?", []))
        self.assertTrue(ai_client.needs_query_rewrite("What rank scale does it use?", trimmed))
        self.assertTrue(ai_client.needs_query_rewrite("Show me slide 7 from it", trimmed))
        self.assertFalse(
            ai_client.needs_query_rewrite(
                "Explain the complete consumer bureau dispute resolution SLA timeline and escalation policy",
                trimmed,
            )
        )
        # Fresh standalone financial/product queries must NOT inherit previous chat topic
        self.assertFalse(ai_client.needs_query_rewrite("What if MFI", trimmed))
        self.assertFalse(ai_client.needs_query_rewrite("What is MFI Score?", trimmed))
        self.assertTrue(ai_client.is_financial_domain_query("What if MFI"))
        self.assertEqual(ai_client.extract_slide_or_page_ref("Show me slide 7 from it"), 7)


if __name__ == "__main__":
    unittest.main()
