"""Standalone ManCom Demo Seeder for TruCortex + Bloomfire.

Generates realistic, non-sensitive synthetic TransUnion CIBIL documents strictly
in memory (io.BytesIO) and uploads them to Supabase Storage + PostgreSQL + pgvector.

Usage:
    python scripts/seed_demo.py
    python scripts/seed_demo.py --reset
"""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services.ingestion import build_enriched_chunks, extract_segments  # noqa: E402
from services.schemalens import parse_excel_dictionary  # noqa: E402
from services.supabase_client import (  # noqa: E402
    BUCKET_NAME,
    DEMO_ACCOUNTS,
    DEMO_DEFAULT_PASSWORD,
    get_admin_client,
)


def build_cv_cmr_pptx() -> bytes:
    """Create the 8-slide CV_CMR_Master_Pitch_v4.2.pptx in memory."""
    from pptx import Presentation
    from pptx.util import Inches, Pt

    prs = Presentation()
    slides_spec = [
        (
            "TransUnion CIBIL Commercial Rank (CV CMR) — Master Pitch v4.2",
            "Owner-Approved Lender Enablement Deck | Product & Sales Ready\n"
            "• Provides standardized 1–10 creditworthiness rank for MSMEs & commercial borrowers.\n"
            "• Reduces commercial underwriting turnaround by up to 40%.",
        ),
        (
            "Market Need: MSME & Commercial Lending Growth",
            "• Over 63 million MSMEs in India require faster, transparent credit assessment.\n"
            "• Lenders need consistent risk benchmarking across thin-file and established entities.",
        ),
        (
            "CV CMR Key Differentiators for Bank & NBFC Lenders",
            "• Unified commercial bureau trade lines + repayment behavior analytics.\n"
            "• Seamless integration into existing loan origination systems (LOS).",
        ),
        (
            "Approved Lender Call Talking Points",
            "• Emphasize regulatory alignment with RBI MSME credit reporting norms.\n"
            "• Always quote only the approved v4.2 1–10 Commercial Rank Scale.",
        ),
        (
            "Customer Adoption & Portfolio Monitoring Use Cases",
            "• Origination cut-offs, dynamic credit line assignment, and early warning triggers.\n"
            "• Quarterly portfolio migration reviews across CMR-1 through CMR-10.",
        ),
        (
            "Approved 1–10 Commercial Rank Scale (CV CMR v4.2)",
            "Approved Scale for Today's Lender Calls:\n"
            "• CMR-1 to CMR-3: Low Risk (Prime Commercial Borrowers, fastest STP approval).\n"
            "• CMR-4 to CMR-6: Moderate Risk (Standard underwriting & collateral check).\n"
            "• CMR-7 to CMR-10: High / Elevated Risk (Enhanced due diligence required).\n"
            "• Note: Always cite CV CMR Master Pitch v4.2 in lender presentations.",
        ),
        (
            "[INTERNAL_ALGO] Proprietary Commercial Risk Scoring Weights",
            "[INTERNAL_ALGO] CONFIDENTIAL — PRODUCT & ANALYTICS ONLY\n"
            "• Repayment Velocity & 90+ DPD Penalty Weight: 42%.\n"
            "• Credit Utilization & Working Capital Spike Factor: 26%.\n"
            "• Enquiry Burst Decay Coefficient (6-month window): 18%.\n"
            "• Entity Vintage & Trade Line Depth Weight: 14%.",
        ),
        (
            "[BACKEND_API] Internal Scoring Microservice Endpoints",
            "[BACKEND_API] CONFIDENTIAL — TECHNICAL ENGINEERING ONLY\n"
            "• POST /internal/v4/cmr-score/compute (mTLS + Ping IDMart JWT required).\n"
            "• Feature Store Kafka Topic: cibil.prod.cmr.features.v4.\n"
            "• SLA Timeout: 180ms p99; Circuit Breaker fallback to cached batch rank.",
        ),
    ]

    layout = prs.slide_layouts[1]
    for title, body in slides_spec:
        slide = prs.slides.add_slide(layout)
        slide.shapes.title.text = title
        tf = slide.placeholders[1].text_frame
        tf.word_wrap = True
        tf.text = body
        for p in tf.paragraphs:
            p.font.size = Pt(16)

    buf = io.BytesIO()
    prs.save(buf)
    buf.seek(0)
    return buf.getvalue()


def _build_pdf_bytes(pages: list[tuple[str, list[str]]]) -> bytes:
    """Create a clean multi-page PDF strictly in memory using PyMuPDF (fitz)."""
    import pymupdf as fitz

    doc = fitz.open()
    for heading, lines in pages:
        page = doc.new_page(width=595, height=842)
        y = 60
        page.insert_text((50, y), heading, fontsize=15, fontname="helv", color=(0.02, 0.23, 0.36))
        y += 30
        for line in lines:
            page.insert_text((50, y), line, fontsize=11, fontname="helv", color=(0.06, 0.15, 0.22))
            y += 18
    raw = doc.tobytes()
    doc.close()
    return raw


def build_dispute_sop_pdf() -> bytes:
    """Create Consumer_Dispute_SOP_v4.2.pdf with the legacy 30-day manual dispute step."""
    return _build_pdf_bytes(
        [
            (
                "Consumer Dispute Resolution SOP (v4.2 — Operations)",
                [
                    "Document Owner: Karthik Rao (Bureau Operations) | Version: v4.2",
                    "Status: Active SOP for Consumer Credit Information Report (CIR) Disputes",
                    "",
                    "1. Intake & Verification:",
                    "   Operations analysts log consumer dispute tickets via the legacy Dispute Portal.",
                    "2. Turnaround SLA (v4.2 Rule):",
                    "   All consumer trade-line disputes follow a 30-day manual resolution SLA",
                    "   requiring manual email escalation to the reporting credit institution.",
                    "3. Closure & Consumer Notification:",
                    "   Send standardized closure letter after lender confirmation within 30 calendar days.",
                ],
            )
        ]
    )


def build_cir_v5_pdf() -> bytes:
    """Create CIR_v5.0_Specification.pdf introducing 15-day auto-SLA & new enquiry codes."""
    return _build_pdf_bytes(
        [
            (
                "CIR v5.0 Specification — Updated Bureau Standards",
                [
                    "Document Owner: Ananya Sharma (Product Lead) | Version: v5.0",
                    "Effective Date: Q4 Regulatory Release | Scope: Consumer & Commercial CIR",
                    "",
                    "Section 1 — Updated Dispute Resolution Steps (CIR v5.0):",
                    "   • Mandatory 15-day automated dispute resolution SLA replaces the legacy",
                    "     30-day manual dispute resolution process.",
                    "   • Automated webhook escalation triggers at Day 5 and Day 10 for credit institutions.",
                    "   • Real-time consumer SMS/portal status updates at each dispute milestone.",
                ],
            ),
            (
                "CIR v5.0 — Enquiry Format & Lender Messaging Updates",
                [
                    "Section 2 — Enquiry Format Codes (Technical Breaking Change):",
                    "   • Legacy 2-digit enquiry codes (e.g., ENQ_04) are deprecated in CIR v5.0.",
                    "   • All ingestion pipelines must validate 4-character alphanumeric enquiry codes",
                    "     (e.g., ENQ_V5_0010 for Commercial Working Capital, ENQ_V5_0021 for MSME Term).",
                    "",
                    "Section 3 — Lender Pitch & Commercial Rank Alignment:",
                    "   • Sales enablement decks must reference CIR v5.0 enquiry readiness alongside",
                    "     the approved CV CMR 1–10 Commercial Rank Scale on lender calls.",
                ],
            ),
        ]
    )


def build_validation_rules_docx() -> bytes:
    """Create CIR_Validation_Rules_v4.2.docx referencing legacy v4.x enquiry codes."""
    from docx import Document

    doc = Document()
    doc.add_heading("CIR Validation Rules Specification (v4.2)", level=1)
    doc.add_paragraph(
        "Owner: Vikram Nair (Platform Architect) | Applicable Schema: Consumer & Commercial CIR v4.2"
    )
    doc.add_paragraph(
        "Rule VAL-104 (Enquiry Code Format): Inbound bureau enquiry records must use "
        "legacy 2-digit enquiry purpose codes (e.g., ENQ_04, ENQ_07). Records containing "
        "4-character alphanumeric enquiry codes are rejected by the v4.2 validator."
    )
    doc.add_paragraph(
        "Rule VAL-209 (Dispute SLA Flag): Dispute aging alerts fire after 25 calendar days "
        "to align with the 30-day manual dispute resolution SLA."
    )
    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)
    return buf.getvalue()


def build_data_dictionary_xlsx() -> bytes:
    """Create Consumer_Bureau_Data_Dictionary.xlsx with Tables_Columns & Relationships."""
    import openpyxl

    wb = openpyxl.Workbook()

    ws_tc = wb.active
    ws_tc.title = "Tables_Columns"
    ws_tc.append(["table_name", "column_name", "data_type", "key_type", "description"])
    tc_rows = [
        ("CONSUMER_MASTER", "bureau_id", "STRING", "PK", "Anonymized internal consumer bureau identifier"),
        ("CONSUMER_MASTER", "score_band", "STRING", "NONE", "Approved CIBIL score band (e.g., 750+, 700-749, <650)"),
        ("CONSUMER_MASTER", "state_code", "STRING", "NONE", "Two-letter Indian state code"),
        ("CONSUMER_MASTER", "kyc_vintage_years", "INT", "NONE", "Bureau history vintage in years"),
        ("ACCOUNT_SUMMARY", "account_id", "STRING", "PK", "Unique anonymized tradeline account ID"),
        ("ACCOUNT_SUMMARY", "bureau_id", "STRING", "FK", "References CONSUMER_MASTER.bureau_id (1:N)"),
        ("ACCOUNT_SUMMARY", "account_type", "STRING", "NONE", "Product category (Home Loan, Credit Card, Auto Loan)"),
        ("ACCOUNT_SUMMARY", "account_status", "STRING", "NONE", "Active, Closed, or Written-Off"),
        ("ACCOUNT_SUMMARY", "active_balance", "DECIMAL", "NONE", "Current outstanding balance in INR"),
        ("ACCOUNT_SUMMARY", "dpd_max_12m", "INT", "NONE", "Maximum Days Past Due in trailing 12 months"),
        ("ENQUIRY_LOG", "enquiry_id", "STRING", "PK", "Unique credit enquiry record ID"),
        ("ENQUIRY_LOG", "bureau_id", "STRING", "FK", "References CONSUMER_MASTER.bureau_id (1:N)"),
        ("ENQUIRY_LOG", "enquiry_type_code", "STRING", "NONE", "CIR enquiry purpose code (use ENQ_V5_xxxx in v5.0)"),
        ("ENQUIRY_LOG", "enquiry_date", "DATE", "NONE", "Date of credit bureau pull"),
    ]
    for r in tc_rows:
        ws_tc.append(list(r))

    ws_rel = wb.create_sheet("Relationships")
    ws_rel.append(
        ["from_table", "from_column", "to_table", "to_column", "cardinality", "join_note"]
    )
    ws_rel.append(
        [
            "CONSUMER_MASTER",
            "bureau_id",
            "ACCOUNT_SUMMARY",
            "bureau_id",
            "1:N",
            "One consumer can hold multiple accounts — summarize ACCOUNT_SUMMARY before joining to avoid duplicate rows.",
        ]
    )
    ws_rel.append(
        [
            "CONSUMER_MASTER",
            "bureau_id",
            "ENQUIRY_LOG",
            "bureau_id",
            "1:N",
            "One consumer can have multiple credit enquiries — aggregate ENQUIRY_LOG by bureau_id before joining.",
        ]
    )

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def ensure_demo_users(admin_client) -> None:
    """Create the 5 ManCom demo users in Supabase Auth + profiles table (idempotent)."""
    existing_users = admin_client.auth.admin.list_users()
    email_to_id = {u.email: u.id for u in existing_users if getattr(u, "email", None)}

    for role_tier, meta in DEMO_ACCOUNTS.items():
        email = meta["email"]
        user_id = email_to_id.get(email)
        if not user_id:
            created = admin_client.auth.admin.create_user(
                {
                    "email": email,
                    "password": DEMO_DEFAULT_PASSWORD,
                    "email_confirm": True,
                    "user_metadata": {"full_name": meta["full_name"], "role_tier": role_tier},
                }
            )
            user_id = created.user.id
            print(f"[Auth] Created demo user {email} ({role_tier})")
        else:
            print(f"[Auth] Demo user exists: {email} ({role_tier})")

        admin_client.table("profiles").upsert(
            {
                "id": user_id,
                "email": email,
                "full_name": meta["full_name"],
                "role_tier": role_tier,
                "department": meta["department"],
            }
        ).execute()


def _seed_doc(
    admin_client,
    *,
    file_bytes: bytes,
    filename: str,
    title: str,
    doc_type: str,
    product_line: str,
    version: str,
    status: str,
    owner_name: str,
    allowed_roles: list[str],
) -> dict:
    ext = filename.rsplit(".", 1)[-1].lower()
    storage_path = f"demo/{filename}"
    admin_client.storage.from_(BUCKET_NAME).upload(
        path=storage_path,
        file=file_bytes,
        file_options={"content-type": "application/octet-stream", "upsert": "true"},
    )

    segments = extract_segments(file_bytes, ext, use_docling=False)
    chunk_records, has_restricted = build_enriched_chunks(
        segments=segments,
        file_ext=ext,
        title=title,
        version=version,
        product_line=product_line,
        status=status,
        allowed_roles=allowed_roles,
    )

    doc_res = (
        admin_client.table("documents")
        .insert(
            {
                "title": title,
                "doc_type": doc_type,
                "product_line": product_line,
                "version": version,
                "status": status,
                "source_system": "Bloomfire",
                "storage_path": storage_path,
                "file_ext": ext,
                "owner_name": owner_name,
                "allowed_roles": allowed_roles,
                "has_restricted_tags": has_restricted,
            }
        )
        .execute()
    )
    doc_row = doc_res.data[0]

    chunk_rows = [
        {
            "document_id": doc_row["id"],
            "page_or_slide": rec["page_or_slide"],
            "section_tag": rec["section_tag"],
            "allowed_roles": rec["allowed_roles"],
            "content": rec["content"],
            "embedding": rec["embedding"],
        }
        for rec in chunk_records
    ]
    admin_client.table("document_chunks").insert(chunk_rows).execute()
    print(f"[Seed] Ingested '{title}' ({len(chunk_rows)} chunks, restricted={has_restricted})")
    return doc_row


def seed_all(reset: bool = False) -> None:
    admin = get_admin_client()
    if not admin:
        raise RuntimeError(
            "SUPABASE_SERVICE_ROLE_KEY is required in .streamlit/secrets.toml to run seed_demo.py."
        )

    ensure_demo_users(admin)

    existing_docs = admin.table("documents").select("id, title").execute().data or []
    if existing_docs and not reset:
        print(f"[Seed] Found {len(existing_docs)} existing documents. Pass --reset to re-seed cleanly.")
        return

    if reset:
        print("[Seed] --reset specified: clearing demo tables...")
        admin.table("impact_alerts").delete().neq("id", "00000000-0000-0000-0000-000000000000").execute()
        admin.table("document_chunks").delete().neq("id", "00000000-0000-0000-0000-000000000000").execute()
        admin.table("documents").delete().neq("id", "00000000-0000-0000-0000-000000000000").execute()
        admin.table("schema_dictionaries").delete().neq("id", "00000000-0000-0000-0000-000000000000").execute()
        admin.table("audit_logs").delete().neq("id", "00000000-0000-0000-0000-000000000000").execute()

    all_roles = ["Operations", "Product", "Technical", "Analytics", "Sales", "Admin"]

    doc_pitch = _seed_doc(
        admin,
        file_bytes=build_cv_cmr_pptx(),
        filename="CV_CMR_Master_Pitch_v4.2.pptx",
        title="CV CMR Master Pitch Deck",
        doc_type="Product Deck",
        product_line="Commercial CV CMR",
        version="v4.2",
        status="Approved",
        owner_name="Ananya Sharma",
        allowed_roles=all_roles,
    )

    doc_sop = _seed_doc(
        admin,
        file_bytes=build_dispute_sop_pdf(),
        filename="Consumer_Dispute_SOP_v4.2.pdf",
        title="Consumer Dispute Resolution SOP",
        doc_type="SOP",
        product_line="Consumer CIR",
        version="v4.2",
        status="Under Review",
        owner_name="Karthik Rao",
        allowed_roles=["Operations", "Product", "Admin"],
    )

    doc_val = _seed_doc(
        admin,
        file_bytes=build_validation_rules_docx(),
        filename="CIR_Validation_Rules_v4.2.docx",
        title="CIR Validation Rules Spec",
        doc_type="Tech Spec",
        product_line="Consumer CIR",
        version="v4.2",
        status="Under Review",
        owner_name="Vikram Nair",
        allowed_roles=["Technical", "Product", "Analytics", "Admin"],
    )

    doc_v5 = _seed_doc(
        admin,
        file_bytes=build_cir_v5_pdf(),
        filename="CIR_v5.0_Specification.pdf",
        title="CIR v5.0 Specification",
        doc_type="Policy",
        product_line="Consumer CIR",
        version="v5.0",
        status="Approved",
        owner_name="Ananya Sharma",
        allowed_roles=all_roles,
    )

    # Seed Data Dictionary
    dict_bytes = build_data_dictionary_xlsx()
    dict_path = "demo/Consumer_Bureau_Data_Dictionary.xlsx"
    admin.storage.from_(BUCKET_NAME).upload(
        path=dict_path,
        file=dict_bytes,
        file_options={
            "content-type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "upsert": "true",
        },
    )
    metadata_json = parse_excel_dictionary(dict_bytes)
    admin.table("schema_dictionaries").insert(
        {
            "schema_name": "Consumer Bureau Schema",
            "vertical": "Consumer Bureau",
            "allowed_roles": ["Analytics", "Technical", "Product", "Admin"],
            "storage_path": dict_path,
            "metadata_json": metadata_json,
            "owner_name": "Rohan Kulkarni",
            "status": "Approved",
        }
    ).execute()
    print("[Seed] Uploaded Consumer_Bureau_Data_Dictionary.xlsx")

    # Seed 3 initial Impact Radar alerts (Operations, Technical, Sales)
    alerts = [
        {
            "trigger_doc_id": doc_v5["id"],
            "affected_doc_id": doc_sop["id"],
            "affected_team": "Operations",
            "severity": "Rule Clash",
            "old_excerpt": "All consumer trade-line disputes follow a 30-day manual resolution SLA requiring manual email escalation.",
            "new_excerpt": "Mandatory 15-day automated dispute resolution SLA replaces the legacy 30-day manual dispute resolution process.",
            "ai_summary": "Consumer Dispute SOP v4.2 still mandates a 30-day manual SLA, directly clashing with CIR v5.0's 15-day automated webhook SLA.",
            "status": "pending",
        },
        {
            "trigger_doc_id": doc_v5["id"],
            "affected_doc_id": doc_val["id"],
            "affected_team": "Technical",
            "severity": "Review Needed",
            "old_excerpt": "Inbound bureau enquiry records must use legacy 2-digit enquiry purpose codes (e.g., ENQ_04, ENQ_07).",
            "new_excerpt": "Legacy 2-digit enquiry codes (e.g., ENQ_04) are deprecated. Pipelines must validate 4-character alphanumeric codes (e.g., ENQ_V5_0010).",
            "ai_summary": "CIR Validation Rules v4.2 rejects 4-character enquiry codes and must be updated for CIR v5.0 ingestion compatibility.",
            "status": "pending",
        },
        {
            "trigger_doc_id": doc_v5["id"],
            "affected_doc_id": doc_pitch["id"],
            "affected_team": "Sales",
            "severity": "Outdated Slide",
            "old_excerpt": "Always quote only the approved v4.2 1–10 Commercial Rank Scale (without CIR v5.0 enquiry readiness note).",
            "new_excerpt": "Sales enablement decks must reference CIR v5.0 enquiry readiness alongside the approved CV CMR 1–10 Commercial Rank Scale.",
            "ai_summary": "CV CMR Master Pitch Deck v4.2 lacks the CIR v5.0 enquiry readiness talking point required for upcoming lender calls.",
            "status": "pending",
        },
    ]
    admin.table("impact_alerts").insert(alerts).execute()
    print("[Seed] Inserted 3 initial Impact Radar alerts (Operations, Technical, Sales)")

    admin.table("audit_logs").insert(
        {
            "user_email": "system@cibil-demo.in",
            "user_role": "Admin",
            "action_type": "DEMO_SEEDED",
            "masked_input": "5 CIBIL documents + 1 Data Dictionary",
            "details": "ManCom demo baseline initialized with zero PII",
            "latency_ms": 0,
        }
    ).execute()
    print("[Done] ManCom demo seeding completed successfully.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Seed TruCortex + Bloomfire ManCom demo data.")
    parser.add_argument("--reset", action="store_true", help="Clear existing demo rows before seeding.")
    args = parser.parse_args()
    seed_all(reset=args.reset)
